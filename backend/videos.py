import os
import re
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel
from sqlalchemy import update as sa_update
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from models import User, Video, VideoStatus

router = APIRouter(prefix="/api/v1/videos", tags=["videos"])

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "./uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

THUMBNAIL_DIR = Path(os.getenv("THUMBNAIL_DIR", "./thumbnails"))
THUMBNAIL_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".webm", ".mkv"}
ALLOWED_CONVERT_FORMATS = {"mp4", "mov", "avi", "webm", "mkv"}
FORMAT_MIME = {
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "avi": "video/x-msvideo",
    "webm": "video/webm",
    "mkv": "video/x-matroska",
}
CONVERT_CODECS = {
    "mp4": ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
    "mov": ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
    "mkv": ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p"],
    "avi": ["-c:v", "mpeg4", "-q:v", "4"],
    "webm": ["-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0"],
}
MAX_FREE_VIDEO_BYTES = int(os.getenv("MAX_FREE_VIDEO_MB", "50")) * 1024 * 1024
MAX_PRO_VIDEO_BYTES = int(os.getenv("MAX_PRO_VIDEO_MB", "500")) * 1024 * 1024

DOWNLOAD_TOKEN_SECRET = os.getenv(
    "DOWNLOAD_TOKEN_SECRET", os.getenv("JWT_SECRET_KEY", "change-this-secret-in-production")
)
DOWNLOAD_TOKEN_EXPIRE_SECONDS = int(os.getenv("DOWNLOAD_TOKEN_EXPIRE_SECONDS", "300"))

_serializer = URLSafeTimedSerializer(DOWNLOAD_TOKEN_SECRET)


class ConvertPayload(BaseModel):
    format: str


def _safe_filename(name: str) -> str:
    base = os.path.basename(name or "video")
    base = re.sub(r"[^a-zA-Z0-9._-]", "_", base)
    return base or "video"


def _user_upload_dir(user_id: int) -> Path:
    d = UPLOAD_DIR / str(user_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _make_download_token(user_id: int) -> str:
    return _serializer.dumps({"user_id": user_id})


def _verify_download_token(token: str) -> dict:
    try:
        return _serializer.loads(token, max_age=DOWNLOAD_TOKEN_EXPIRE_SECONDS)
    except SignatureExpired:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Download token expired")
    except BadSignature:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid download token")


def _probe_video(path: Path):
    """Return (duration, width, height) using ffprobe, or (None, None, None) on failure."""
    try:
        probe = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height,duration",
                "-of", "csv=p=0", str(path),
            ],
            capture_output=True, text=True, timeout=15,
        )
        if probe.returncode == 0 and probe.stdout.strip():
            parts = probe.stdout.strip().split(",")
            if len(parts) >= 3:
                w = int(parts[0]) if parts[0] else None
                h = int(parts[1]) if parts[1] else None
                d = int(float(parts[2])) if parts[2] else None
                return d, w, h
    except Exception:
        pass
    return None, None, None


def _thumbnail_path(video_id: str) -> Path:
    return THUMBNAIL_DIR / f"{video_id}.jpg"


def _generate_thumbnail(video_path: Path, thumb_path: Path) -> bool:
    """Extract a frame at 1 second as a JPEG thumbnail."""
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-ss", "00:00:01", "-i", str(video_path),
                "-frames:v", "1", "-vf", "scale=320:-1",
                str(thumb_path),
            ],
            check=True, capture_output=True, timeout=60,
        )
        return thumb_path.exists() and thumb_path.stat().st_size > 0
    except Exception:
        thumb_path.unlink(missing_ok=True)
        return False


@router.get("")
def list_videos(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Return current user's videos, newest first. Each item includes upload_time alias."""
    videos = (
        db.query(Video)
        .filter(Video.user_id == current_user.id)
        .order_by(Video.created_at.desc())
        .all()
    )
    return {"videos": [v.to_dict() for v in videos]}



def _probe_fps(path: Path) -> Optional[float]:
    try:
        r = subprocess.run(["ffmpeg", "-i", str(path)], capture_output=True, text=True, timeout=15)
        m = re.search(r"Video:[^\n]*?\b([\d.]+)\s*fps", r.stderr) or re.search(r"Video:[^\n]*?\b([\d.]+)\s*tbr", r.stderr)
        if m:
            fps = float(m.group(1))
            if 0.1 <= fps <= 240.0:
                return fps
    except Exception:
        pass
    return None


def _retime_video(src: Path, speed: float):
    pts = 1.0 / speed
    out_tmp = src.with_name(f"{src.stem}_spd.mp4")
    fps = _probe_fps(src)
    cmd = ["ffmpeg", "-y", "-i", str(src), "-vf", f"setpts={pts:.6f}*PTS"]
    cmd += ["-r", f"{max(0.5, round(fps * speed, 3)):.3f}"] if fps else ["-vsync", "vfr"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-g", "10", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", str(out_tmp)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except Exception:
        out_tmp.unlink(missing_ok=True)
        raise
    if proc.returncode != 0 or not out_tmp.is_file() or out_tmp.stat().st_size == 0:
        out_tmp.unlink(missing_ok=True)
        raise RuntimeError(proc.stderr[-300:] or "ffmpeg failed")
    final = src.with_suffix(".mp4")
    if final != src:
        src.unlink(missing_ok=True)
    out_tmp.replace(final)
    return final, final.stat().st_size, "video/mp4"


@router.post("/upload")
async def upload_video(
    file: UploadFile = File(...),
    speed: float = Form(1.0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.plan_type != "pro" and current_user.videos_used >= current_user.free_video_limit:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FREE_LIMIT_REACHED",
                "message": f"Free trial limit of {current_user.free_video_limit} videos reached. Upgrade to Pro for unlimited processing.",
                "videos_used": current_user.videos_used,
                "free_video_limit": current_user.free_video_limit,
            },
        )

    if not (0.05 <= speed <= 4.0):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Speed must be between 0.05x and 4.0x")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_VIDEO_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported video format '{ext}'. Allowed: {', '.join(sorted(ALLOWED_VIDEO_EXTENSIONS))}",
        )

    max_bytes = MAX_PRO_VIDEO_BYTES if current_user.plan_type == "pro" else MAX_FREE_VIDEO_BYTES

    video_id = uuid.uuid4().hex
    safe_name = _safe_filename(file.filename or "video")
    unique_name = f"{video_id}_{safe_name}"
    saved_path = _user_upload_dir(current_user.id) / unique_name

    total_bytes = 0
    try:
        with saved_path.open("wb") as buffer:
            while chunk := await file.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    saved_path.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"Video exceeds max size ({max_bytes // (1024 * 1024)} MB) for your {current_user.plan_type} plan.",
                    )
                buffer.write(chunk)
    except HTTPException:
        raise
    except Exception:
        saved_path.unlink(missing_ok=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to store uploaded video")

    retime_mime = None
    if abs(speed - 1.0) > 1e-3:
        try:
            saved_path, total_bytes, retime_mime = _retime_video(saved_path, speed)
            ext = ".mp4"
        except Exception as exc:
            saved_path.unlink(missing_ok=True)
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Failed to apply {speed}x speed: {exc}")

    duration, width, height = _probe_video(saved_path)

    if current_user.plan_type != "pro":
        stmt = (
            sa_update(User)
            .where(
                User.id == current_user.id,
                User.plan_type == "free",
                User.videos_used < User.free_video_limit,
            )
            .values(videos_used=User.videos_used + 1)
        )
        result = db.execute(stmt)
        db.commit()
        if result.rowcount == 0:
            saved_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "FREE_LIMIT_REACHED",
                    "message": f"Free trial limit of {current_user.free_video_limit} videos reached.",
                    "videos_used": current_user.videos_used,
                    "free_video_limit": current_user.free_video_limit,
                },
            )
        db.refresh(current_user)

    mime_type = retime_mime or file.content_type or "video/mp4"
    if ext == ".mp4":
        mime_type = "video/mp4"

    video = Video(
        video_id=video_id,
        user_id=current_user.id,
        filename=file.filename or safe_name,
        file_path=str(saved_path),
        file_size=total_bytes,
        mime_type=mime_type,
        status=VideoStatus.uploaded,
        duration=duration,
        width=width,
        height=height,
    )
    db.add(video)
    db.commit()
    db.refresh(video)

    return {"status": "uploaded", "video": video.to_dict()}


@router.get("/download-token")
def get_download_token(current_user: User = Depends(get_current_user)):
    token = _make_download_token(current_user.id)
    return {"token": token}


@router.get("/{video_id}/download")
def download_video(
    video_id: str,
    token: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    payload = _verify_download_token(token)
    if int(payload.get("user_id", -1)) != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token not valid for this user")

    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    path = Path(video.file_path)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file not found on server")

    return FileResponse(
        path=path,
        filename=video.filename,
        media_type=video.mime_type or "application/octet-stream",
    )


@router.get("/{video_id}/stream")
def stream_video(
    video_id: str,
    variant: Optional[str] = Query(None, description="original | stabilized | detected"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    orig_path = Path(video.file_path)
    if variant == "original":
        source_path = orig_path
    elif variant == "stabilized" and video.stabilized_path:
        source_path = Path(video.stabilized_path)
    elif variant == "detected" and video.detected_path:
        source_path = Path(video.detected_path)
    else:
        # Default priority: detected/combined -> stabilized -> original
        if video.detected_path and Path(video.detected_path).is_file():
            source_path = Path(video.detected_path)
        elif video.stabilized_path and Path(video.stabilized_path).is_file():
            source_path = Path(video.stabilized_path)
        else:
            source_path = orig_path

    if not source_path.is_file():
        source_path = orig_path
    if not source_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file not found on server")

    mime_type = video.mime_type if source_path == orig_path else "video/mp4"

    return FileResponse(
        path=source_path,
        media_type=mime_type,
        headers={"Content-Disposition": "inline"},
    )


@router.get("/{video_id}/thumbnail")
def get_thumbnail(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    src = Path(video.file_path)
    if not src.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file not found on server")

    thumb_path = _thumbnail_path(video_id)
    if not thumb_path.exists():
        _generate_thumbnail(src, thumb_path)

    if not thumb_path.exists():
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Could not generate thumbnail")

    return FileResponse(path=thumb_path, media_type="image/jpeg")


@router.post("/{video_id}/convert")
def convert_video(
    video_id: str,
    payload: ConvertPayload,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    fmt = payload.format.lower().strip(".")
    if fmt not in ALLOWED_CONVERT_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported format '{fmt}'. Allowed: {', '.join(sorted(ALLOWED_CONVERT_FORMATS))}",
        )

    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    src = Path(video.file_path)
    if not src.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file not found on server")

    out_path = src.with_suffix(f".{fmt}")
    if out_path == src:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Target format is the same as source")

    video.status = VideoStatus.processing
    db.commit()
    target_path = str(out_path)
    target_filename = f"{Path(video.filename).stem}.{fmt}"
    target_mime = FORMAT_MIME.get(fmt, "application/octet-stream")
    video_id_str = video.video_id
    user_id_val = current_user.id

    def _run_conversion():
        from database import SessionLocal
        session = SessionLocal()
        try:
            if fmt in {"mp4", "mov", "mkv"}:
                try:
                    subprocess.run(
                        ["ffmpeg", "-y", "-i", str(src), "-c", "copy", target_path],
                        check=True, capture_output=True, timeout=300,
                    )
                except subprocess.CalledProcessError:
                    subprocess.run(
                        ["ffmpeg", "-y", "-i", str(src), *CONVERT_CODECS[fmt], target_path],
                        check=True, capture_output=True, timeout=300,
                    )
            else:
                subprocess.run(
                    ["ffmpeg", "-y", "-i", str(src), *CONVERT_CODECS[fmt], target_path],
                    check=True, capture_output=True, timeout=300,
                )

            v = session.query(Video).filter(
                Video.video_id == video_id_str, Video.user_id == user_id_val
            ).first()
            if v:
                v.file_path = target_path
                v.filename = target_filename
                v.mime_type = target_mime
                if out_path.is_file():
                    v.file_size = out_path.stat().st_size
                v.status = VideoStatus.completed
                session.commit()
        except Exception:
            v = session.query(Video).filter(
                Video.video_id == video_id_str, Video.user_id == user_id_val
            ).first()
            if v:
                v.status = VideoStatus.failed
                session.commit()
        finally:
            session.close()

    background_tasks.add_task(_run_conversion)

    return {
        "status": "queued",
        "video_id": video_id,
        "target_format": fmt,
        "output_file": str(out_path),
    }


@router.delete("/{video_id}")
def delete_video(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    for p_str in (video.file_path, video.stabilized_path, video.detected_path):
        if p_str:
            Path(p_str).unlink(missing_ok=True)

    _thumbnail_path(video_id).unlink(missing_ok=True)

    uid = str(current_user.id)
    for d in (
        Path("outputs/stabilized") / uid / video_id,
        Path("outputs/detected") / uid / video_id,
        Path("outputs") / uid / video_id,
        Path("outputs") / uid / f"{video_id}_before",
    ):
        shutil.rmtree(d, ignore_errors=True)

    db.delete(video)
    db.commit()
    return {"status": "deleted", "video_id": video_id}