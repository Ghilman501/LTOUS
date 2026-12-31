import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from models import User, Video
from pipeline_service import generate_telemetry, load_telemetry, load_telemetry_from_path

router = APIRouter(prefix="/api/v1/analysis", tags=["analysis"])


def _is_mock_or_empty(t: dict) -> bool:
    """Detect old hardcoded mock telemetry or broken empty telemetry."""
    if not t or not (t.get("frames") or []):
        return True
    s = t.get("summary") or {}
    return (
        s.get("total_frames") == 120
        and float(s.get("fps") or 0) == 30.0
        and float(s.get("processing_time_sec") or 0) == 45.2
    )


def _empty_telemetry() -> dict:
    return {
        "summary": {
            "total_frames": 0,
            "fps": 0.0,
            "jitter_reduction_pct": 0.0,
            "avg_jitter_before": 0.0,
            "avg_jitter_after": 0.0,
            "frames_with_detections": 0,
            "total_detections": 0,
            "unique_tracks": 0,
            "avg_confidence": None,
            "low_confidence_frames": [],
            "processing_time_sec": 0.0,
        },
        "frames": [],
    }


def _find_latest_detection_stats(user_id: int, video_id: str):
    """Find newest valid detection/tracking stats JSON across both detected and stabilized dirs."""
    candidates = [
        Path("outputs/detected") / str(user_id) / video_id / "detection_stats.json",
        Path("outputs/stabilized") / str(user_id) / video_id / f"{video_id}_stats.json",
    ]
    valid = []
    for p in candidates:
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and ("per_frame" in data or "total_detections" in data):
                valid.append((p.stat().st_mtime, data))
        except (OSError, json.JSONDecodeError):
            continue
    if not valid:
        return None
    valid.sort(key=lambda item: item[0], reverse=True)
    return valid[0][1]


@router.get("/{video_id}")
def get_analysis(
    video_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Return before/after analysis data for a video.
    Strictly scoped to current_user.id ownership.
    """
    video = (
        db.query(Video)
        .filter(Video.video_id == video_id, Video.user_id == current_user.id)
        .first()
    )
    if not video:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    after_tel_file = Path("outputs") / str(current_user.id) / video_id / "telemetry.json"
    before_tel_file = Path("outputs") / str(current_user.id) / f"{video_id}_before" / "telemetry.json"

    telemetry_after = load_telemetry(current_user.id, video_id)
    telemetry_before = load_telemetry_from_path(str(before_tel_file))

    original_path = Path(video.file_path) if video.file_path else None
    stabilized_path = Path(video.stabilized_path) if video.stabilized_path else None

    stab_is_newer = False
    if stabilized_path and stabilized_path.is_file() and after_tel_file.is_file():
        try:
            stab_is_newer = stabilized_path.stat().st_mtime > after_tel_file.stat().st_mtime
        except OSError:
            stab_is_newer = False

    need_recompute = (
        _is_mock_or_empty(telemetry_before)
        or _is_mock_or_empty(telemetry_after)
        or stab_is_newer
    )

    if need_recompute:
        before_src = original_path if original_path and original_path.is_file() else stabilized_path
        after_src = stabilized_path if stabilized_path and stabilized_path.is_file() else original_path

        telemetry_before = generate_telemetry(
            video_path=before_src,
            algorithm="blue_guard_tracking",
            strength=0.7,
            confidence_threshold=0.25,
            iou_threshold=0.5,
        )
        before_motions = [{"mag": f["jitter_before"]} for f in telemetry_before.get("frames", [])]
        telemetry_after = generate_telemetry(
            video_path=after_src,
            algorithm="blue_guard_tracking",
            strength=0.7,
            confidence_threshold=0.25,
            iou_threshold=0.5,
            reference_motions=before_motions,
        )

        try:
            if telemetry_after.get("frames"):
                after_tel_file.parent.mkdir(parents=True, exist_ok=True)
                after_tel_file.write_text(json.dumps(telemetry_after, indent=2), encoding="utf-8")
            if telemetry_before.get("frames"):
                before_tel_file.parent.mkdir(parents=True, exist_ok=True)
                before_tel_file.write_text(json.dumps(telemetry_before, indent=2), encoding="utf-8")
        except OSError:
            pass

    if telemetry_before is None:
        telemetry_before = _empty_telemetry()
    if telemetry_after is None:
        telemetry_after = _empty_telemetry()

    det_stats = _find_latest_detection_stats(current_user.id, video_id)
    if det_stats:
        per_frame = {
            int(p["frame"]): p
            for p in det_stats.get("per_frame", [])
            if isinstance(p, dict) and "frame" in p
        }
        for i, fr in enumerate(telemetry_after.get("frames") or [], start=1):
            fnum = int(fr.get("frame_number") or i)
            pf = per_frame.get(fnum)
            if pf:
                fr["detection_count"] = pf.get("detection_count", 0)
                fr["avg_confidence"] = pf.get("avg_confidence")
                fr["track_ids"] = pf.get("track_ids", [])

        s = telemetry_after.get("summary") or {}
        s["frames_with_detections"] = det_stats.get(
            "frames_with_detections", s.get("frames_with_detections", 0)
        )
        s["total_detections"] = det_stats.get("total_detections", s.get("total_detections", 0))
        s["unique_tracks"] = det_stats.get("unique_tracks", s.get("unique_tracks", 0))
        s["avg_confidence"] = det_stats.get("avg_confidence", s.get("avg_confidence"))
        telemetry_after["summary"] = s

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
            "unique_tracks": telemetry_after["summary"].get("unique_tracks", 0),
            "avg_confidence": telemetry_after["summary"].get("avg_confidence"),
            "processing_time_sec": telemetry_after["summary"].get("processing_time_sec", 0),
        },
    }