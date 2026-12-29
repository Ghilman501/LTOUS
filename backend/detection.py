from collections import Counter
from pathlib import Path
import cv2
from ultralytics import YOLO


WEIGHTS_PATH = "weights/best.pt"
TEST_VIDEO_PATH = "test_video.mp4"
OUTPUT_VIDEO_PATH = "test_detected_tracked.mp4"

CONF_THRESHOLD = 0.70
IOU_THRESHOLD = 0.50

model = YOLO(WEIGHTS_PATH)

cap = cv2.VideoCapture(TEST_VIDEO_PATH)
if not cap.isOpened():
    raise RuntimeError(f"Video open nahi ho saki: {TEST_VIDEO_PATH}")

fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

fourcc = cv2.VideoWriter_fourcc(*"mp4v")
writer = cv2.VideoWriter(OUTPUT_VIDEO_PATH, fourcc, fps, (width, height))

frame_idx = 0
frames_with_detections = 0
total_boxes = 0
unique_ids = set()
class_counts = Counter()

while True:
    ret, frame = cap.read()
    if not ret:
        break

    frame_idx += 1

    results = model.track(
        frame,
        persist=True,
        tracker="botsort.yaml",
        conf=CONF_THRESHOLD,
        iou=IOU_THRESHOLD,
        verbose=False,
    )

    result = results[0]
    annotated = result.plot()
    writer.write(annotated)

    
    cv2.imshow("CanSat Detection & Tracking", annotated)
    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

    if result.boxes is not None and len(result.boxes) > 0:
        frames_with_detections += 1
        total_boxes += len(result.boxes)

        for cid in result.boxes.cls.cpu().numpy().astype(int):
            class_counts[model.names.get(cid, str(cid))] += 1

        if result.boxes.id is not None:
            for tid in result.boxes.id.cpu().numpy().astype(int):
                unique_ids.add(int(tid))

cap.release()
writer.release()
cv2.destroyAllWindows()

print("\n--- Summary ---")
print(f"Frames processed       : {frame_idx}/{total_frames}")
print(f"Frames with detections : {frames_with_detections}")
print(f"Total boxes drawn      : {total_boxes}")
print(f"Unique track IDs       : {len(unique_ids)} -> {sorted(list(unique_ids))}")
print(f"Class counts           : {dict(class_counts)}")
print(f"Saved output video     : {Path(OUTPUT_VIDEO_PATH).resolve()}")