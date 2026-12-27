"""Wires services together; one instance per app."""
import asyncio
import logging
import os
import threading
import time
from typing import Optional

import cv2
import httpx

from config import Settings
from services import discovery, vision
from services.device_clients import ActuatorClient, CameraClient, StreamHub
from services.event_bus import EventBus
from services.history_repo import HistoryRepo
from services.pool import AlPool
from services.backup import DeviceBackup
from services.detector import Detector
from services.inference import Classifier
from services.orchestrator import Orchestrator
from services.rescan import rescan_loop

log = logging.getLogger("app")


class Container:
    def __init__(self, cfg: Optional[Settings] = None, classifier: Optional[Classifier] = None,
                 history: Optional[HistoryRepo] = None, http_port: int = 5001,
                 detector: Optional[Detector] = None, backup: Optional[DeviceBackup] = None):
        self.http_port = http_port
        self.cfg = cfg or Settings()
        self.bus = EventBus()
        self.registry = discovery.Registry(self.cfg, self.bus)
        self.http = httpx.AsyncClient()
        self.cam = CameraClient(self.cfg, self.registry, self.http)
        self.act = ActuatorClient(self.cfg, self.registry, self.http)
        self.hub = StreamHub(self.registry, self.cfg, self.http)
        self.classifier = classifier or Classifier()
        self.detector = detector or Detector()
        self.history = history or HistoryRepo()
        self.backup = backup or DeviceBackup(self.cfg.path.parent / "device_config.json")
        self.ref = vision.TrayReference()
        self.pool = AlPool(self.cfg.path.parent / "al_pool")   # uncertain frames + empty-tray photos for the next training round
        self.orch = Orchestrator(self)
        self.tasks: list[asyncio.Task] = []
        self._extras: list = []
        # Models load in the background so the port opens at once: loading -> ready | error.
        self.model_state = "loading"
        self.model_timings: dict[str, float] = {}
        self._model_t0 = time.monotonic()
        self._model_elapsed = 0.0

    @property
    def ref_path(self):
        """Empty-tray reference lives next to the settings file."""
        return self.cfg.path.parent / "reference.jpg"

    def save_reference(self, frame) -> None:
        self.ref_path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(self.ref_path), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])

    # ---- models ---------------------------------------------------------
    def model_info(self) -> dict:
        elapsed = time.monotonic() - self._model_t0 if self.model_state == "loading" else self._model_elapsed
        return {"state": self.model_state, "available": self.detector.available or self.classifier.available,
                "mode": "detect" if self.detector.available else "classify",
                "error": self.detector.error or self.classifier.error,
                "timings": self.model_timings, "elapsed": round(elapsed, 1)}

    def _load_models(self) -> None:
        """Blocking (run in a thread). Only the model that is used is loaded: the detector; the classifier is the
        fallback when there is no detector. Then one dummy prediction so the first real one is not slow."""
        import numpy as np
        t = self.model_timings

        def timed(name, fn):
            t0 = time.perf_counter()
            try:
                return fn()
            finally:
                t[name] = round(time.perf_counter() - t0, 2)
                log.info("startup: %s %.2fs", name, t[name])

        os.environ.setdefault("YOLO_OFFLINE", "1")        # weights are local: no network checks at import
        os.environ.setdefault("YOLO_AUTOINSTALL", "False")
        need = [m for m in (self.detector, self.classifier) if not m.available and m.model_path.exists()]
        if need:
            try:
                timed("import_torch", lambda: __import__("torch"))
                timed("import_ultralytics", lambda: __import__("ultralytics"))
            except ImportError as exc:   # no torch/ultralytics: the server still starts (injected or fallback models, tests)
                log.error("cannot import the AI runtime: %s", exc)
                self.detector.error = self.detector.error or f"missing runtime: {exc}"
        if timed("detector", self.detector.load):
            log.info("detector ready")
        elif timed("classifier", self.classifier.load):
            log.info("classifier ready (no detector: %s)", self.detector.error)
        else:
            log.warning("no model: detector %s; classifier %s", self.detector.error, self.classifier.error)
        try:   # warm-up only for real models (tests inject a predict function)
            if self.detector.available and getattr(self.detector, "_model", None) is not None:
                timed("warmup", lambda: self.detector.detect(np.zeros((480, 640, 3), np.uint8)))
            elif self.classifier.available and getattr(self.classifier, "_model", None) is not None:
                timed("warmup", lambda: self.classifier.frame_probs([np.zeros((224, 224, 3), np.uint8)]))
        except Exception as exc:  # noqa: BLE001
            log.warning("warm-up failed: %s", exc)

    def _models_done(self) -> None:
        self.model_state = "ready" if (self.detector.available or self.classifier.available) else "error"
        self._model_elapsed = time.monotonic() - self._model_t0
        self.model_timings["total"] = round(self._model_elapsed, 2)
        self.bus.publish("model", self.model_info())

    def _start_models(self, background: Optional[bool]) -> None:
        preloaded = self.detector.available or self.classifier.available   # tests inject predict functions
        if background is None:
            background = not preloaded
        self._model_t0 = time.monotonic()
        if not background:
            self._load_models()
            self._models_done()
            return
        self.model_state = "loading"
        loop = asyncio.get_running_loop()

        def work():
            try:
                self._load_models()
            except Exception as exc:  # noqa: BLE001
                log.error("model load crashed: %s", exc)
                self.detector.error = self.detector.error or str(exc)
            loop.call_soon_threadsafe(self._models_done)

        threading.Thread(target=work, name="model-load", daemon=True).start()   # daemon: Ctrl+C never waits for it

    async def start(self, network: bool = True, background_models: Optional[bool] = None) -> None:
        self._start_models(background_models)
        if self.ref_path.exists():
            img = cv2.imread(str(self.ref_path))
            if img is not None:
                self.ref.set(img)
        self.orch.auto = bool(self.cfg.get("auto_enabled"))
        if network:
            self._extras.append(await discovery.start_udp(self.registry))
            self._extras.append(await discovery.start_mdns(self.registry, self.http_port))
        self.tasks = [asyncio.create_task(self.orch.auto_loop()), asyncio.create_task(self.orch.status_loop()),
                      asyncio.create_task(rescan_loop(self))]

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.hub.stop()
        for extra in self._extras:
            if extra is None:
                continue
            if hasattr(extra, "async_close"):
                await extra.async_close()
            elif hasattr(extra, "close"):
                extra.close()
        await self.http.aclose()
