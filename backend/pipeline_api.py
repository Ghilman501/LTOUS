import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from detect_service import CONF_THRESHOLD, IOU_THRESHOLD
from models import User, Video, VideoStatus
from pipeline_service import run_stabilization_and_detection

router = APIRouter(prefix="/api/v1/pipeline", tags=["pipeline"])


@router.post("/{video_id}/run")
def run_pipeline(
    video_id: str,
    confidence: float = Query(CONF_THRESHOLD, ge=0.0, le=1.0),
    iou: float = Query(IOU_THRESHOLD, ge=0.0, le=1.0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Synchronous combined pipeline for Dashboard 'Run Pipeline':
      1. Stabilize (Blue Guard Tracking) into temp file + clean telemetry
      2. Detect + Track (YOLOv8 best.pt + BoT-SORT) into single final output
      3. Delete temp stabilized video while keeping original video.file_path untouched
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

    out_dir = Path("outputs/stabilized") / str(current_user.id) / video_id
    out_dir.mkdir(parents=True, exist_ok=True)
    final_filename = f"stabilized_detected_{video_id}.mp4"
    final_path = out_dir / final_filename

    for old_exp in out_dir.glob("*_export.*"):
        old_exp.unlink(missing_ok=True)

    video.status = VideoStatus.processing
    db.commit()

    try:
        result = run_stabilization_and_detection(
            input_path=input_path,
            output_path=final_path,
            conf=confidence,
            iou=iou,
            user_id=current_user.id,
            video_id=video_id,
        )
    except Exception as exc:
        video.status = VideoStatus.failed
        db.commit()
        raise HTTPException(status_code=500, detail=f"Pipeline failed: {exc}")

    if not result or not result.get("ok"):
        video.status = VideoStatus.failed
        db.commit()
        raise HTTPException(
            status_code=500,
            detail=(result.get("error") if isinstance(result, dict) else "Pipeline failed"),
        )

    # Save backward-compatible copy in stabilized output dir as well
    stats_clean = {k: v for k, v in result.items() if k not in {"ok", "error"}}
    try:
        (out_dir / f"{video_id}_stats.json").write_text(
            json.dumps(stats_clean, indent=2), encoding="utf-8"
        )
    except OSError:
        pass

    # Original file_path/filename ko safe rakhte hue combined output pointers set karo
    video.stabilized_path = str(final_path)
    video.stabilized_filename = final_filename
    video.detected_path = str(final_path)
    video.detected_filename = final_filename
    video.status = VideoStatus.completed
    db.commit()
    db.refresh(video)

    return {
        "status": "completed",
        "video_id": video_id,
        "file_path": str(final_path),
        "filename": final_filename,
        "tracker": result.get("tracker", "botsort_cansat.yaml"),
        "unique_tracks": result.get("unique_tracks", 0),
        "total_detections": result.get("total_detections", 0),
        "frames_with_detections": result.get("frames_with_detections", 0),
        "avg_confidence": result.get("avg_confidence", 0.0),
        "message": "Pipeline completed: stabilization + YOLOv8 detection + BoT-SORT tracking",
    }