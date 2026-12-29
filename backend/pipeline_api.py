from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from pathlib import Path

from auth import get_current_user
from database import get_db
from models import User, Video
from pipeline_service import run_stabilization
from detect_service import run_detection

router = APIRouter(prefix="/api/v1/pipeline", tags=["pipeline"])


@router.post("/{video_id}/run")
def run_pipeline(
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

    input_path = Path(video.file_path)
    stabilized_path = input_path.parent / ("stabilized_" + input_path.name)
    detected_path = input_path.parent / ("detected_" + input_path.name)

    stab_result = run_stabilization(
        input_path=input_path,
        output_path=stabilized_path,
        user_id=current_user.id,
        video_id=video_id,
    )

    if stab_result.get("status") != "completed":
        raise HTTPException(status_code=500, detail="Stabilization failed")

    det_ok = run_detection(stabilized_path, detected_path)
    if not det_ok:
        raise HTTPException(status_code=500, detail="Detection failed")

    video.file_path = str(detected_path)
    video.filename = "detected_" + video.filename
    video.status = "completed"
    db.commit()

    return {
        "status": "completed",
        "video_id": video_id,
        "file_path": str(detected_path),
        "message": "Pipeline completed: stabilization + detection",
    }
