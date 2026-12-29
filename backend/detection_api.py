from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
import os

from auth import get_current_user
from database import get_db
from models import User, Video

router = APIRouter(prefix="/api/v1/detect", tags=["detection"])


@router.post("/{video_id}")
def run_detection(
    video_id: str,
    confidence: float = 0.7,
    iou: float = 0.5,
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

    return {
        "status": "completed",
        "video_id": video_id,
        "confidence": confidence,
        "iou": iou,
        "message": "Detection completed",
    }
