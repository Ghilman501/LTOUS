import logging
import shutil
import subprocess
from pathlib import Path

import cv2
from ultralytics import YOLO

logger = logging.getLogger(__name__)

WEIGHTS_PATH = Path(__file__).parent / "weights" / "best.pt"
CONF_THRESHOLD = 0.70
IOU_THRESHOLD = 0.50


def _encode_h264(temp_path: Path, output_path: Path) -> None:
    """Convert OpenCV mp4v output to browser-safe H.264 MP4."""
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", str(temp_path),
                "-c:v", "libx264", "-preset", "fast", "-crf", "20",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                str(output_path),
            ],
            check=True,
        )
        if temp_path.exists():
            temp_path.unlink()
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        logger.warning("ffmpeg H.264 encode failed (%s); falling back to raw mp4v output.", exc)
        if output_path.exists():
            output_path.unlink()
        shutil.move(str(temp_path), str(output_path))


def run_detection_with_stats(
    input_path: Path,
    output_path: Path,
    conf: float = CONF_THRESHOLD,
    iou: float = IOU_THRESHOLD,
):
    """
    Run YOLOv8 tracking. Returns a stats dict on success, or None on failure.
    Stats are also usable by analysis (per-frame detection counts/confidence).
    """
    if not WEIGHTS_PATH.is_file():
        logger.error("YOLO weights not found: %s", WEIGHTS_PATH)
        return {"ok": False, "error": f"YOLO weights not found: {WEIGHTS_PATH}"}

    if not input_path.is_file():
        logger.error("Input video not found: %s", input_path)
        return {"ok": False, "error": f"Input video not found: {input_path}"}

    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_out = output_path.with_name(f"temp_{output_path.stem}.mp4")

    # Fresh YOLO instance per job keeps BoT-SORT tracker isolated & thread-safe across videos
    model = YOLO(str(WEIGHTS_PATH))

    cap = cv2.VideoCapture(str(input_path))
    if not cap.isOpened():
        logger.error("Could not open video: %s", input_path)
        return {"ok": False, "error": f"Could not open video: {input_path}"}

    fps = float(cap.get(cv2.CAP_PROP_FPS)) or 30.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    if width <= 0 or height <= 0:
        cap.release()
        logger.error("Invalid video dimensions (%dx%d): %s", width, height, input_path)
        return {"ok": False, "error": f"Invalid video dimensions: {width}x{height}"}

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(temp_out), fourcc, fps, (width, height))
    if not writer.isOpened():
        cap.release()
        logger.error("Could not open VideoWriter for: %s", temp_out)
        return {"ok": False, "error": f"Could not open VideoWriter for: {temp_out}"}

    frames_written = 0
    total_detections = 0
    frames_with_detections = 0
    conf_sum = 0.0
    per_frame = []
    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            results = model.track(
                frame,
                persist=True,
                tracker="botsort.yaml",
                conf=conf,
                iou=iou,
                verbose=False,
            )
            result = results[0]
            annotated = result.plot()
            writer.write(annotated)
            frames_written += 1

            frame_count = 0
            frame_conf_sum = 0.0
            boxes = result.boxes
            if boxes is not None and len(boxes) > 0:
                for box in boxes:
                    frame_count += 1
                    total_detections += 1
                    c = float(box.conf[0].item()) if box.conf is not None else 0.0
                    conf_sum += c
                    frame_conf_sum += c
            if frame_count > 0:
                frames_with_detections += 1
            per_frame.append({
                "frame": frames_written,
                "detection_count": frame_count,
                "avg_confidence": round(frame_conf_sum / frame_count, 4) if frame_count else None,
            })
    finally:
        cap.release()
        writer.release()

    if frames_written == 0 or not temp_out.is_file() or temp_out.stat().st_size == 0:
        logger.error("No frames written for: %s", input_path)
        if temp_out.exists():
            temp_out.unlink()
        return {"ok": False, "error": "No frames written"}

    _encode_h264(temp_out, output_path)
    if not (output_path.is_file() and output_path.stat().st_size > 0):
        return {"ok": False, "error": "Encoded output missing or empty"}

    return {
        "ok": True,
        "total_frames": frames_written,
        "frames_with_detections": frames_with_detections,
        "total_detections": total_detections,
        "avg_confidence": round(conf_sum / total_detections, 4) if total_detections else 0.0,
        "per_frame": per_frame,
    }


def run_detection(
    input_path: Path,
    output_path: Path,
    conf: float = CONF_THRESHOLD,
    iou: float = IOU_THRESHOLD,
):
    """Backward-compatible wrapper returning the stats dict (truthy) or None."""
    stats = run_detection_with_stats(input_path, output_path, conf=conf, iou=iou)
    return stats