from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from models import User, Video, VideoStatus
from pipeline_service import run_stabilization, save_telemetry

router = APIRouter(prefix="/api/v1/stabilize", tags=["stabilize"])

STABILIZED_DIR = Path("outputs/stabilized")
STABILIZED_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_EXPORT_FORMATS = {"mp4", "mov", "avi", "webm", "mkv"}
FORMAT_MIME = {
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "avi": "video/x-msvideo",
    "webm": "video/webm",
    "mkv": "video/x-matroska",
}


def _get_stabilized_dir(user_id: int, video_id: str) -> Path:
    d = STABILIZED_DIR / str(user_id) / video_id
    d.mkdir(parents=True, exist_ok=True)
    return d


@router.post("/{video_id}")
def stabilize_video_endpoint(
    video_id: str,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Run stabilization on the user's video using the Blue Guard Tracking method.
    The stabilized output replaces the input video in the user's library.
    """
    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    input_path = Path(video.file_path)
    if not input_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file not found on server")

    # Mark as processing
    video.status = VideoStatus.processing
    db.commit()

    # Output path for stabilized video
    out_dir = _get_stabilized_dir(current_user.id, video_id)
    ext = Path(video.filename).suffix.lower() or ".mp4"
    output_filename = f"stabilized_{video.video_id}{ext}"
    output_path = out_dir / output_filename

    def _run_stabilization():
        from database import SessionLocal
        session = SessionLocal()
        try:
            result = run_stabilization(input_path, output_path, current_user.id, video_id)
            v = session.query(Video).filter(
                Video.video_id == video_id, Video.user_id == current_user.id
            ).first()
            if v:
                if result["status"] == "completed":
                    v.stabilized_path = str(output_path)
                    v.stabilized_filename = output_filename
                    v.file_path = str(output_path)  # Replace input with stabilized
                    v.filename = output_filename
                    v.status = VideoStatus.completed
                else:
                    v.status = VideoStatus.failed
                session.commit()
        except Exception:
            v = session.query(Video).filter(
                Video.video_id == video_id, Video.user_id == current_user.id
            ).first()
            if v:
                v.status = VideoStatus.failed
                session.commit()
        finally:
            session.close()

    background_tasks.add_task(_run_stabilization)

    return {
        "status": "processing",
        "video_id": video_id,
        "message": "Stabilization started using Blue Guard Tracking method",
    }


@router.get("/{video_id}/status")
def stabilize_status(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Check stabilization status of a video."""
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
        "stabilized_path": video.stabilized_path,
        "stabilized_filename": video.stabilized_filename,
    }


@router.post("/{video_id}/export")
def export_stabilized_video(
    video_id: str,
    format: str = Query(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Export the stabilized video to a different format using ffmpeg.
    """
    fmt = format.lower().strip()
    if fmt not in ALLOWED_EXPORT_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported format '{fmt}'. Allowed: {', '.join(sorted(ALLOWED_EXPORT_FORMATS))}",
        )

    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    # Use stabilized path if available, else fall back to original
    source_path = Path(video.stabilized_path or video.file_path)
    if not source_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file not found on server")

    out_dir = _get_stabilized_dir(current_user.id, video_id)
    base_name = Path(video.stabilized_filename or video.filename).stem
    export_path = out_dir / f"{base_name}_export.{fmt}"

    # Run ffmpeg conversion
    try:
        import subprocess
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", str(source_path),
                "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                str(export_path),
            ],
            check=True, capture_output=True, timeout=300,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Export failed: {str(e)}",
        )

    if not export_path.exists():
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Export file not created")

    return FileResponse(
        path=export_path,
        filename=f"{base_name}.{fmt}",
        media_type=FORMAT_MIME.get(fmt, "application/octet-stream"),
    )
