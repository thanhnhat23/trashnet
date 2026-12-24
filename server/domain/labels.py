"""Bin labels loaded from shared/labels.json (single source of truth)."""
import json
from pathlib import Path

_CANDIDATES = [
    Path(__file__).resolve().parents[2] / "shared" / "labels.json",
    Path(__file__).resolve().parents[1] / "labels.json",
]


def _load(filename: str):
    for candidate in _CANDIDATES:
        path = candidate.with_name(filename)
        if path.exists():
            return json.loads(path.read_text("utf-8"))
    raise FileNotFoundError(filename)


DETECT_CLASSES: list[str] = _load("detect_classes.json")
DETECT_NAMES = {name.casefold(): name for name in DETECT_CLASSES}
BINS: list[dict] = _load("labels.json")["bins"]
LABEL_IDS: list[str] = [b["id"] for b in sorted(BINS, key=lambda b: b["bin"])]
FALLBACK = "other"

CANONICAL_MAP = {
    "paper": "paper",
    "battery": "ewaste",
    "electronic": "ewaste",
    "ewaste": "ewaste",
    "mask": "other",
    "metal": "other",
    "other": "other",
    "plastic": "plastic",
}


def to_canonical(name: str) -> str:
    key = str(name).strip().lower()
    return CANONICAL_MAP.get(key, key if key in LABEL_IDS else FALLBACK)


def get(label: str) -> dict:
    """Return bin metadata for a label id, falling back to 'other'."""
    canon = to_canonical(label)
    for b in BINS:
        if b["id"] == canon:
            return b
    return next(b for b in BINS if b["id"] == FALLBACK)


def bin_of(label: str) -> int:
    return get(label)["bin"]
