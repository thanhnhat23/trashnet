"""Runtime settings stored in server/var/settings.json (atomic writes)."""
import copy
import json
import os
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VAR_DIR = Path(os.environ.get("TRASHNET_VAR", ROOT / "var"))
MODELS_DIR = Path(os.environ.get("TRASHNET_MODELS", ROOT / "models"))

DEFAULTS = {
    "api_key": "",
    "devices": {"cam": "", "actuator": ""},
    "device_keys": {"cam": "", "actuator": ""},
    "auto_enabled": False,
    "auto_interval_sec": 3.0,
    "cooldown_sec": 2.0,
    "job_timeout_sec": 30.0,
    "capture": {"res": "svga", "q": 10, "flash": False, "warmup": 2},
    "vote_frames": 5,
    "capture_from_stream": True,
    "blur_min": 40.0,
    "min_area_frac": 0.015,
    "tau": None,
    "delta": None,
    "det_conf": None,
    "det_conf_low": None,
    "det_tau": None,
    # Null follows det_tau (or the detector's threshold). Keys are raw YOLO names.
    "det_tau_by_class": {"Paper": 0.20, "Battery": 0.20, "Electronic": None,
                         "Plastic": None, "Mask": None, "Metal": None},
    "presence_min_diff": 8,
    # anti false-detection on the tray background (detect mode)
    "det_min_area_frac": 0.004,   # a box smaller than this share of the frame is noise
    "det_max_area_frac": 0.80,    # a box covering almost the whole frame is the tray itself
    "det_bg_conf": 0.60,          # below this confidence a box must also differ from the empty-tray photo
    # active-learning pool: uncertain frames are saved for the next training round
    "al_pool": True,
    "al_pool_margin": 0.15,       # also save when the top-2 raw classes are closer than this
    # VND per kg for each bin; only bins with a scale (default: ewaste in bin 2) get a weight and a price.
    "price_per_kg": {"paper": 0, "ewaste": 2000, "other": 0, "plastic": 0},
}


def _merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for key, val in patch.items():
        if key not in base:
            continue
        if isinstance(base[key], dict) and isinstance(val, dict):
            out[key] = _merge(base[key], val)
        else:
            out[key] = val
    return out


class Settings:
    """Thread-safe settings with whitelist merge and atomic persistence."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else VAR_DIR / "settings.json"
        self._lock = threading.Lock()
        self._data = copy.deepcopy(DEFAULTS)
        self._load()

    def _load(self) -> None:
        try:
            self._data = _merge(DEFAULTS, json.loads(self.path.read_text("utf-8")))
        except (OSError, ValueError):
            pass

    def get(self, key: str):
        with self._lock:
            return copy.deepcopy(self._data[key])

    def snapshot(self, hide_secrets: bool = False) -> dict:
        with self._lock:
            data = copy.deepcopy(self._data)
        if hide_secrets:
            data["api_key"] = bool(data["api_key"])
            data["device_keys"] = {k: bool(v) for k, v in data["device_keys"].items()}
        return data

    def update(self, patch: dict) -> dict:
        with self._lock:
            self._data = _merge(self._data, patch)
            data = copy.deepcopy(self._data)
        self._save(data)
        return data

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), "utf-8")
        os.replace(tmp, self.path)

    def device_url(self, role: str) -> str:
        return self.get("devices").get(role, "")

    def device_key(self, role: str) -> str:
        return self.get("device_keys").get(role, "")
