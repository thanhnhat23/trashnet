"""Device configuration backup: server/var/device_config.json.

The actuator keeps its calibration in NVS flash, which a full erase (clean_flash.bat) wipes. The server therefore copies the
calibration and the scale data to this file whenever they change (a save from the web, the terminal or the scale card) and
pushes them back when a board reports that it has none saved."""
import copy
import json
import os
import threading
import time
from pathlib import Path

from config import VAR_DIR


class DeviceBackup:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else VAR_DIR / "device_config.json"
        self._lock = threading.Lock()
        self._data: dict = {}
        try:
            self._data = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            pass

    def get(self, role: str) -> dict:
        with self._lock:
            return copy.deepcopy(self._data.get(role, {}))

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def put(self, role: str, key: str, value: dict) -> bool:
        """Store value; returns True when it changed the file."""
        with self._lock:
            slot = self._data.setdefault(role, {})
            if slot.get(key) == value:
                return False
            slot[key] = value
            slot["updated"] = time.time()
            data = copy.deepcopy(self._data)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)
        return True
