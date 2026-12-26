"""Replay the committed single-item camera photos with the server's detector."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
os.environ.setdefault("YOLO_OFFLINE", "1")
from services.detector import Det, Detector, iou  # noqa: E402


def main():
    folder = ROOT / "data/dataset/labeled"
    names = (folder / "classes.txt").read_text(encoding="utf-8").splitlines()
    paths = subprocess.check_output(
        ["git", "ls-files", "data/dataset/labeled/images/*.jpg"], cwd=ROOT, text=True
    ).splitlines()
    det = Detector(ROOT / "server/models/trashnet-det.pt", ROOT / "server/models/det_metrics.json")
    if not det.load():
        raise RuntimeError(det.error)
    import torch
    import ultralytics

    times = []
    examples = {}
    counts = {name: {"photos": 0, "matches": 0} for name in names}
    matrix = {actual: dict.fromkeys([*names, "no_box"], 0) for actual in names}
    missed = 0
    for path in paths:
        frame = cv2.imread(str(ROOT / path))
        h, w = frame.shape[:2]
        rows = (folder / "labels" / (Path(path).stem + ".txt")).read_text().strip().splitlines()
        if len(rows) != 1:
            continue
        cls, x, y, bw, bh = map(float, rows[0].split())
        target = Det(round((x-bw/2)*w), round((y-bh/2)*h), round((x+bw/2)*w), round((y+bh/2)*h), 1, int(cls))
        actual = names[int(cls)]
        stats = counts[actual]
        stats["photos"] += 1
        if not times:
            for _ in range(5):
                det.detect(frame)
        start = time.perf_counter()
        boxes = det.detect(frame)
        times.append(1000 * (time.perf_counter() - start))
        if not boxes:
            missed += 1
            matrix[actual]["no_box"] += 1
            continue
        top = max(boxes, key=lambda box: box.conf)
        matrix[actual][top.raw] += 1
        if top.raw == actual and iou(top, target) >= 0.5:
            stats["matches"] += 1
            if top.conf > examples.get(top.raw, {}).get("score", 0):
                examples[top.raw] = {"photo": path, "score": round(top.conf, 4),
                                     "box": [top.x1, top.y1, top.x2, top.y2]}
    print(json.dumps({
        "model_sha256": hashlib.sha256(det.model_path.read_bytes()).hexdigest(),
        "platform": platform.system(), "python": platform.python_version(), "torch": torch.__version__,
        "ultralytics": ultralytics.__version__, "device": str(det._model.predictor.device),
        "gpu": torch.cuda.get_device_name() if torch.cuda.is_available() else None,
        "imgsz": det.imgsz, "conf": det.conf, "warmup": 5, "tracked": len(paths),
        "single_item": len(times), "no_detection": missed,
        "matches": sum(row["matches"] for row in counts.values()), "classes": counts,
        "top_class_confusion": matrix,
        "median_ms": round(float(np.median(times)), 2), "p95_ms": round(float(np.percentile(times, 95)), 2),
        "highest_scoring_matches": examples,
    }, indent=2))


if __name__ == "__main__":
    main()
