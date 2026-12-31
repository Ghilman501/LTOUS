import json
import logging
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status, Body
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from auth import get_current_user
from database import SessionLocal, get_db
from models import User, Video, VideoStatus
from pipeline_service import run_stabilization

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/stabilize", tags=["stabilize"])

OUTPUT_DIR = Path("outputs/stabilized")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_EXPORT_FORMATS = {"mp4", "mov", "avi", "webm", "mkv"}
FORMAT_MIME = {
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "avi": "video/x-msvideo",
    "webm": "video/webm",
    "mkv": "video/x-matroska",
}
EXPORT_CODECS = {
    "mp4": ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
    "mov": ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
    "mkv": ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p"],
    "avi": ["-c:v", "mpeg4", "-q:v", "4"],
    "webm": ["-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0"],
}

_state_lock = threading.Lock()
_job_states: Dict[str, Dict[str, Any]] = {}


def _get_output_dir(user_id: int, video_id: str) -> Path:
    d = OUTPUT_DIR / str(user_id) / video_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _stats_file(user_id: int, video_id: str) -> Path:
    return _get_output_dir(user_id, video_id) / f"{video_id}_stats.json"


def _set_state(
    video_id: str,
    stage: str,
    stats: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
) -> None:
    with _state_lock:
        _job_states[video_id] = {
            "stage": stage,
            "stats": stats,
            "error": error,
        }


def _get_state(video_id: str, user_id: int) -> Dict[str, Any]:
    with _state_lock:
        state = _job_states.get(video_id)
    if state is not None:
        return dict(state)

    sf = _stats_file(user_id, video_id)
    if sf.is_file():
        try:
            saved_stats = json.loads(sf.read_text(encoding="utf-8"))
            return {"stage": "completed", "stats": saved_stats, "error": None}
        except (OSError, json.JSONDecodeError):
            pass
    return {"stage": None, "stats": None, "error": None}


@router.post("/{video_id}")
def stabilize_video_endpoint(
    video_id: str,
    background_tasks: BackgroundTasks,
    algorithm: str = "blue_guard",
    payload: dict | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Stabilization-only endpoint (Blue Guard Tracking).
    Leaves original video.file_path and video.filename untouched.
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

    user_id = current_user.id

    video.status = VideoStatus.processing
    video.detected_path = None
    video.detected_filename = None
    db.commit()

    out_dir = _get_output_dir(user_id, video_id)
    stab_filename = f"stabilized_{video_id}.mp4"
    stab_path = out_dir / stab_filename

    # Clear stale stats, exports, and any previous detection_stats.json for this video
    _stats_file(user_id, video_id).unlink(missing_ok=True)
    stale_det_stats = Path("outputs/detected") / str(user_id) / video_id / "detection_stats.json"
    stale_det_stats.unlink(missing_ok=True)
    for old_exp in out_dir.glob("*_export.*"):
        old_exp.unlink(missing_ok=True)
    if stab_path.exists() and stab_path.resolve() != input_path.resolve():
        stab_path.unlink(missing_ok=True)

    selected_algo = ((payload or {}).get("algorithm") or algorithm or "blue_guard").strip().lower()
    if selected_algo not in {"blue_guard", "rootsift_mosaic"}:
        selected_algo = "blue_guard"
    _set_state(video_id, stage="stabilizing")

    def _run_stab_only():
        session = SessionLocal()
        try:
            if selected_algo == "rootsift_mosaic":
                try:
                    from rootsift_mosaic import stabilize_only_mosaic
                except ImportError:
                    from app.services.rootsift_mosaic import stabilize_only_mosaic
                best_pt = Path(__file__).resolve().parent / "best.pt"
                stabilize_only_mosaic(
                    input_video=str(input_path),
                    output_video=str(stab_path),
                    model_path=str(best_pt) if best_pt.exists() else "best.pt",
                )
                result = {"status": "completed", "algorithm": "rootsift_mosaic"}
            else:
                result = run_stabilization(
                    input_path=input_path,
                    output_path=stab_path,
                    user_id=user_id,
                    video_id=video_id,
                )

            v = session.query(Video).filter(Video.video_id == video_id, Video.user_id == user_id).first()
            if not v:
                _set_state(video_id, stage="failed", error="Video record deleted during processing")
                return

            if result.get("status") == "completed" and stab_path.is_file():
                metrics = result.get("metrics") or {}
                try:
                    _stats_file(user_id, video_id).write_text(
                        json.dumps(metrics, indent=2), encoding="utf-8"
                    )
                except OSError:
                    pass

                # Original file_path/filename ko overwrite nahi karna
                v.stabilized_path = str(stab_path)
                v.stabilized_filename = stab_filename
                v.status = VideoStatus.completed
                session.commit()
                _set_state(video_id, stage="completed", stats=metrics)
            else:
                err = result.get("error") or "Stabilization failed"
                v.status = VideoStatus.failed
                session.commit()
                _set_state(video_id, stage="failed", error=err)
        except Exception as exc:
            session.rollback()
            logger.exception("Stabilization failed for video_id=%s", video_id)
            v = session.query(Video).filter(Video.video_id == video_id, Video.user_id == user_id).first()
            if v:
                v.status = VideoStatus.failed
                session.commit()
            _set_state(video_id, stage="failed", error=str(exc))
        finally:
            session.close()

    background_tasks.add_task(_run_stab_only)

    return {
        "status": "processing",
        "stage": "stabilizing",
        "video_id": video_id,
        "message": "Stabilization started (Blue Guard Tracking)",
    }


@router.get("/{video_id}/status")
def stabilize_status(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Check stabilization status."""
    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    state = _get_state(video_id, current_user.id)
    stage = state["stage"]
    if stage is None and video.status in (VideoStatus.completed, VideoStatus.failed):
        stage = video.status.value

    return {
        "video_id": video_id,
        "status": video.status.value,
        "stage": stage,  # "stabilizing" | "completed" | "failed"
        "output_path": video.stabilized_path,
        "output_filename": video.stabilized_filename,
        "stabilized_path": video.stabilized_path,
        "stabilized_filename": video.stabilized_filename,
        "detected_path": video.detected_path,
        "detected_filename": video.detected_filename,
        "detection_stats": state["stats"],
        "error": state["error"],
    }


@router.post("/{video_id}/export")
def export_stabilized_video(
    video_id: str,
    format: str = Query(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export the stabilized video (or fallback to original if not stabilized yet)."""
    fmt = format.lower().strip(".")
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

    source_path = Path(video.stabilized_path or video.file_path)
    if not source_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file not found on server")

    base_name = Path(video.stabilized_filename or video.filename).stem

    if fmt == "mp4" and source_path.suffix.lower() == ".mp4":
        return FileResponse(
            path=source_path,
            filename=f"{base_name}.mp4",
            media_type=FORMAT_MIME["mp4"],
        )

    out_dir = _get_output_dir(current_user.id, video_id)
    export_path = out_dir / f"{base_name}_export.{fmt}"

    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(source_path), *EXPORT_CODECS[fmt], str(export_path)],
            check=True,
            capture_output=True,
            timeout=300,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as exc:
        logger.exception("Export failed for video_id=%s fmt=%s", video_id, fmt)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Export failed: {exc}",
        )

    if not export_path.is_file():
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Export file not created")

    return FileResponse(
        path=export_path,
        filename=f"{base_name}.{fmt}",
        media_type=FORMAT_MIME.get(fmt, "application/octet-stream"),
    )