import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import cv2
import numpy as np


# ===================== ORIGINAL SETTINGS (UNCHANGED) =====================
START_INDEX = 1
END_INDEX = 13
TEMP_OUT = 'temp_blue_locked.mp4'  # Legacy reference; stabilize_video now uses a unique temp file per job.

# When True, a stray (missing guard) frame is copied through untouched instead of
# writing a flat/black frame. Keeps the output comparable and avoids black gaps
# before downstream detection. Set False to reproduce the original black-frame behaviour.
PASSTHROUGH_BLANK_FRAMES = True

# False = purani kharab vidX.mp4 overwrite karke nayi clean file banayega
SKIP_EXISTING = False

# Options: 'leftmost', 'rightmost', 'center', 'largest'
SELECT_MODE = 'largest'

# Stability tuning for multi-guard & fast-spinning CanSat videos
MAX_JUMP_PX = 350   # Allows larger frame-to-frame jumps during rapid CanSat spin
SMOOTH_ALPHA = 0.7  # 1.0 = no smoothing (instant), 0.5-0.7 = smoother center lock

# Blue uniform HSV range (matches the guard in your video)
LOWER_BLUE = np.array([95, 60, 40])
UPPER_BLUE = np.array([135, 255, 255])
# =========================================================================

# Border polish settings (live frame ko bilkul touch nahi karte)
SEAM_FEATHER_PX = 12       # 24 se kam: edge tighter, zyada frame sharp rahega
BORDER_SOFTEN_KERNEL = 35  # 71 se kam: halka natural texture baaqi rahega
GUARD_PAD_RATIO = 0.14     # 0.20 se kam: kam area inpaint hoga, border clean rahega


def select_target(candidates, mode, center_x, center_y):
    if mode == 'leftmost':
        return min(candidates, key=lambda c: c[0])
    elif mode == 'rightmost':
        return max(candidates, key=lambda c: c[0])
    elif mode == 'largest':
        return max(candidates, key=lambda c: c[2])
    else:  # 'center'
        return min(candidates, key=lambda c: np.hypot(c[0] - center_x, c[1] - center_y))


def apply_clean_border(frame, guard_mask, M, dx, dy, w, h):
    """
    Sirf black border ki jagah clean, line-free, sharp BORDER_REFLECT_101 fill lagata hai.
    Original frame ki position, rotation aur center-lock bilkul change nahi hota.
    """
    pad_left = int(max(0, np.ceil(dx)))
    pad_right = int(max(0, np.ceil(-dx)))
    pad_top = int(max(0, np.ceil(dy)))
    pad_bottom = int(max(0, np.ceil(-dy)))

    # Real shifted frame (BORDER_REPLICATE prevents black subpixel fringe on seam)
    live_frame = cv2.warpAffine(
        frame, M, (w, h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE
    )

    if pad_left == 0 and pad_right == 0 and pad_top == 0 and pad_bottom == 0:
        return live_frame

    # Check if any blue guard lies in the edge strip that gets reflected into the border
    touches_edge = (
        (pad_left > 0 and np.any(guard_mask[:, :min(w, pad_left + 40)] > 0)) or
        (pad_right > 0 and np.any(guard_mask[:, max(0, w - pad_right - 40):] > 0)) or
        (pad_top > 0 and np.any(guard_mask[:min(h, pad_top + 40), :] > 0)) or
        (pad_bottom > 0 and np.any(guard_mask[max(0, h - pad_bottom - 40):, :] > 0))
    )

    if touches_edge:
        sw, sh = max(1, w // 4), max(1, h // 4)
        small_m = cv2.resize(guard_mask, (sw, sh), interpolation=cv2.INTER_LINEAR)
        small_m = (small_m > 0).astype(np.uint8) * 255

        dk = max(9, int(min(sw, sh) * GUARD_PAD_RATIO) | 1)
        kernel_d = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (dk, dk))
        small_dilated = cv2.dilate(small_m, kernel_d, iterations=1)

        if np.any(small_dilated == 0):
            small_src = cv2.resize(frame, (sw, sh), interpolation=cv2.INTER_AREA)
            small_clean = cv2.inpaint(small_src, small_dilated, inpaintRadius=7, flags=cv2.INPAINT_TELEA)
            inpainted_full = cv2.resize(small_clean, (w, h), interpolation=cv2.INTER_LINEAR)
            dilated_full = cv2.resize(small_dilated, (w, h), interpolation=cv2.INTER_NEAREST)

            # Sirf guard wale pixels replace karo, baqi poora background 100% sharp rakho
            bg_src = frame.copy()
            bg_src[dilated_full > 0] = inpainted_full[dilated_full > 0]
        else:
            bg_src = frame
    else:
        bg_src = frame

    # Seamless sharp mirror border (no lines/barcodes, no wrap seams, no blocks)
    border_bg = cv2.warpAffine(
        bg_src, M, (w, h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REFLECT_101
    )

    if BORDER_SOFTEN_KERNEL >= 3:
        k = max(3, (BORDER_SOFTEN_KERNEL // 4) | 1)
        small_bg = cv2.resize(border_bg, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)
        small_bg = cv2.GaussianBlur(small_bg, (k, k), 0)
        border_bg = cv2.resize(small_bg, (w, h), interpolation=cv2.INTER_LINEAR)

    # Smooth feather strictly along shifted inner edges (outer screen edges stay 100% sharp)
    local_alpha = np.ones((h, w), dtype=np.float32)
    f = min(SEAM_FEATHER_PX, w // 4, h // 4)
    if f >= 2:
        ramp = np.linspace(0.0, 1.0, f, dtype=np.float32)
        if dx > 0:
            local_alpha[:, :f] = np.minimum(local_alpha[:, :f], ramp[None, :])
        if dx < 0:
            local_alpha[:, -f:] = np.minimum(local_alpha[:, -f:], ramp[None, ::-1])
        if dy > 0:
            local_alpha[:f, :] = np.minimum(local_alpha[:f, :], ramp[:, None])
        if dy < 0:
            local_alpha[-f:, :] = np.minimum(local_alpha[-f:, :], ramp[::-1, None])

    alpha = cv2.warpAffine(
        local_alpha, M, (w, h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0.0
    )[:, :, None]

    locked_frame = live_frame.astype(np.float32) * alpha + border_bg.astype(np.float32) * (1.0 - alpha)
    return np.clip(locked_frame, 0, 255).astype(np.uint8)


def stabilize_video(input_path, final_output_path):
    """
    User's original stabilization method - Blue Guard Tracking + Clean Border.
    Uses a unique temp file per job so concurrent runs never collide.
    """
    input_p = Path(input_path)
    final_out = Path(final_output_path)
    final_out.parent.mkdir(parents=True, exist_ok=True)
    temp_out = final_out.with_name(f"temp_blue_{uuid.uuid4().hex}.mp4")

    cap = cv2.VideoCapture(str(input_p))
    if not cap.isOpened():
        print(f"    -> Skipped (could not open video): {input_p}")
        return False

    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS)

    if w <= 0 or h <= 0 or fps <= 0:
        cap.release()
        print(f"    -> Skipped (invalid video): {input_p}")
        return False

    out = cv2.VideoWriter(str(temp_out), cv2.VideoWriter_fourcc(*'mp4v'), fps, (w, h))
    if not out.isOpened():
        cap.release()
        print(f"    -> Could not open VideoWriter: {temp_out}")
        return False

    center_x, center_y = w / 2.0, h / 2.0
    locked_cx, locked_cy = None, None
    kernel = np.ones((5, 5), np.uint8)
    frames_written = 0

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            mask = cv2.inRange(hsv, LOWER_BLUE, UPPER_BLUE)

            # Clean up tiny specks (exact original)
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

            candidates = []
            guard_mask = np.zeros((h, w), dtype=np.uint8)
            for cnt in contours:
                area = cv2.contourArea(cnt)
                if area > 150:  # ignore tiny blue noise
                    x, y, bw, bh = cv2.boundingRect(cnt)
                    candidates.append((x + bw / 2.0, y + bh / 2.0, area))
                    cv2.drawContours(guard_mask, [cnt], -1, 255, thickness=-1)

            if candidates:
                if locked_cx is None:
                    # Frame 1: Deterministic target selection (exact original)
                    chosen = select_target(candidates, SELECT_MODE, center_x, center_y)
                    locked_cx, locked_cy = chosen[0], chosen[1]
                else:
                    # Subsequent frames: prefer matches inside MAX_JUMP_PX (exact original)
                    nearby = [
                        c for c in candidates
                        if np.hypot(c[0] - locked_cx, c[1] - locked_cy) <= MAX_JUMP_PX
                    ]
                    if nearby:
                        chosen = min(nearby, key=lambda c: np.hypot(c[0] - locked_cx, c[1] - locked_cy))
                        locked_cx = SMOOTH_ALPHA * chosen[0] + (1.0 - SMOOTH_ALPHA) * locked_cx
                        locked_cy = SMOOTH_ALPHA * chosen[1] + (1.0 - SMOOTH_ALPHA) * locked_cy
                    else:
                        # Re-lock instead of freezing on a dead coordinate (exact original)
                        chosen = select_target(candidates, SELECT_MODE, center_x, center_y)
                        locked_cx, locked_cy = chosen[0], chosen[1]

                dx = center_x - locked_cx
                dy = center_y - locked_cy
                M = np.array([[1, 0, dx], [0, 1, dy]], dtype=np.float32)

                locked_frame = apply_clean_border(frame, guard_mask, M, dx, dy, w, h)
                out.write(locked_frame)
            else:
                # No blue guard visible in this frame (exact original)
                locked_cx, locked_cy = None, None
                if PASSTHROUGH_BLANK_FRAMES:
                    out.write(frame)
                else:
                    out.write(np.zeros_like(frame))

            frames_written += 1
    finally:
        cap.release()
        out.release()

    if frames_written == 0 or not temp_out.is_file() or temp_out.stat().st_size == 0:
        temp_out.unlink(missing_ok=True)
        return False

    # Re-encode to H.264 for full browser compatibility
    try:
        subprocess.run([
            'ffmpeg', '-y', '-loglevel', 'error',
            '-i', str(temp_out),
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '18',
            '-pix_fmt', 'yuv420p',
            '-movflags', '+faststart',
            str(final_out),
        ], check=True)
        temp_out.unlink(missing_ok=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        print("    -> ffmpeg not found, saving raw OpenCV output directly.")
        if final_out.exists():
            final_out.unlink()
        shutil.move(str(temp_out), str(final_out))

    return final_out.is_file() and final_out.stat().st_size > 0


# ===================== LTOUS INTEGRATION =====================

def run_ltous_pipeline(
    video_path: Optional[Path],
    algorithm: str = "blue_guard_tracking",
    strength: float = 0.8,
    confidence_threshold: float = 0.25,
    iou_threshold: float = 0.5,
    user_id: Optional[int] = None,
    video_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Real LTOUS Video Analytics Pipeline:
      1. OpenCV video stabilization (User's Blue Guard Tracking method)
      2. YOLOv8 object detection (weights/best.pt)
      3. BoT-SORT multi-object tracking (botsort_cansat.yaml + canonical ID lock)
    """
    if video_path is None or not Path(video_path).is_file():
        return {
            "ok": False,
            "pipeline": "ltous-v1",
            "status": "failed",
            "error": "Input video file not found",
            "stub": False,
        }

    if user_id is not None and video_id is not None:
        out_dir = Path("outputs/stabilized") / str(user_id) / video_id
        final_filename = f"stabilized_detected_{video_id}.mp4"
    else:
        out_dir = Path("outputs/stabilized") / "misc"
        final_filename = f"stabilized_detected_{uuid.uuid4().hex}.mp4"

    out_dir.mkdir(parents=True, exist_ok=True)
    final_path = out_dir / final_filename

    det_result = run_stabilization_and_detection(
        input_path=Path(video_path),
        output_path=final_path,
        conf=confidence_threshold,
        iou=iou_threshold,
        user_id=user_id,
        video_id=video_id,
    )

    if not det_result.get("ok"):
        return {
            "ok": False,
            "pipeline": "ltous-v1",
            "status": "failed",
            "error": det_result.get("error", "Pipeline failed"),
            "stub": False,
        }

    saved_telemetry_path = None
    telemetry = None
    if user_id is not None and video_id is not None:
        stats_clean = {k: val for k, val in det_result.items() if k not in {"ok", "error"}}
        try:
            (out_dir / f"{video_id}_stats.json").write_text(
                json.dumps(stats_clean, indent=2), encoding="utf-8"
            )
        except OSError:
            pass
        telemetry = load_telemetry(user_id, video_id)
        if telemetry is not None:
            saved_telemetry_path = _telemetry_dir(user_id, video_id) / "telemetry.json"

    summary = (telemetry or {}).get("summary") or {}
    return {
        "ok": True,
        "pipeline": "ltous-v1",
        "input_file": str(video_path),
        "output_path": str(final_path),
        "output_filename": final_filename,
        "algorithm": algorithm,
        "tracker": det_result.get("tracker", "botsort_cansat.yaml"),
        "strength": strength,
        "confidence_threshold": confidence_threshold,
        "iou_threshold": iou_threshold,
        "status": "completed",
        "unique_tracks": det_result.get("unique_tracks", 0),
        "total_detections": det_result.get("total_detections", 0),
        "metrics": {
            "jitter_reduction_pct": summary.get("jitter_reduction_pct", 0.0),
            "avg_jitter_before": summary.get("avg_jitter_before", 0.0),
            "avg_jitter_after": summary.get("avg_jitter_after", 0.0),
            "total_frames": summary.get("total_frames", det_result.get("total_frames", 0)),
            "frames_with_detections": det_result.get("frames_with_detections", 0),
            "unique_tracks": det_result.get("unique_tracks", 0),
            "total_detections": det_result.get("total_detections", 0),
            "avg_confidence": det_result.get("avg_confidence", 0.0),
            "processing_time_seconds": summary.get("processing_time_sec", 0.0),
        },
        "telemetry_path": str(saved_telemetry_path) if saved_telemetry_path else None,
        "stub": False,
        "message": "Pipeline completed: stabilization + YOLOv8 detection + BoT-SORT tracking.",
    }


def run_stabilization(
    input_path: Path,
    output_path: Path,
    user_id: Optional[int] = None,
    video_id: Optional[str] = None,
    per_frame: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Run the user's stabilize_video method on a single video file.
    Saves stabilized output to output_path and generates before/after telemetry.
    """
    input_path = Path(input_path)
    output_path = Path(output_path)

    start_time = time.time()
    success = stabilize_video(str(input_path), str(output_path))
    elapsed = time.time() - start_time

    if not success or not output_path.is_file():
        return {
            "status": "failed",
            "error": "Invalid video file or stabilization failed",
        }

    output_size = output_path.stat().st_size

    # Telemetry for ORIGINAL input video (before)
    telemetry_before = generate_telemetry(
        video_path=input_path,
        algorithm="blue_guard_tracking",
        strength=SMOOTH_ALPHA,
        confidence_threshold=0.25,
        iou_threshold=0.5,
        processing_time_sec=elapsed,
    )

    # Telemetry for STABILIZED video (after), referencing "before" motion
    before_motions = [{"mag": f["jitter_before"]} for f in telemetry_before.get("frames", [])]
    telemetry_after = generate_telemetry(
        video_path=output_path,
        algorithm="blue_guard_tracking",
        strength=SMOOTH_ALPHA,
        confidence_threshold=0.25,
        iou_threshold=0.5,
        processing_time_sec=elapsed,
        reference_motions=before_motions,
    )

    saved_telemetry_after_path = None
    saved_telemetry_before_path = None
    if user_id is not None and video_id is not None:
        telemetry_after = _apply_detection_to_telemetry(telemetry_after, per_frame)
        saved_telemetry_after_path = save_telemetry(user_id, video_id, telemetry_after)
        before_dir = Path("outputs") / str(user_id) / f"{video_id}_before"
        before_dir.mkdir(parents=True, exist_ok=True)
        before_p = before_dir / "telemetry.json"
        with before_p.open("w", encoding="utf-8") as f:
            json.dump(telemetry_before, f, indent=2)
        saved_telemetry_before_path = before_p

    return {
        "status": "completed",
        "input_file": str(input_path),
        "output_file": str(output_path),
        "output_size": output_size,
        "processing_time_seconds": round(elapsed, 2),
        "method": "blue_guard_tracking",
        "select_mode": SELECT_MODE,
        "max_jump_px": MAX_JUMP_PX,
        "smooth_alpha": SMOOTH_ALPHA,
        "telemetry_path": str(saved_telemetry_after_path) if saved_telemetry_after_path else None,
        "telemetry_before_path": str(saved_telemetry_before_path) if saved_telemetry_before_path else None,
        "metrics": {
            "jitter_reduction_pct": telemetry_after["summary"]["jitter_reduction_pct"],
            "frames_with_detections": telemetry_after["summary"]["frames_with_detections"],
            "processing_time_sec": telemetry_after["summary"]["processing_time_sec"],
            "before_jitter_avg": telemetry_before["summary"]["avg_jitter_before"],
            "after_jitter_avg": telemetry_after["summary"]["avg_jitter_after"],
        },
    }


def run_stabilization_and_detection(
    input_path: Path,
    output_path: Path,
    conf: float = 0.25,
    iou: float = 0.50,
    user_id: Optional[int] = None,
    video_id: Optional[str] = None,
    stage_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Combined pipeline:
      1. Stabilize input_path into a temporary file (Blue Guard Tracking) & save clean telemetry.
      2. Run YOLOv8 + BoT-SORT tracking on the temp file into output_path.
      3. Merge detection/tracking stats into telemetry and save detection_stats.json.
      4. Delete the temporary stabilized file so only the final video remains.
    """
    from detect_service import run_detection_with_stats

    input_path = Path(input_path)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_stab = output_path.with_name(f"temp_stab_{uuid.uuid4().hex}.mp4")

    start_time = time.time()
    try:
        if stage_callback:
            stage_callback("stabilizing")

        stab_result = run_stabilization(
            input_path=input_path,
            output_path=temp_stab,
            user_id=user_id,
            video_id=video_id,
        )
        if stab_result.get("status") != "completed" or not temp_stab.is_file():
            return {"ok": False, "error": stab_result.get("error", "Stabilization failed")}

        if stage_callback:
            stage_callback("detecting")

        det_result = run_detection_with_stats(temp_stab, output_path, conf=conf, iou=iou)
        if not det_result.get("ok"):
            return det_result

        total_elapsed = round(time.time() - start_time, 2)

        if user_id is not None and video_id is not None:
            telemetry = load_telemetry(user_id, video_id)
            if telemetry:
                telemetry = _apply_detection_to_telemetry(telemetry, det_result.get("per_frame"))
                telemetry["summary"]["unique_tracks"] = det_result.get("unique_tracks", 0)
                telemetry["summary"]["avg_confidence"] = det_result.get("avg_confidence", 0.0)
                telemetry["summary"]["processing_time_sec"] = total_elapsed
                save_telemetry(user_id, video_id, telemetry)

            det_dir = Path("outputs/detected") / str(user_id) / video_id
            det_dir.mkdir(parents=True, exist_ok=True)
            stats_clean = {k: val for k, val in det_result.items() if k not in {"ok", "error"}}
            (det_dir / "detection_stats.json").write_text(
                json.dumps(stats_clean, indent=2), encoding="utf-8"
            )

        return det_result
    finally:
        temp_stab.unlink(missing_ok=True)


def _apply_detection_to_telemetry(
    telemetry: Dict[str, Any],
    per_frame: Optional[List[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Merge per-frame detection & tracking info into telemetry['frames'] by real frame_number."""
    if not per_frame:
        return telemetry

    frames = telemetry.get("frames") or []
    pf_map = {p["frame"]: p for p in per_frame if isinstance(p, dict) and "frame" in p}
    for frame in frames:
        det = pf_map.get(frame.get("frame_number"))
        if det:
            frame["detection_count"] = det.get("detection_count") or 0
            frame["avg_confidence"] = det.get("avg_confidence")
            frame["track_ids"] = det.get("track_ids", [])

    telemetry["summary"]["frames_with_detections"] = sum(
        1 for p in per_frame if p.get("detection_count")
    )
    return telemetry


def _motion_series_from_video(video_path: Optional[Path], max_frames: int = 600) -> Dict[str, Any]:
    """
    Compute per-frame global motion (dx, dy, magnitude) from the actual video.
    Uses phase correlation on downscaled grayscale frames (fast, deterministic).
    Preserves true 1-based video frame_number even when stride sampling > 1.
    """
    if video_path is None:
        return {"fps": 30.0, "total_frames": 0, "motions": []}
    path = Path(video_path)
    if not path.exists():
        return {"fps": 30.0, "total_frames": 0, "motions": []}

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return {"fps": 30.0, "total_frames": 0, "motions": []}

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    motions = []
    prev_gray = None
    frame_idx = 0
    stride = max(1, total_frames // max_frames) if total_frames > 0 else 1

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if frame_idx % stride != 0:
            frame_idx += 1
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = cv2.resize(gray, (320, 180), interpolation=cv2.INTER_AREA)
        gray = gray.astype(np.float32)

        dx = dy = 0.0
        if prev_gray is not None:
            (shift, _resp) = cv2.phaseCorrelate(prev_gray, gray)
            dx = float(shift[0])
            dy = float(shift[1])
        motions.append({
            "dx": dx,
            "dy": dy,
            "mag": float((dx * dx + dy * dy) ** 0.5),
            "frame_number": frame_idx + 1,
        })
        prev_gray = gray
        frame_idx += 1
        if len(motions) >= max_frames:
            break

    cap.release()
    if total_frames <= 0:
        total_frames = frame_idx
    return {"fps": fps or 30.0, "total_frames": total_frames, "motions": motions, "stride": stride}


def generate_telemetry(
    video_path: Optional[Path],
    algorithm: str,
    strength: float,
    confidence_threshold: float,
    iou_threshold: float,
    processing_time_sec: float = 0.0,
    reference_motions: Optional[List[Dict[str, float]]] = None,
) -> Dict[str, Any]:
    """
    Generate per-frame telemetry derived from the actual video.
    - jitter = frame-to-frame global motion magnitude (px, on downscaled frame)
    - before: measured on the original/input video
    - after:  measured on the stabilized/output video
    """
    measured = _motion_series_from_video(video_path)
    fps = float(measured["fps"] or 30.0)
    total_frames = int(measured["total_frames"] or 0)
    motions = measured["motions"]

    if not motions:
        return {
            "summary": {
                "total_frames": total_frames,
                "fps": fps,
                "jitter_reduction_pct": 0.0,
                "avg_jitter_before": 0.0,
                "avg_jitter_after": 0.0,
                "frames_with_detections": 0,
                "low_confidence_frames": [],
                "processing_time_sec": round(float(processing_time_sec or 0.0), 2),
            },
            "frames": [],
        }

    ref = reference_motions or []
    frames = []
    low_confidence_frames = []
    frames_with_detections = 0
    total_jitter_before = 0.0
    total_jitter_after = 0.0

    for i, m in enumerate(motions):
        frame_number = int(m.get("frame_number", i + 1))
        timestamp_ms = round(((frame_number - 1) / fps) * 1000, 2)
        motion_mag = float(m["mag"])
        dx = round(float(m["dx"]), 3)
        dy = round(float(m["dy"]), 3)

        if ref and i < len(ref):
            jitter_before = float(ref[i]["mag"])
            jitter_after = motion_mag
        else:
            jitter_before = motion_mag
            jitter_after = motion_mag

        jitter_before = round(jitter_before, 4)
        jitter_after = round(jitter_after, 4)

        total_jitter_before += jitter_before
        total_jitter_after += jitter_after

        frames.append({
            "frame_number": frame_number,
            "timestamp_ms": timestamp_ms,
            "jitter_before": jitter_before,
            "jitter_after": jitter_after,
            "dx": dx,
            "dy": dy,
            "detection_count": 0,
            "avg_confidence": None,
            "track_ids": [],
        })

    n = len(frames)
    avg_jitter_before = round(total_jitter_before / n, 4) if n else 0.0
    avg_jitter_after = round(total_jitter_after / n, 4) if n else 0.0
    if avg_jitter_before > 0:
        jitter_reduction_pct = round(((avg_jitter_before - avg_jitter_after) / avg_jitter_before) * 100, 2)
    else:
        jitter_reduction_pct = 0.0
    jitter_reduction_pct = max(-100.0, min(100.0, jitter_reduction_pct))

    return {
        "summary": {
            "total_frames": total_frames,
            "fps": round(fps, 3),
            "jitter_reduction_pct": jitter_reduction_pct,
            "avg_jitter_before": avg_jitter_before,
            "avg_jitter_after": avg_jitter_after,
            "frames_with_detections": frames_with_detections,
            "low_confidence_frames": low_confidence_frames,
            "processing_time_sec": round(float(processing_time_sec or 0.0), 2),
        },
        "frames": frames,
    }


def _telemetry_dir(user_id: int, video_id: str) -> Path:
    d = Path("outputs") / str(user_id) / video_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_telemetry(user_id: int, video_id: str, telemetry: Dict[str, Any]) -> Path:
    """Persist telemetry JSON to outputs/{user_id}/{video_id}/telemetry.json."""
    d = _telemetry_dir(user_id, video_id)
    p = d / "telemetry.json"
    with p.open("w", encoding="utf-8") as f:
        json.dump(telemetry, f, indent=2)
    return p


def load_telemetry(user_id: int, video_id: str) -> Optional[Dict[str, Any]]:
    """Load telemetry JSON if it exists, else None."""
    p = _telemetry_dir(user_id, video_id) / "telemetry.json"
    if not p.exists():
        return None
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_telemetry_from_path(path_str: str) -> Optional[Dict[str, Any]]:
    """Load telemetry JSON from a specific file path."""
    p = Path(path_str)
    if not p.exists():
        return None
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)


def stabilize_kalman(cap, strength: float):
    """Kalman Filter based stabilization - TODO: Implement"""
    pass


def stabilize_optical_flow(cap, strength: float):
    """Optical Flow based stabilization - TODO: Implement"""
    pass


def stabilize_dis(cap, strength: float):
    """DIS (Dense Inverse Search) stabilization - TODO: Implement"""
    pass


def bot_sort_track(detections):
    """BoT-SORT multi-object tracking - handled via detect_service.py"""
    pass


def compute_metrics(frames, detections, tracks):
    """Compute pipeline metrics - TODO: Implement"""
    pass