from pathlib import Path
from ultralytics import YOLO
import cv2

WEIGHTS_PATH = str(Path(__file__).parent / "weights" / "best.pt")
CONF_THRESHOLD = 0.70
IOU_THRESHOLD = 0.50

_model = None


def get_model():
    global _model
    if _model is None:
        _model = YOLO(WEIGHTS_PATH)
    return _model


def run_detection(input_path: Path, output_path: Path, conf: float = CONF_THRESHOLD, iou: float = IOU_THRESHOLD) -> bool:
    model = get_model()
    cap = cv2.VideoCapture(str(input_path))
    if not cap.isOpened():
        return False

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(output_path), fourcc, fps, (width, height))

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        results = model(frame, conf=conf, iou=iou, verbose=False)
        annotated = results[0].plot()
        writer.write(annotated)

    cap.release()
    writer.release()
    return output_path.exists()
