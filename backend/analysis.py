from pathlib import Path
import json

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from models import User, Video
from pipeline_service import generate_telemetry, load_telemetry, load_telemetry_from_path

router = APIRouter(prefix="/api/v1/analysis", tags=["analysis"])


def _is_mock_telemetry(t: dict) -> bool:
    """Detect old hardcoded mock telemetry (same numbers for every video)."""
    s = (t or {}).get("summary") or {}
    return (
        s.get("total_frames") == 120
        and float(s.get("fps") or 0) == 30.0
        and float(s.get("processing_time_sec") or 0) == 45.2
    )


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

    # Load saved telemetry (after/before). Recompute from real video files when
    # missing or when it's the old identical mock data.
    telemetry_after = load_telemetry(current_user.id, video_id)
    before_path = f"outputs/{current_user.id}/{video_id}_before/telemetry.json"
    telemetry_before = load_telemetry_from_path(before_path)

    original_path = Path(video.file_path) if video.file_path else None
    stabilized_path = Path(video.stabilized_path) if video.stabilized_path else None

    need_recompute = (
        telemetry_before is None
        or telemetry_after is None
        or _is_mock_telemetry(telemetry_before)
        or _is_mock_telemetry(telemetry_after)
    )

    if need_recompute:
        # Prefer real files: before = original (or stabilized as fallback),
        # after = stabilized (or original as fallback).
        before_src = original_path if original_path and original_path.exists() else stabilized_path
        after_src = stabilized_path if stabilized_path and stabilized_path.exists() else original_path

        telemetry_before = generate_telemetry(
            video_path=before_src,
            algorithm="blue_guard_tracking",
            strength=0.7,
            confidence_threshold=0.7,
            iou_threshold=0.5,
        )
        before_motions = [{"mag": f["jitter_before"]} for f in telemetry_before.get("frames", [])]
        telemetry_after = generate_telemetry(
            video_path=after_src,
            algorithm="blue_guard_tracking",
            strength=0.7,
            confidence_threshold=0.7,
            iou_threshold=0.5,
            reference_motions=before_motions,
        )

        # Persist recomputed telemetry so we don't recompute on every request.
        try:
            out_dir = Path("outputs") / str(current_user.id) / video_id
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "telemetry.json").write_text(__import__("json").dumps(telemetry_after, indent=2), encoding="utf-8")
            before_dir = Path("outputs") / str(current_user.id) / f"{video_id}_before"
            before_dir.mkdir(parents=True, exist_ok=True)
            (before_dir / "telemetry.json").write_text(__import__("json").dumps(telemetry_before, indent=2), encoding="utf-8")
        except Exception:
            pass

    # If no telemetry exists yet (no readable video), return empty honest data.
    if telemetry_before is None:
        telemetry_before = {
            "summary": {
                "total_frames": 0, "fps": 0.0, "jitter_reduction_pct": 0.0,
                "avg_jitter_before": 0.0, "avg_jitter_after": 0.0,
                "frames_with_detections": 0, "low_confidence_frames": [],
                "processing_time_sec": 0.0,
            },
            "frames": [],
        }
    if telemetry_after is None:
        telemetry_after = {
            "summary": {
                "total_frames": 0, "fps": 0.0, "jitter_reduction_pct": 0.0,
                "avg_jitter_before": 0.0, "avg_jitter_after": 0.0,
                "frames_with_detections": 0, "low_confidence_frames": [],
                "processing_time_sec": 0.0,
            },
            "frames": [],
        }

    # Merge real detection stats (from YOLO run) into telemetry frames so the
    # Detection Quality chart shows actual per-video numbers instead of zeros.
    det_stats_path = Path("outputs/detected") / str(current_user.id) / video_id / "detection_stats.json"
    if det_stats_path.exists():
        try:
            det_stats = json.loads(det_stats_path.read_text(encoding="utf-8"))
            per_frame = {p["frame"]: p for p in det_stats.get("per_frame", []) if isinstance(p, dict) and "frame" in p}
            for t in (telemetry_before, telemetry_after):
                frames = t.get("frames") or []
                for i, fr in enumerate(frames, start=1):
                    pf = per_frame.get(fr.get("frame_number", i))
                    if pf:
                        fr["detection_count"] = pf.get("detection_count", 0)
                        fr["avg_confidence"] = pf.get("avg_confidence")
                s = t.get("summary") or {}
                s["frames_with_detections"] = det_stats.get("frames_with_detections", s.get("frames_with_detections", 0))
                s["avg_confidence"] = det_stats.get("avg_confidence", s.get("avg_confidence"))
                t["summary"] = s
        except Exception:
            pass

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
            "avg_confidence": telemetry_after["summary"].get("avg_confidence", telemetry_before["summary"].get("avg_confidence")),
            "processing_time_sec": telemetry_after["summary"].get("processing_time_sec", 0),
        },
    }
