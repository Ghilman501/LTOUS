import logging
import subprocess
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from auth import get_current_user
from database import SessionLocal, get_db
from detect_service import run_detection_with_stats
from models import User, Video, VideoStatus

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/detect", tags=["detection"])

DETECTED_DIR = Path("outputs/detected")
DETECTED_DIR.mkdir(parents=True, exist_ok=True)

EXPORT_MEDIA_TYPES = {
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "avi": "video/x-msvideo",
    "webm": "video/webm",
    "mkv": "video/x-matroska",
}

EXPORT_CODECS = {
    "mov": ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
    "avi": ["-c:v", "mpeg4", "-q:v", "4"],
    "webm": ["-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0"],
    "mkv": ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p"],
}


def _get_detected_dir(user_id: int, video_id: str) -> Path:
    d = DETECTED_DIR / str(user_id) / video_id
    d.mkdir(parents=True, exist_ok=True)
    return d


@router.post("/{video_id}")
def run_detection_endpoint(
    video_id: str,
    background_tasks: BackgroundTasks,
    confidence: float = Query(0.7, ge=0.0, le=1.0),
    iou: float = Query(0.5, ge=0.0, le=1.0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Run YOLOv8 detection & tracking on the user's video using weights/best.pt.
    Output is saved under outputs/detected/<user_id>/<video_id>/.
    """
    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    input_path = Path(video.file_path)
    if not input_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file not found on server")

    # Mark as processing and clear stale detected metadata
    video.status = VideoStatus.processing
    video.detected_path = None
    video.detected_filename = None
    db.commit()

    # Always output browser-safe .mp4 (H.264 encoded by detect_service)
    out_dir = _get_detected_dir(current_user.id, video_id)
    output_filename = f"detected_{video.video_id}.mp4"
    output_path = out_dir / output_filename

    # Clear cached exports from any previous run
    exports_dir = out_dir / "exports"
    if exports_dir.is_dir():
        for old_export in exports_dir.iterdir():
            if old_export.is_file():
                old_export.unlink()

    user_id = current_user.id

    def _run_detection_task():
        session = SessionLocal()
        try:
            stats = run_detection_with_stats(input_path, output_path, conf=confidence, iou=iou)
            ok = bool(stats and stats.get("ok"))
            v = (
                session.query(Video)
                .filter(Video.video_id == video_id, Video.user_id == user_id)
                .first()
            )
            if v:
                if ok:
                    v.detected_path = str(output_path)
                    v.detected_filename = output_filename
                    # /videos/{video_id}/stream serves detected_path, so we do NOT
                    # overwrite file_path/filename (that would break downloads).
                    v.status = VideoStatus.completed
                    # Persist detection stats for analysis charts.
                    try:
                        out_dir = _get_detected_dir(user_id, video_id)
                        stats_clean = {k: v for k, v in stats.items() if k not in {"ok", "error"}}
                        (out_dir / "detection_stats.json").write_text(
                            __import__("json").dumps(stats_clean, indent=2), encoding="utf-8"
                        )
                    except Exception:
                        logger.exception("Failed to save detection stats for video_id=%s", video_id)
                else:
                    v.status = VideoStatus.failed
                session.commit()
        except Exception:
            logger.exception("Detection failed for video_id=%s", video_id)
            v = (
                session.query(Video)
                .filter(Video.video_id == video_id, Video.user_id == user_id)
                .first()
            )
            if v:
                v.status = VideoStatus.failed
                session.commit()
        finally:
            session.close()

    background_tasks.add_task(_run_detection_task)

    return {
        "status": "processing",
        "video_id": video_id,
        "message": "Detection started using YOLOv8 (best.pt)",
    }


@router.get("/{video_id}/status")
def detect_status(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Check detection status of a video."""
    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    return {
        "video_id": video_id,
        "status": video.status.value,
        "detected_path": video.detected_path,
        "detected_filename": video.detected_filename,
    }


@router.get("/{video_id}/export")
def export_detected_video(
    video_id: str,
    format: str = Query("mp4", description="Export format: mp4, mov, avi, webm, mkv"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export the detected video in mp4, mov, avi, webm, or mkv."""
    fmt = format.lower().strip(".")
    if fmt not in EXPORT_MEDIA_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported format '{fmt}'. Allowed: {', '.join(EXPORT_MEDIA_TYPES.keys())}",
        )

    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    if not video.detected_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Detected video not ready yet")

    src = Path(video.detected_path)
    if not src.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Detected video file missing on server")

    if fmt == "mp4":
        return FileResponse(
            path=str(src),
            media_type=EXPORT_MEDIA_TYPES["mp4"],
            filename=f"detected_{video_id}.mp4",
        )

    exports_dir = _get_detected_dir(current_user.id, video_id) / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    export_path = exports_dir / f"detected_{video_id}.{fmt}"

    if not export_path.is_file():
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), *EXPORT_CODECS[fmt], str(export_path)],
                check=True,
            )
        except FileNotFoundError:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="ffmpeg is required on the server to export non-MP4 formats.",
            )
        except subprocess.CalledProcessError:
            logger.exception("Export conversion failed for video_id=%s fmt=%s", video_id, fmt)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to convert video to .{fmt}",
            )

    return FileResponse(
        path=str(export_path),
        media_type=EXPORT_MEDIA_TYPES[fmt],
        filename=export_path.name,
    )