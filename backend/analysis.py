from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from models import User, Video
from pipeline_service import load_telemetry, load_telemetry_from_path

router = APIRouter(prefix="/api/v1/analysis", tags=["analysis"])


@router.get("/{video_id}")
def get_analysis(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Return before/after analysis data for a stabilized video.
    Strictly scoped to current_user.id ownership.
    """
    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    # Load "after" telemetry (stabilized output)
    telemetry_after = None
    if video.stabilized_path:
        telemetry_after = load_telemetry(current_user.id, video_id)

    # Load "before" telemetry (original input)
    telemetry_before = None
    before_path = f"outputs/{current_user.id}/{video_id}_before/telemetry.json"
    telemetry_before = load_telemetry_from_path(before_path)

    # If no telemetry exists yet, generate placeholder data
    if telemetry_before is None:
        telemetry_before = {
            "summary": {
                "total_frames": 120,
                "fps": 30.0,
                "jitter_reduction_pct": 0.0,
                "avg_jitter_before": 7.0,
                "avg_jitter_after": 7.0,
                "frames_with_detections": 0,
                "low_confidence_frames": [],
                "processing_time_sec": 0.0,
            },
            "frames": [],
        }

    if telemetry_after is None:
        telemetry_after = {
            "summary": {
                "total_frames": 120,
                "fps": 30.0,
                "jitter_reduction_pct": 0.0,
                "avg_jitter_before": 7.0,
                "avg_jitter_after": 7.0,
                "frames_with_detections": 0,
                "low_confidence_frames": [],
                "processing_time_sec": 0.0,
            },
            "frames": [],
        }

    return {
        "video_id": video_id,
        "filename": video.filename,
        "stabilized_filename": video.stabilized_filename,
        "status": video.status.value,
        "before": telemetry_before,
        "after": telemetry_after,
        "comparison": {
            "jitter_reduction_pct": telemetry_after["summary"].get("jitter_reduction_pct", 0),
            "avg_jitter_before": telemetry_before["summary"].get("avg_jitter_before", 0),
            "avg_jitter_after": telemetry_after["summary"].get("avg_jitter_after", 0),
            "frames_with_detections_before": telemetry_before["summary"].get("frames_with_detections", 0),
            "frames_with_detections_after": telemetry_after["summary"].get("frames_with_detections", 0),
            "processing_time_sec": telemetry_after["summary"].get("processing_time_sec", 0),
        },
    }
