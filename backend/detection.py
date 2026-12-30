import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from fastapi.responses import FileResponse
from ultralytics import YOLO

# ===================== PATHS & SETTINGS =====================
BASE_DIR = Path(__file__).resolve().parent

# Apne backend folder structure ke mutabiq env var ya path change kar sakte hain
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", BASE_DIR / "uploads"))
OUTPUT_DIR = Path(os.getenv("DETECTED_DIR", BASE_DIR / "outputs" / "detected"))
EXPORT_DIR = Path(os.getenv("EXPORT_DIR", BASE_DIR / "outputs" / "exports"))

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
EXPORT_DIR.mkdir(parents=True, exist_ok=True)

# best.pt dhoondhne ki order (env var -> same folder -> parent folder)
def _resolve_model_path() -> Path:
    env_path = os.getenv("YOLO_MODEL_PATH")
    if env_path:
        return Path(env_path)
    for candidate in (
        BASE_DIR / "best.pt",
        BASE_DIR.parent / "best.pt",
        Path.cwd() / "best.pt",
    ):
        if candidate.is_file():
            return candidate
    return BASE_DIR / "best.pt"

MODEL_PATH = _resolve_model_path()

# Agar best.pt mein sirf guard class hai to None rehne dein.
# Agar multiple classes hain aur sirf specific class IDs detect karni hon, e.g. [0]
TARGET_CLASSES: Optional[List[int]] = None

VIDEO_EXTS = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".MP4", ".MOV")
EXPORT_MEDIA_TYPES = {
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "avi": "video/x-msvideo",
    "webm": "video/webm",
    "mkv": "video/x-matroska",
}

# Accent color matching Detection.jsx (#FF2E63 -> BGR)
BOX_COLOR = (99, 46, 255)
TEXT_COLOR = (255, 255, 255)
# ============================================================

router = APIRouter(prefix="/detect", tags=["detection"])

_model_lock = threading.Lock()
_model: Optional[YOLO] = None

_jobs_lock = threading.Lock()
_jobs: Dict[str, Dict[str, Any]] = {}


def get_model() -> YOLO:
    """best.pt ko ek hi dafa load karke cache karta hai."""
    global _model
    with _model_lock:
        if _model is None:
            if not MODEL_PATH.is_file():
                raise FileNotFoundError(
                    f"Model file not found at {MODEL_PATH}. "
                    "Set YOLO_MODEL_PATH env var or place best.pt beside detection.py."
                )
            _model = YOLO(str(MODEL_PATH))
        return _model


def _validate_video_id(video_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", video_id):
        raise HTTPException(status_code=400, detail="Invalid video_id format")
    return video_id


def _status_file(video_id: str) -> Path:
    return OUTPUT_DIR / f"detected_{video_id}.status.json"


def _detected_file(video_id: str) -> Path:
    return OUTPUT_DIR / f"detected_{video_id}.mp4"


def _save_job(video_id: str, data: Dict[str, Any]) -> None:
    with _jobs_lock:
        _jobs[video_id] = data
    try:
        _status_file(video_id).write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def _load_job(video_id: str) -> Optional[Dict[str, Any]]:
    with _jobs_lock:
        if video_id in _jobs:
            return dict(_jobs[video_id])
    sf = _status_file(video_id)
    if sf.is_file():
        try:
            data = json.loads(sf.read_text(encoding="utf-8"))
            with _jobs_lock:
                _jobs[video_id] = data
            return data
        except (OSError, json.JSONDecodeError):
            return None
    return None


def find_input_video(video_id: str) -> Path:
    """
    UPLOAD_DIR mein video_id wali raw video dhoondhta hai.
    Agar aapka project MongoDB/SQLite use karta hai to is function ko
    database lookup se replace kar dein.
    """
    for ext in VIDEO_EXTS:
        exact = UPLOAD_DIR / f"{video_id}{ext}"
        if exact.is_file():
            return exact

    for path in sorted(UPLOAD_DIR.iterdir()):
        if not path.is_file():
            continue
        if path.name.startswith("detected_"):
            continue
        if path.stem == video_id or path.name.startswith(f"{video_id}_"):
            if path.suffix in VIDEO_EXTS:
                return path

    raise HTTPException(status_code=404, detail=f"Input video not found for video_id: {video_id}")


def _get_class_name(names: Any, cls_id: int) -> str:
    if isinstance(names, dict):
        return str(names.get(cls_id, f"class_{cls_id}"))
    if isinstance(names, (list, tuple)) and 0 <= cls_id < len(names):
        return str(names[cls_id])
    return f"class_{cls_id}"


def _encode_h264(temp_path: Path, final_path: Path) -> None:
    """OpenCV mp4v output ko browser-compatible H.264 mein convert karta hai."""
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", str(temp_path),
                "-c:v", "libx264", "-preset", "fast", "-crf", "20",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                str(final_path),
            ],
            check=True,
        )
        if temp_path.exists():
            temp_path.unlink()
    except (FileNotFoundError, subprocess.CalledProcessError):
        # ffmpeg na mile to raw OpenCV video save kar do
        if final_path.exists():
            final_path.unlink()
        shutil.move(str(temp_path), str(final_path))


def _clear_old_exports(video_id: str) -> None:
    for old in EXPORT_DIR.glob(f"detected_{video_id}.*"):
        try:
            old.unlink()
        except OSError:
            pass


def run_guard_detection(
    input_path: Path,
    output_path: Path,
    confidence: float = 0.5,
    iou: float = 0.5,
    video_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Core YOLOv8 guard detection function (API aur standalone CLI dono ke liye).
    """
    model = get_model()
    cap = cv2.VideoCapture(str(input_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {input_path}")

    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = float(cap.get(cv2.CAP_PROP_FPS)) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

    if w <= 0 or h <= 0:
        cap.release()
        raise RuntimeError(f"Invalid video dimensions ({w}x{h}) for {input_path}")

    temp_out = output_path.with_name(f"temp_{output_path.name}")
    out = cv2.VideoWriter(str(temp_out), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))

    frame_idx = 0
    frames_with_detection = 0
    total_detections = 0
    max_per_frame = 0
    conf_sum = 0.0
    per_frame_counts: List[Dict[str, Any]] = []

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            results = model.predict(
                source=frame,
                conf=confidence,
                iou=iou,
                classes=TARGET_CLASSES,
                verbose=False,
            )

            frame_count = 0
            frame_max_conf = 0.0
            result = results[0] if results else None
            boxes = result.boxes if result is not None else None

            if boxes is not None and len(boxes) > 0:
                for box in boxes:
                    x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
                    conf_score = float(box.conf[0].item())
                    cls_id = int(box.cls[0].item())
                    cls_name = _get_class_name(model.names, cls_id)

                    frame_count += 1
                    total_detections += 1
                    conf_sum += conf_score
                    frame_max_conf = max(frame_max_conf, conf_score)

                    # Bounding box draw karo
                    cv2.rectangle(frame, (x1, y1), (x2, y2), BOX_COLOR, 2)
                    label = f"{cls_name} {conf_score:.2f}"
                    (tw, th), baseline = cv2.getTextSize(
                        label, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2
                    )
                    label_y1 = max(0, y1 - th - baseline - 6)
                    cv2.rectangle(
                        frame,
                        (x1, label_y1),
                        (x1 + tw + 8, label_y1 + th + baseline + 6),
                        BOX_COLOR,
                        -1,
                    )
                    cv2.putText(
                        frame,
                        label,
                        (x1 + 4, label_y1 + th + 2),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.55,
                        TEXT_COLOR,
                        2,
                        cv2.LINE_AA,
                    )

            if frame_count > 0:
                frames_with_detection += 1
                max_per_frame = max(max_per_frame, frame_count)

            # Top-left clean HUD badge
            hud_text = f"GUARD COUNT: {frame_count}"
            (hw, hh), hb = cv2.getTextSize(hud_text, cv2.FONT_HERSHEY_SIMPLEX, 0.65, 2)
            cv2.rectangle(frame, (12, 12), (24 + hw, 24 + hh + hb), (14, 14, 14), -1)
            cv2.putText(
                frame,
                hud_text,
                (18, 18 + hh),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                TEXT_COLOR,
                2,
                cv2.LINE_AA,
            )

            out.write(frame)
            per_frame_counts.append({
                "frame": frame_idx,
                "count": frame_count,
                "max_conf": round(frame_max_conf, 3),
            })

            frame_idx += 1
            if video_id and total_frames > 0 and (frame_idx % 5 == 0 or frame_idx == total_frames):
                pct = min(95, int((frame_idx / total_frames) * 95))
                _save_job(video_id, {
                    "video_id": video_id,
                    "status": "processing",
                    "progress": pct,
                    "detected_filename": None,
                    "detected_path": None,
                    "error": None,
                })
    finally:
        cap.release()
        out.release()

    if temp_out.exists():
        _encode_h264(temp_out, output_path)

    return {
        "total_frames": frame_idx,
        "frames_with_detection": frames_with_detection,
        "total_detections": total_detections,
        "max_per_frame": max_per_frame,
        "avg_confidence": round(conf_sum / total_detections, 3) if total_detections else 0.0,
        "fps": round(fps, 2),
        "resolution": f"{w}x{h}",
        "per_frame": per_frame_counts,
    }


def _detection_worker(
    video_id: str,
    input_path: Path,
    confidence: float,
    iou: float,
) -> None:
    final_path = _detected_file(video_id)
    try:
        _clear_old_exports(video_id)
        stats = run_guard_detection(
            input_path=input_path,
            output_path=final_path,
            confidence=confidence,
            iou=iou,
            video_id=video_id,
        )
        _save_job(video_id, {
            "video_id": video_id,
            "status": "completed",
            "progress": 100,
            "detected_filename": final_path.name,
            "detected_path": str(final_path),
            "confidence": confidence,
            "iou": iou,
            "stats": stats,
            "error": None,
        })
    except Exception as exc:
        _save_job(video_id, {
            "video_id": video_id,
            "status": "failed",
            "progress": 0,
            "detected_filename": None,
            "detected_path": None,
            "error": str(exc),
        })


# ===================== API ENDPOINTS =====================
@router.post("/{video_id}")
def start_detection(
    video_id: str,
    background_tasks: BackgroundTasks,
    confidence: float = Query(0.5, ge=0.0, le=1.0),
    iou: float = Query(0.5, ge=0.0, le=1.0),
):
    video_id = _validate_video_id(video_id)
    input_path = find_input_video(video_id)

    initial_state = {
        "video_id": video_id,
        "status": "processing",
        "progress": 0,
        "detected_filename": None,
        "detected_path": None,
        "confidence": confidence,
        "iou": iou,
        "error": None,
    }
    _save_job(video_id, initial_state)
    background_tasks.add_task(_detection_worker, video_id, input_path, confidence, iou)
    return initial_state


@router.get("/{video_id}/status")
def get_detection_status(video_id: str):
    video_id = _validate_video_id(video_id)
    job = _load_job(video_id)
    if job is not None:
        return job

    # Agar status file missing ho magar detected file maujood ho
    det_path = _detected_file(video_id)
    if det_path.is_file():
        return {
            "video_id": video_id,
            "status": "completed",
            "progress": 100,
            "detected_filename": det_path.name,
            "detected_path": str(det_path),
            "error": None,
        }

    return {
        "video_id": video_id,
        "status": "idle",
        "progress": 0,
        "detected_filename": None,
        "detected_path": None,
        "error": None,
    }


@router.get("/{video_id}/export")
def export_detected_video(
    video_id: str,
    format: str = Query("mp4", description="Export format: mp4, mov, avi, webm, mkv"),
):
    video_id = _validate_video_id(video_id)
    fmt = format.lower().strip(".")
    if fmt not in EXPORT_MEDIA_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported format '{fmt}'. Allowed: {', '.join(EXPORT_MEDIA_TYPES.keys())}",
        )

    src = _detected_file(video_id)
    if not src.is_file():
        raise HTTPException(status_code=404, detail="Detected video not found. Run detection first.")

    if fmt == "mp4":
        return FileResponse(
            path=str(src),
            media_type=EXPORT_MEDIA_TYPES["mp4"],
            filename=f"detected_{video_id}.mp4",
        )

    export_path = EXPORT_DIR / f"detected_{video_id}.{fmt}"
    if not export_path.is_file():
        codec_args = {
            "mov": ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
            "avi": ["-c:v", "mpeg4", "-q:v", "4"],
            "webm": ["-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0"],
            "mkv": ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p"],
        }[fmt]
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), *codec_args, str(export_path)],
                check=True,
            )
        except FileNotFoundError:
            raise HTTPException(status_code=500, detail="ffmpeg is required for exporting to this format.")
        except subprocess.CalledProcessError as exc:
            raise HTTPException(status_code=500, detail=f"Export conversion failed: {exc}")

    return FileResponse(
        path=str(export_path),
        media_type=EXPORT_MEDIA_TYPES[fmt],
        filename=export_path.name,
    )


# Standalone direct test ke liye: python detection.py input1.mp4 detected1.mp4
if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python detection.py <input_video> [output_video] [confidence] [iou]")
        sys.exit(1)

    in_vid = Path(sys.argv[1])
    out_vid = Path(sys.argv[2]) if len(sys.argv) >= 3 else OUTPUT_DIR / f"detected_{in_vid.name}"
    conf_val = float(sys.argv[3]) if len(sys.argv) >= 4 else 0.5
    iou_val = float(sys.argv[4]) if len(sys.argv) >= 5 else 0.5

    print(f"Running guard detection using {MODEL_PATH} ...")
    summary = run_guard_detection(in_vid, out_vid, confidence=conf_val, iou=iou_val)
    print(f"Saved: {out_vid}")
    print(f"Stats: frames={summary['total_frames']}, detected_frames={summary['frames_with_detection']}, total_boxes={summary['total_detections']}")