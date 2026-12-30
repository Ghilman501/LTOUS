from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from pathlib import Path

from auth import get_current_user
from database import SessionLocal, get_db
from models import User, Video, VideoStatus
from pipeline_service import run_stabilization
from detect_service import run_detection_with_stats

router = APIRouter(prefix="/api/v1/pipeline", tags=["pipeline"])


@router.post("/{video_id}/run")
def run_pipeline(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Synchronous combined pipeline for Dashboard "Run Pipeline":
    stabilize (temp) -> detect (final) -> delete temp stabilized file.
    Runs on the uploaded video's file_path and overwrites it with the final output.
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
    temp_stab_path = out_dir / f"temp_stab_{video_id}.mp4"
    final_filename = f"stabilized_detected_{video_id}.mp4"
    final_path = out_dir / final_filename

    # Step 1: stabilize to temp
    stab_result = run_stabilization(
        input_path=input_path,
        output_path=temp_stab_path,
        user_id=current_user.id,
        video_id=video_id,
    )
    stab_ok = isinstance(stab_result, dict) and stab_result.get("status") == "completed" and temp_stab_path.is_file()
    if not stab_ok:
        if temp_stab_path.exists():
            temp_stab_path.unlink()
        raise HTTPException(status_code=500, detail=(stab_result.get("error") if isinstance(stab_result, dict) else "Stabilization failed"))

    # Step 2: detect on stabilized temp -> single final output
    try:
        det_result = run_detection_with_stats(temp_stab_path, final_path)
    finally:
        # single-output: remove temp stabilized video
        if temp_stab_path.exists():
            temp_stab_path.unlink()

    if not det_result or not det_result.get("ok"):
        raise HTTPException(status_code=500, detail=(det_result.get("error") if isinstance(det_result, dict) else "Detection failed"))

    # Save stats for analysis
    stats_clean = {k: v for k, v in det_result.items() if k not in {"ok", "error"}}
    try:
        (out_dir / f"{video_id}_stats.json").write_text(__import__("json").dumps(stats_clean, indent=2), encoding="utf-8")
    except Exception:
        pass

    # Point record to the single final combined video
    video.stabilized_path = str(final_path)
    video.stabilized_filename = final_filename
    video.detected_path = str(final_path)
    video.detected_filename = final_filename
    video.file_path = str(final_path)
    video.filename = final_filename
    video.status = VideoStatus.completed
    db.commit()
    db.refresh(video)

    return {
        "status": "completed",
        "video_id": video_id,
        "file_path": str(final_path),
        "filename": final_filename,
        "message": "Pipeline completed: stabilization + detection (single output)",
    }
