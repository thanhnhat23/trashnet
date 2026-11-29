"""Active-learning pool: frames the model was unsure about, plus empty-tray photos, saved for the next training round.

Layout (YOLO style, so X-AnyLabeling / ml/al_review.py open it directly):
    al_pool/<name>.jpg   full frame
    al_pool/<name>.txt   the model's best guess as a YOLO label (class cx cy w h, normalised) - a starting point to correct
    al_pool/<name>.json  why it was saved, the 7 raw scores, the decision
    al_pool/empty/<name>.jpg + empty .txt   empty tray = pure background, teaches the model what is NOT an item
"""
import json
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

log = logging.getLogger("pool")


class AlPool:
    def __init__(self, root: Path, max_files: int = 500) -> None:
        self.root = Path(root)
        self.max_files = max_files
        self._lock = threading.Lock()

    def _name(self) -> str:
        return time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]

    def _write(self, folder: Path, frame: np.ndarray, label_line: str, meta: Optional[dict]) -> str:
        folder.mkdir(parents=True, exist_ok=True)
        name = self._name()
        cv2.imwrite(str(folder / f"{name}.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        (folder / f"{name}.txt").write_text(label_line, "utf-8")
        if meta is not None:
            (folder / f"{name}.json").write_text(json.dumps(meta, ensure_ascii=False), "utf-8")
        return name

    def _trim(self, folder: Path) -> None:
        """Keep the newest max_files images; the oldest go first (with their .txt/.json)."""
        imgs = sorted(folder.glob("*.jpg"))
        for old in imgs[:-self.max_files] if len(imgs) > self.max_files else []:
            for ext in (".jpg", ".txt", ".json"):
                old.with_suffix(ext).unlink(missing_ok=True)

    def save_uncertain(self, frame: np.ndarray, box: Optional[list], raw_index: Optional[int], meta: dict) -> str:
        """box = [x1, y1, x2, y2] in pixels (the model's guess); raw_index = its raw class index (None: unknown)."""
        h, w = frame.shape[:2]
        line = ""
        if box and raw_index is not None:
            x1, y1, x2, y2 = box
            line = f"{raw_index} {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} {(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}\n"
        with self._lock:
            name = self._write(self.root, frame, line, {**meta, "box": box, "frame": [w, h], "saved_at": time.time()})
            self._trim(self.root)
        return name

    def save_empty(self, frame: np.ndarray) -> str:
        with self._lock:
            name = self._write(self.root / "empty", frame, "", {"kind": "empty_tray", "saved_at": time.time()})
            self._trim(self.root / "empty")
        return name

    def counts(self) -> dict:
        n = lambda p: len(list(p.glob("*.jpg"))) if p.exists() else 0   # noqa: E731
        return {"uncertain": n(self.root), "empty": n(self.root / "empty")}
