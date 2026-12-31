import logging
import math
import shutil
import subprocess
import uuid
from pathlib import Path

import cv2
from ultralytics import YOLO

logger = logging.getLogger(__name__)

WEIGHTS_PATH = Path(__file__).parent / "weights" / "best.pt"
TRACKER_CONFIG = Path(__file__).parent / "botsort_cansat.yaml"
CONF_THRESHOLD = 0.25   # BoT-SORT ko blur/partial frames recover karne ke liye low conf
IOU_THRESHOLD = 0.50
IMG_SIZE = 960          # chhote guards ko saaf dekhne ke liye resolution

# Post-BoT-SORT ID recovery (IoU=0 wale CanSat whip-pan jumps ke liye)
MAX_REID_GAP_SEC = 1.5      # lost ID ko kitni der tak yaad rakhna hai (seconds)
MAX_REID_DIST_RATIO = 0.30  # frame diagonal ka max distance (0.30 = 30%)

# Drawing style (existing blue boxes ke mutabiq BGR)
BOX_COLOR = (255, 0, 0)
TEXT_COLOR = (255, 255, 255)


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


def _class_name(names, cls_id: int) -> str:
    if isinstance(names, dict):
        return str(names.get(cls_id, f"class_{cls_id}"))
    if isinstance(names, (list, tuple)) and 0 <= cls_id < len(names):
        return str(names[cls_id])
    return f"class_{cls_id}"


def _draw_box(frame, x1: int, y1: int, x2: int, y2: int, label: str) -> None:
    cv2.rectangle(frame, (x1, y1), (x2, y2), BOX_COLOR, 2)
    (tw, th), baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
    ly1 = max(0, y1 - th - baseline - 6)
    ly2 = ly1 + th + baseline + 6
    cv2.rectangle(frame, (x1, ly1), (x1 + tw + 8, ly2), BOX_COLOR, -1)
    cv2.putText(
        frame,
        label,
        (x1 + 4, ly1 + th + 2),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        TEXT_COLOR,
        2,
        cv2.LINE_AA,
    )


def run_detection_with_stats(
    input_path: Path,
    output_path: Path,
    conf: float = CONF_THRESHOLD,
    iou: float = IOU_THRESHOLD,
):
    """
    Run YOLOv8 detection + BoT-SORT tracking + Center-Distance ID Recovery.
    Fixes ID switches caused by IoU=0 whip-pan camera jumps after brief misses.
    """
    input_path = Path(input_path)
    output_path = Path(output_path)

    if not WEIGHTS_PATH.is_file():
        logger.error("YOLO weights not found: %s", WEIGHTS_PATH)
        return {"ok": False, "error": f"YOLO weights not found: {WEIGHTS_PATH}"}

    if not input_path.is_file():
        logger.error("Input video not found: %s", input_path)
        return {"ok": False, "error": f"Input video not found: {input_path}"}

    if TRACKER_CONFIG.is_file():
        tracker_arg = str(TRACKER_CONFIG)
    else:
        logger.warning("botsort_cansat.yaml not found at %s; falling back to default botsort.yaml", TRACKER_CONFIG)
        tracker_arg = "botsort.yaml"

    yolo_conf = min(float(conf), CONF_THRESHOLD)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_out = output_path.with_name(f"temp_{output_path.stem}_{uuid.uuid4().hex}.mp4")

    # Fresh YOLO instance per job keeps BoT-SORT tracker isolated & thread-safe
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

    frame_diag = math.hypot(width, height)
    max_reid_gap_frames = max(30, int(round(fps * MAX_REID_GAP_SEC)))
    max_reid_dist = frame_diag * MAX_REID_DIST_RATIO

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

    # Canonical ID lock state
    raw_unique_ids = set()
    raw_to_canon = {}   # raw BoT-SORT id -> stable canonical id
    canon_state = {}    # canonical id -> {"center": (cx, cy), "last_seen": frame_num}
    next_canon_id = 1

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            results = model.track(
                frame,
                persist=True,
                tracker=tracker_arg,
                conf=yolo_conf,
                iou=iou,
                imgsz=IMG_SIZE,
                verbose=False,
            )
            result = results[0]
            frames_written += 1
            annotated = frame.copy()

            frame_dets = []
            boxes = result.boxes
            if boxes is not None and len(boxes) > 0:
                for box in boxes:
                    x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
                    c = float(box.conf[0].item()) if box.conf is not None else 0.0
                    cls_id = int(box.cls[0].item()) if box.cls is not None else 0
                    raw_id = int(box.id[0].item()) if box.id is not None else None
                    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                    frame_dets.append({
                        "xyxy": (x1, y1, x2, y2),
                        "center": (cx, cy),
                        "conf": c,
                        "cls_name": _class_name(model.names, cls_id),
                        "raw_id": raw_id,
                        "canon_id": None,
                    })
                    if raw_id is not None:
                        raw_unique_ids.add(raw_id)

            # Step A: Pehle known active raw BoT-SORT IDs ko unki canonical ID wapas do
            used_canon_ids = set()
            unmatched_indices = []
            for idx, det in enumerate(frame_dets):
                rid = det["raw_id"]
                if rid is None:
                    continue
                if rid in raw_to_canon and raw_to_canon[rid] not in used_canon_ids:
                    cid = raw_to_canon[rid]
                    det["canon_id"] = cid
                    used_canon_ids.add(cid)
                else:
                    unmatched_indices.append(idx)

            # Step B: Nayi raw ID ko closest recently-lost canonical ID se match karo
            if unmatched_indices:
                lost_cids = [
                    cid for cid, st in canon_state.items()
                    if cid not in used_canon_ids
                    and 1 <= (frames_written - st["last_seen"]) <= max_reid_gap_frames
                ]
                pairs = []
                for idx in unmatched_indices:
                    cx, cy = frame_dets[idx]["center"]
                    for cid in lost_cids:
                        lx, ly = canon_state[cid]["center"]
                        dist = math.hypot(cx - lx, cy - ly)
                        if dist <= max_reid_dist:
                            pairs.append((dist, idx, cid))

                pairs.sort(key=lambda item: item[0])
                assigned_det = set()
                for _dist, idx, cid in pairs:
                    if idx in assigned_det or cid in used_canon_ids:
                        continue
                    det = frame_dets[idx]
                    rid = det["raw_id"]
                    det["canon_id"] = cid
                    used_canon_ids.add(cid)
                    assigned_det.add(idx)
                    # Purani stale raw key hata kar nayi raw ID ko canonical ID se link karo
                    for old_r in [k for k, v in raw_to_canon.items() if v == cid]:
                        del raw_to_canon[old_r]
                    raw_to_canon[rid] = cid

                # Step C: Jo phir bhi match na ho (asli naya guard), usay nayi canonical ID do
                for idx in unmatched_indices:
                    if idx in assigned_det:
                        continue
                    det = frame_dets[idx]
                    rid = det["raw_id"]
                    cid = next_canon_id
                    next_canon_id += 1
                    det["canon_id"] = cid
                    used_canon_ids.add(cid)
                    raw_to_canon[rid] = cid

            # Boxes draw karo aur per-frame stats collect karo
            frame_count = 0
            frame_conf_sum = 0.0
            frame_track_ids = []
            for det in frame_dets:
                x1, y1, x2, y2 = det["xyxy"]
                c = det["conf"]
                cid = det["canon_id"]
                cls_name = det["cls_name"]

                if cid is not None:
                    canon_state[cid] = {"center": det["center"], "last_seen": frames_written}
                    label = f"id:{cid} {cls_name} {c:.2f}"
                    frame_track_ids.append(cid)
                else:
                    label = f"{cls_name} {c:.2f}"

                _draw_box(annotated, x1, y1, x2, y2, label)
                frame_count += 1
                total_detections += 1
                conf_sum += c
                frame_conf_sum += c

            if frame_count > 0:
                frames_with_detections += 1

            per_frame.append({
                "frame": frames_written,
                "detection_count": frame_count,
                "track_ids": frame_track_ids,
                "avg_confidence": round(frame_conf_sum / frame_count, 4) if frame_count else None,
            })
            writer.write(annotated)
    finally:
        cap.release()
        writer.release()

    if frames_written == 0 or not temp_out.is_file() or temp_out.stat().st_size == 0:
        logger.error("No frames written for: %s", input_path)
        temp_out.unlink(missing_ok=True)
        return {"ok": False, "error": "No frames written"}

    _encode_h264(temp_out, output_path)
    if not (output_path.is_file() and output_path.stat().st_size > 0):
        return {"ok": False, "error": "Encoded output missing or empty"}

    print(
        f"[DETECT] tracker={tracker_arg} conf={yolo_conf} imgsz={IMG_SIZE} "
        f"raw_botsort_ids={len(raw_unique_ids)} -> canonical_ids={len(canon_state)}"
    )

    return {
        "ok": True,
        "tracker": tracker_arg,
        "imgsz": IMG_SIZE,
        "total_frames": frames_written,
        "frames_with_detections": frames_with_detections,
        "total_detections": total_detections,
        "unique_tracks": len(canon_state),
        "raw_botsort_unique_tracks": len(raw_unique_ids),
        "avg_confidence": round(conf_sum / total_detections, 4) if total_detections else 0.0,
        "per_frame": per_frame,
    }


def run_detection(
    input_path: Path,
    output_path: Path,
    conf: float = CONF_THRESHOLD,
    iou: float = IOU_THRESHOLD,
):
    """Backward-compatible wrapper returning the stats dict."""
    return run_detection_with_stats(input_path, output_path, conf=conf, iou=iou)