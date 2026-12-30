import json
import logging
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from auth import get_current_user
from database import SessionLocal, get_db
from detect_service import CONF_THRESHOLD, IOU_THRESHOLD, run_detection_with_stats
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


def _remove_file(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError as exc:
        logger.warning("Could not delete temp file %s: %s", path, exc)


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
    confidence: float = Query(CONF_THRESHOLD, ge=0.0, le=1.0),
    iou: float = Query(IOU_THRESHOLD, ge=0.0, le=1.0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Single-output combined pipeline:
    1. Stabilize video into a temporary file (Blue Guard Tracking).
    2. Run YOLOv8 (best.pt) + BoT-SORT detection on the temp file.
    3. Delete the temp stabilized video so only ONE final video remains on disk.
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
    temp_stab_path = out_dir / f"temp_stab_{video_id}.mp4"
    final_filename = f"stabilized_detected_{video_id}.mp4"
    final_path = out_dir / final_filename

    # Purani stats aur exports hata do (final_path nahi, kyunki re-run par input_path wahi ho sakta hai)
    sf = _stats_file(user_id, video_id)
    _remove_file(sf)
    for old_exp in out_dir.glob("*_export.*"):
        _remove_file(old_exp)

    _set_state(video_id, stage="stabilizing")

    def _run_combined_pipeline():
        session = SessionLocal()
        try:
            try:
                # ---------- STEP 1: TEMPORARY STABILIZATION ----------
                _set_state(video_id, stage="stabilizing")
                stab_result = run_stabilization(input_path, temp_stab_path, user_id, video_id)

                stab_ok = (
                    isinstance(stab_result, dict)
                    and stab_result.get("status") == "completed"
                    and temp_stab_path.is_file()
                    and temp_stab_path.stat().st_size > 0
                )
                if not stab_ok:
                    err_msg = (
                        stab_result.get("error")
                        if isinstance(stab_result, dict)
                        else "Stabilization failed"
                    )
                    v = session.query(Video).filter(Video.video_id == video_id, Video.user_id == user_id).first()
                    if v:
                        v.status = VideoStatus.failed
                        session.commit()
                    _set_state(video_id, stage="failed", error=err_msg)
                    return

                # ---------- STEP 2: DETECTION & TRACKING -> SINGLE FINAL VIDEO ----------
                _set_state(video_id, stage="detecting")
                det_result = run_detection_with_stats(
                    temp_stab_path,
                    final_path,
                    conf=confidence,
                    iou=iou,
                )
            finally:
                # Alag stabilized video rakho nahi — detection ke baad foran delete
                _remove_file(temp_stab_path)

            v = session.query(Video).filter(Video.video_id == video_id, Video.user_id == user_id).first()
            if not v:
                _set_state(video_id, stage="failed", error="Video record deleted during processing")
                return

            if det_result.get("ok"):
                stats_clean = {k: val for k, val in det_result.items() if k not in {"ok", "error"}}
                try:
                    sf.write_text(json.dumps(stats_clean, indent=2), encoding="utf-8")
                except OSError:
                    pass

                # Saare DB pointers ek hi final combined video ko point karte hain
                v.stabilized_path = str(final_path)
                v.stabilized_filename = final_filename
                v.detected_path = str(final_path)
                v.detected_filename = final_filename
                v.file_path = str(final_path)
                v.filename = final_filename
                v.status = VideoStatus.completed
                session.commit()
                _set_state(video_id, stage="completed", stats=stats_clean)
            else:
                v.status = VideoStatus.failed
                session.commit()
                _set_state(
                    video_id,
                    stage="failed",
                    stats=det_result,
                    error=det_result.get("error") or "Detection failed after stabilization",
                )
        except Exception as exc:
            session.rollback()
            logger.exception("Combined pipeline failed for video_id=%s", video_id)
            v = session.query(Video).filter(Video.video_id == video_id, Video.user_id == user_id).first()
            if v:
                v.status = VideoStatus.failed
                session.commit()
            _set_state(video_id, stage="failed", error=str(exc))
        finally:
            session.close()

    background_tasks.add_task(_run_combined_pipeline)

    return {
        "status": "processing",
        "stage": "stabilizing",
        "video_id": video_id,
        "message": "Pipeline started: stabilizing and detecting into one output video",
    }


@router.get("/{video_id}/status")
def stabilize_status(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Check combined stabilization + detection status."""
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

    output_path = video.detected_path or video.stabilized_path
    output_filename = video.detected_filename or video.stabilized_filename

    return {
        "video_id": video_id,
        "status": video.status.value,
        "stage": stage,  # "stabilizing" | "detecting" | "completed" | "failed"
        "output_path": output_path,
        "output_filename": output_filename,
        # Existing frontend compatibility ke liye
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
    """Export the single combined (stabilized + detected) video."""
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

    source_path = Path(video.detected_path or video.stabilized_path or video.file_path)
    if not source_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file not found on server")

    base_name = Path(video.detected_filename or video.stabilized_filename or video.filename).stem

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
