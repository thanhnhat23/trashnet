"""YOLO detection (bounding boxes) used to find AND classify the waste on the tray."""
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

import numpy as np

from config import MODELS_DIR, ROOT
from domain import labels

log = logging.getLogger("detect")
DEFAULT_CONF = 0.20
DEFAULT_CONF_LOW = 0.08
DEFAULT_TAU = 0.35

# (rgb image, min confidence) -> rows of (x1, y1, x2, y2, conf, class_index in labels.LABEL_IDS)
DetectFn = Callable[[np.ndarray, float], Sequence[Sequence[float]]]


@dataclass
class Det:
    x1: int
    y1: int
    x2: int
    y2: int
    conf: float
    cls: int
    raw: str = ""   # the model's own class name before bin mapping; "" when unknown

    @property
    def label(self) -> str:
        return labels.LABEL_IDS[self.cls]

    @property
    def area(self) -> int:
        return max(0, self.x2 - self.x1) * max(0, self.y2 - self.y1)

    def shifted(self, dx: int, dy: int) -> "Det":
        return Det(self.x1 + dx, self.y1 + dy, self.x2 + dx, self.y2 + dy, self.conf, self.cls, self.raw)

    def passes(self, tau: float, overrides: Optional[dict] = None) -> bool:
        threshold = (overrides or {}).get(self.raw)
        return self.raw != "Other" and self.conf > 0 and self.conf >= (tau if threshold is None else threshold)


def iou(a: Det, b: Det) -> float:
    ix = max(0, min(a.x2, b.x2) - max(a.x1, b.x1))
    iy = max(0, min(a.y2, b.y2) - max(a.y1, b.y1))
    inter = ix * iy
    union = a.area + b.area - inter
    return inter / union if union else 0.0


def class_scores(dets: Sequence[Det], target: Det, min_iou: float = 0.3) -> np.ndarray:
    """Highest confidence of every class among boxes on the same object (IoU with target).
    YOLO scores are per class and do not sum to 1: this is what the model 'thought' of each bin."""
    out = np.zeros(len(labels.LABEL_IDS))
    for d in dets:
        if d is target or iou(d, target) >= min_iou:
            out[d.cls] = max(out[d.cls], d.conf)
    return out


def raw_scores(dets: Sequence[Det], target: Det, min_iou: float = 0.3) -> dict[str, float]:
    """Same as class_scores but per RAW class of the model, for tuning the training."""
    out: dict[str, float] = {}
    for d in dets:
        if d.raw and (d is target or iou(d, target) >= min_iou):
            out[d.raw] = max(out.get(d.raw, 0.0), d.conf)
    return out


def best_detection(dets: Sequence[Det]) -> Optional[Det]:
    """Highest-confidence box, with ties broken by area."""
    return max(dets, key=lambda d: (round(d.conf, 3), d.area), default=None)


def distinct_detections(dets: Sequence[Det]) -> list[Det]:
    """Keep separate objects while folding near-identical boxes with competing class labels."""
    objects = []
    for det in sorted(dets, key=lambda d: (round(d.conf, 3), d.area), reverse=True):
        if all(iou(det, other) < 0.7 for other in objects):
            objects.append(det)
    return objects


def vote_detections(per_frame: Sequence[Optional[Det]], weights: Sequence[float], tau: float = DEFAULT_TAU,
                    overrides: Optional[dict] = None):
    """Weighted class vote over frames. Returns (label_probs, best_det_of_winning_class)."""
    score = np.zeros(len(labels.LABEL_IDS))
    for d, w in zip(per_frame, weights):
        if d is not None:
            score[d.cls] += d.conf * w
    total = score.sum()
    if total <= 0:
        return None, None
    # A strict majority of confident frames beats even a very sharp outlier.
    eligible = [d for d in per_frame if d is not None and d.passes(tau, overrides)]
    counts = np.bincount([d.cls for d in eligible], minlength=len(score))
    majority = counts.max() * 2 > len(per_frame)
    probs = counts / counts.sum() if majority else score / total
    win = int(np.argmax(probs))
    source = eligible if majority else per_frame
    cands = [d for d in source if d is not None and d.cls == win]
    best = max(cands, key=lambda d: d.conf)
    # Agreement is checked separately. Do not penalize 3/5 votes at 35% twice.
    raw_sum: dict[str, float] = {}
    for d in cands:
        if d.raw:
            raw_sum[d.raw] = raw_sum.get(d.raw, 0.0) + d.conf
    raw = max(raw_sum, key=raw_sum.get) if raw_sum else ""
    mean = float(np.mean([d.conf for d in cands]))
    best = Det(best.x1, best.y1, best.x2, best.y2, mean, win, raw)
    return probs, best


def validation_metrics(weights: Path, report: Path) -> dict:
    """Attach only evaluations of these exact weights. Missing reports never block inference."""
    try:
        data = json.loads(report.read_text("utf-8"))
        if not isinstance(data, dict) or not data.get("model_sha256"):
            return {}
        digest = hashlib.sha256()
        with weights.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != data["model_sha256"]:
            return {}
    except (OSError, ValueError):
        return {}
    result = {}
    keys = ("map50", "map50_95", "precision", "recall")
    for split in ("val_real", "val_mixed"):
        row = data.get(split)
        if not isinstance(row, dict) or not isinstance(row.get("metrics"), dict):
            continue
        scores, n = row["metrics"], row.get("unique_images")
        if type(n) is int and n > 0 and all(type(scores.get(k)) in (float, int) and 0 <= scores[k] <= 1 for k in keys):
            result[split] = {"val_images": n, **{k: scores[k] for k in keys}}
    return result


class Detector:
    def __init__(self, model_path: Path | None = None, metrics_path: Path | None = None,
                 predict_fn: Optional[DetectFn] = None):
        self.model_path = Path(model_path) if model_path else MODELS_DIR / "trashnet-det.pt"
        self.metrics_path = Path(metrics_path) if metrics_path else MODELS_DIR / "det_metrics.json"
        self.imgsz = 640
        self.conf = DEFAULT_CONF
        self.conf_low = DEFAULT_CONF_LOW
        self.tau = DEFAULT_TAU
        self.metrics: dict = {}
        self.validation: dict = {}
        self.error = ""
        self._fn = predict_fn
        self._model = None
        self._order: dict[int, int] = {}
        self._raw: dict[int, str] = {}      # model class index -> raw class name
        self.last_ms = 0.0                  # duration of the last predict call
        self.avg_ms = 0.0                   # moving average of it
        self.calls = 0
        self._read_metrics()

    @property
    def available(self) -> bool:
        return self._fn is not None

    def _read_metrics(self) -> None:
        try:
            self.metrics = json.loads(self.metrics_path.read_text("utf-8"))
        except (OSError, ValueError):
            return
        self.imgsz = int(self.metrics.get("imgsz", self.imgsz))
        self.conf = float(self.metrics.get("conf", self.conf))
        self.conf_low = float(self.metrics.get("conf_low", self.conf_low))
        self.tau = float(self.metrics.get("tau", self.tau))

    def load(self) -> bool:
        if self._fn is not None:
            return True
        if not self.model_path.exists():
            self.error = f"model not found: {self.model_path.name}"
            return False
        try:
            from ultralytics import YOLO
            self._model = YOLO(str(self.model_path))
            self.validation = validation_metrics(self.model_path, ROOT.parent / "docs" / "split-evaluation.json")
            names = {int(k): v for k, v in self._model.names.items()}
            self._order = {i: labels.LABEL_IDS.index(labels.to_canonical(n)) for i, n in names.items() if labels.to_canonical(n) in labels.LABEL_IDS}
            self._raw = {i: str(n) for i, n in names.items() if i in self._order}
            self._fn = self._yolo_detect
            self._read_metrics()
            return True
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            log.error("detector load failed: %s", exc)
            return False

    def _yolo_detect(self, bgr: np.ndarray, conf: float):
        res = self._model.predict(source=bgr, imgsz=self.imgsz, conf=conf, iou=0.5, verbose=False)[0]
        rows = []
        for (x1, y1, x2, y2), c, k in zip(res.boxes.xyxy.cpu().numpy(), res.boxes.conf.cpu().numpy(),
                                          res.boxes.cls.cpu().numpy()):
            if int(k) in self._order:
                rows.append((x1, y1, x2, y2, float(c), self._order[int(k)], self._raw.get(int(k), "")))
        return rows

    def detect(self, frame_bgr: np.ndarray, conf: Optional[float] = None) -> list[Det]:
        """All detections above conf on the full frame (BGR in, pixel boxes out)."""
        if not self.available:
            raise RuntimeError("detector not loaded")
        h, w = frame_bgr.shape[:2]
        t0 = time.perf_counter()
        # Ultralytics accepts OpenCV BGR arrays and converts to RGB internally.
        # Injected predictors retain their original RGB contract.
        pixels = frame_bgr if self._model is not None else frame_bgr[:, :, ::-1]
        rows = self._fn(np.ascontiguousarray(pixels), self.conf if conf is None else conf)
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        self.avg_ms = self.last_ms if not self.calls else 0.8 * self.avg_ms + 0.2 * self.last_ms
        self.calls += 1
        out = []
        for row in rows:   # (x1, y1, x2, y2, conf, bin class[, raw class name])
            x1, y1, x2, y2, c, k = row[:6]
            raw = str(row[6]).strip() if len(row) > 6 else ""
            if raw:
                # Only named target classes may select a dedicated bin. Numeric
                # indices can mean different things across model versions.
                raw = labels.DETECT_NAMES.get(raw.casefold(), "Other")
                k = labels.LABEL_IDS.index(labels.to_canonical(raw))
            d = Det(int(max(0, x1)), int(max(0, y1)), int(min(w, x2)), int(min(h, y2)), float(c), int(k), raw)
            if d.area > 0:
                out.append(d)
        return out

    def detect_in(self, frame_bgr: np.ndarray, roi: tuple[int, int, int, int], conf: float) -> list[Det]:
        """Low-confidence pass restricted to a region (used when the change cue fires but the full pass is silent)."""
        x1, y1, x2, y2 = roi
        sub = frame_bgr[y1:y2, x1:x2]
        return [d.shifted(x1, y1) for d in self.detect(sub, conf)]

    def raw_index(self, name: str) -> Optional[int]:
        """Pool labels use the current dataset order even with a legacy checkpoint."""
        names = labels.DETECT_CLASSES
        return names.index(name) if name in names else None

    def info(self) -> dict:
        """What the web 'model' card shows: file, size, training metrics, thresholds, speed."""
        m = self.metrics
        scores = self.validation.get("val_real") or self.validation.get("val_mixed") or {}
        active = [self._raw[i] for i in sorted(self._raw)] or labels.DETECT_CLASSES
        try:
            st = self.model_path.stat()
            size_mb, mtime = round(st.st_size / 1e6, 1), st.st_mtime
        except OSError:
            size_mb, mtime = None, None
        return {"file": self.model_path.name, "size_mb": size_mb, "mtime": mtime, "loaded": self._model is not None,
                "classes": [name for name in active if name in labels.DETECT_CLASSES or name.lower() in labels.LABEL_IDS], "source": m.get("source"),
                "validation": self.validation, "trained_at": m.get("trained_at"),
                "precision": scores.get("precision"), "recall": scores.get("recall"),
                "val_images": scores.get("val_images"), "imgsz": self.imgsz, "conf": self.conf,
                "conf_low": self.conf_low, "tau": self.tau, "map50": scores.get("map50"), "map50_95": scores.get("map50_95"),
                "epoch": m.get("epoch"), "ms_last": round(self.last_ms, 1), "ms_avg": round(self.avg_ms, 1), "calls": self.calls}
