from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from models import User, Video
from pipeline_service import load_telemetry

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"])


@router.get("/{video_id}")
def get_telemetry(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Return full telemetry.json (summary + frames array) for a processed video.
    Strictly scoped to current_user.id ownership.
    """
    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    telemetry = load_telemetry(current_user.id, video_id)
    if telemetry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Telemetry not generated for this video. Run stabilization/tracking first.",
        )

    return telemetry


@router.get("/{video_id}/summary")
def get_telemetry_summary(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Return only the lightweight summary object for quick dashboard cards.
    Strictly scoped to current_user.id ownership.
    """
    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    telemetry = load_telemetry(current_user.id, video_id)
    if telemetry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Telemetry not generated for this video. Run stabilization/tracking first.",
        )

    return telemetry.get("summary", {})
