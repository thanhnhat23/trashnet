"""Sorting state machine: capture -> presence -> quality -> classify -> dispatch -> wait."""
import asyncio
import json
import logging
import math
import time
from dataclasses import replace
from typing import Optional

import cv2
import numpy as np

from domain import labels
from services import detector as det_mod
from services import inference, vision
from services.device_clients import DeviceError

log = logging.getLogger("sort")


class Orchestrator:
    def __init__(self, c) -> None:
        self.c = c  # container with cfg, bus, cam, act, classifier, history, ref
        self.state = "idle"
        self.auto = False
        self.tray_misaligned = False
        self._lock = asyncio.Lock()
        self._status_lock = asyncio.Lock()
        self.last: Optional[dict] = None
        self.pending: Optional[dict] = None
        self._full_bin = 0           # a bin that was full when an item was due: auto waits until it is emptied
        self._full_flags: Optional[list] = None
        # actuator monitor: the only place that polls GET /status (ESP32 httpd serves one request at a time)
        self.act_status: dict = {}
        self.act_ts = 0.0
        self._act_url = ""
        self._act_evt = asyncio.Event()
        self._fast_until = 0.0
        self._done_status: dict = {}
        self._cfg_seen: dict = {}    # key -> last revision backed up
        self._cfg_tried: dict = {}   # key -> time of the last restore push

    def _set(self, state: str, **extra) -> None:
        self.state = state
        self.c.bus.publish("sort", {"state": state, "auto": self.auto,
                                    "tray_misaligned": self.tray_misaligned, **extra})

    def set_auto(self, enabled: bool) -> None:
        if enabled:
            self.tray_misaligned = False
        self.auto = enabled
        self.c.cfg.update({"auto_enabled": enabled})
        self._set(self.state)

    def _pause_for_alignment(self) -> None:
        log.warning("Auto paused: check tray alignment and home position")
        self.tray_misaligned = True
        self.set_auto(False)

    # ---- reference ---------------------------------------------------
    async def set_reference(self) -> dict:
        cap = self.c.cfg.get("capture")
        frame = vision.decode_jpeg(await self.c.cam.capture(cap["res"], cap["q"]))
        if frame is None:
            raise DeviceError("bad frame")
        self.c.ref.set(frame)
        self.c.save_reference(frame)
        return {"ok": True, "size": [frame.shape[1], frame.shape[0]]}

    # ---- single image (upload / phone) --------------------------------
    def classify_image(self, data: bytes) -> dict:
        frame = vision.decode_jpeg(data)
        if frame is None:
            return {"ok": False, "error": "bad image"}
        if self.c.detector.available:
            detections = self._locate(frame)
            if not detections:
                return {"ok": True, "has_object": False}
            if len(detections) > 1:
                return self._multiple_items(detections, frame, "upload")
            det = detections[0]
            res = self._result(self._decide_det(det, None), self._box_of(det, frame), frame, "upload", False)
            self._attach_item(res, {det.raw: det.conf} if det.raw else {}, det.raw)
            return res
        box = vision.find_object(frame, self.c.ref, self.c.cfg.get("min_area_frac")) if self.c.ref.ready else None
        if self.c.ref.ready and box is None:
            return {"ok": True, "has_object": False}
        crop = vision.crop_box(frame, box)
        probs = self.c.classifier.frame_probs([crop])[0]
        tau, delta = self.c.classifier.thresholds(self.c.cfg.get("tau"), self.c.cfg.get("delta"))
        return self._result(inference.decide(probs, tau, delta), box, frame, "upload", False)

    # ---- full cycle ---------------------------------------------------
    async def run_once(self, source: str = "manual", force: bool = False,
                       first_frame: Optional[np.ndarray] = None) -> dict:
        if self._lock.locked():
            return {"ok": False, "error": "busy"}
        async with self._lock:
            result = {}
            try:
                result = await self._cycle(source, force, first_frame)
            except DeviceError as exc:
                self._set("error", message=str(exc))
                self.c.bus.publish("error", {"message": str(exc)})
                result = {"ok": False, "error": str(exc)}
            finally:
                self.pending = None
                cooldown = float(self.c.cfg.get("cooldown_sec"))
                if self.state != "error":
                    self._set("cooldown", reason=result.get("reason"))
                    await asyncio.sleep(cooldown)
                self._set("idle")
            return result

    RES_W = {"qvga": 320, "cif": 400, "vga": 640, "svga": 800, "xga": 1024, "hd": 1280, "sxga": 1280, "uxga": 1600}

    async def _stream_frames(self, n: int) -> list[np.ndarray]:
        """Take fresh frames from the running MJPEG stream instead of /capture: the stream never freezes and
        there is no extra HTTP round-trip. Only when the stream has the capture resolution and no flash is needed."""
        cap, hub = self.c.cfg.get("capture"), self.c.hub
        if not self.c.cfg.get("capture_from_stream") or not hub.live:
            return []
        frames = []
        for data in await hub.next_frames(n):
            img = vision.decode_jpeg(data)
            if img is None or img.shape[1] != self.RES_W.get(cap["res"], img.shape[1]):
                return []
            frames.append(img)
        return frames if len(frames) == n else []

    async def _grab(self, n: int, first: Optional[np.ndarray]) -> list[np.ndarray]:
        cap = self.c.cfg.get("capture")
        frames = [first] if first is not None else []
        if len(frames) < n:
            frames += await self._stream_frames(n - len(frames))
        for _ in range(n - len(frames) + 2):
            if len(frames) == n:
                break
            data = await self.c.cam.capture(cap["res"], cap["q"], False, cap["warmup"])
            img = vision.decode_jpeg(data)
            if img is not None:
                frames.append(img)
        if len(frames) != n:
            raise DeviceError("invalid camera frames")
        return frames

    @staticmethod
    def _obstructed(frames: list[np.ndarray]) -> bool:
        return any(vision.hand_in_frame(f) for f in frames) or any(
            vision.tray_moving(frames[0], f) for f in frames[1:])

    async def _clear_before_sort(self, last: np.ndarray, result: dict) -> bool:
        # Inference can take long enough for someone to reach back in.
        fresh = await self._stream_frames(1)
        if not fresh:
            cap = self.c.cfg.get("capture")
            frame = vision.decode_jpeg(await self.c.cam.capture(cap["res"], cap["q"]))
            if frame is None:
                return False
            fresh = [frame]
        frame = fresh[0]
        auto = result["source"] == "auto"
        if frame.shape != last.shape or vision.tray_moving(last, frame):
            return False
        if (auto and not self.auto) or vision.hand_in_frame(frame):
            return False
        if auto and self.c.ref.misaligned(frame):
            if self.c.ref.misaligned(last):
                self._pause_for_alignment()
            return False
        # Stability alone cannot confirm presence (small items can disappear).
        if not result["box"]:
            return False
        x1, y1, x2, y2 = result["box"]

        def matches(box):
            if not box:
                return False
            width = max(0, min(x2, box.x + box.w) - max(x1, box.x))
            height = max(0, min(y2, box.y + box.h) - max(y1, box.y))
            return width * height >= 0.3 * min(box.w * box.h, (x2 - x1) * (y2 - y1))

        if self.c.detector.available:
            found = await asyncio.to_thread(self._locate, frame, tray_only=auto)
            if len(found) != 1:
                return False
            d = found[0]
            if result["confidence"] > 0 and d.conf == 0:
                return False
            if not matches(self._box_of(d, frame)):
                return False
        else:
            # The legacy classifier has no detector and still needs the tray reference.
            cfg = self.c.cfg
            foreground = vision.find_object(frame, self.c.ref, cfg.get("min_area_frac"),
                                            int(cfg.get("presence_min_diff")), tray_only=True)
            if not matches(foreground):
                return False
        return not auto or self.auto

    async def _peek(self) -> Optional[np.ndarray]:
        """One frame for the auto loop: the live stream frame when fresh, else a capture."""
        hub = self.c.hub
        if self.c.cfg.get("capture_from_stream") and hub.live:
            img = vision.decode_jpeg(hub.latest)
            if img is not None:
                return img
        cap = self.c.cfg.get("capture")
        return vision.decode_jpeg(await self.c.cam.capture(cap["res"], cap["q"]))

    async def _cycle(self, source: str, force: bool, first: Optional[np.ndarray]) -> dict:
        cfg, n = self.c.cfg, int(self.c.cfg.get("vote_frames"))
        if self.c.model_state == "loading":
            return {"ok": False, "error": "model_loading"}
        if self.c.detector.available:
            return await self._cycle_detect(source, first)
        if not self.c.classifier.available:
            return {"ok": False, "error": "model not loaded: " + self.c.classifier.error}
        if not force and not self.c.ref.ready:
            return {"ok": False, "error": "no_reference"}
        blurry, crops, boxes, sharp, frames = False, [], [], [], []
        for attempt in range(3):
            self._set("capture", attempt=attempt)
            frames = await self._grab(n, first if attempt == 0 else None)
            if source == "auto" and self._obstructed(frames):
                return {"ok": True, "has_object": False, "reason": "tray_obstructed"}
            self._set("presence")
            crops, boxes, sharp = [], [], []
            for f in frames:
                box = None if force and not self.c.ref.ready else vision.find_object(
                    f, self.c.ref, cfg.get("min_area_frac"), tray_only=source == "auto")
                if box is None and not force:
                    continue
                crops.append(vision.crop_box(f, box))
                boxes.append(box)
                sharp.append(vision.sharpness(crops[-1]))
            if not crops or (source == "auto" and len(crops) * 2 <= len(frames)):
                return {"ok": True, "has_object": False}
            blurry = max(sharp) < cfg.get("blur_min")
            if not blurry:
                break
        self._set("classify")
        probs = self.c.classifier.frame_probs(crops)
        weights = np.clip(sharp, 1.0, None)
        tau, delta = self.c.classifier.thresholds(cfg.get("tau"), cfg.get("delta"))
        decision = inference.decide(inference.vote(probs, weights), tau, delta)
        if blurry:
            decision.confidence *= 0.85
            if decision.confidence < tau:
                decision.uncertain, decision.label = True, labels.FALLBACK
        best = int(np.argmax(sharp))
        result = self._result(decision, boxes[best], frames[best], source, blurry)
        self._attach_scores(result, [decision.probs.get(k, 0.0) for k in labels.LABEL_IDS])
        return await self._finish(result, crops[best], source, frames[-1])

    # ---- detection mode (YOLO bounding boxes) -----------------------------
    def _det_params(self) -> tuple[float, float, float]:
        cfg, d = self.c.cfg, self.c.detector
        pick = lambda key, default: default if cfg.get(key) is None else float(cfg.get(key))  # noqa: E731
        return pick("det_conf", d.conf), pick("det_conf_low", d.conf_low), pick("det_tau", d.tau)

    SCORE_FLOOR = 0.02

    def _locate(self, frame: np.ndarray, dets: Optional[list[det_mod.Det]] = None,
                *, tray_only: bool = False) -> list[det_mod.Det]:
        """Find items: detector first; if silent, the change cue (works for white paper on a white tray)
        proposes a region and the detector re-runs there with a low threshold. Cue-only hits become 'other'."""
        d, cfg = self.c.detector, self.c.cfg
        conf, low, _ = self._det_params()
        if dets is None:
            dets = d.detect(frame, conf)
        hits = [x for x in dets if x.conf >= conf]
        usable = [x for x in hits if not self._edge_artifact(frame, x)]
        if hits and not usable:
            return []  # don't turn a rejected edge box into a cue-only sort
        candidates = self._plausible(frame, usable, tray_only=tray_only)
        objects = det_mod.distinct_detections(candidates)
        if objects or not self.c.ref.ready:
            return objects
        box = vision.find_object(frame, self.c.ref, cfg.get("min_area_frac"), int(cfg.get("presence_min_diff")),
                                 tray_only=tray_only)
        if box is None:
            return []
        h, w = frame.shape[:2]
        px, py = int(box.w * 0.15), int(box.h * 0.15)
        roi = (max(0, box.x - px), max(0, box.y - py), min(w, box.x + box.w + px), min(h, box.y + box.h + py))
        local = d.detect_in(frame, roi, low)
        usable = [x for x in local if not self._edge_artifact(frame, x)]
        if local and not usable:
            return []
        best = det_mod.best_detection(self._plausible(frame, usable, tray_only=tray_only))
        if best is not None:
            return [best]
        return [det_mod.Det(box.x, box.y, box.x + box.w, box.y + box.h, 0.0, labels.LABEL_IDS.index(labels.FALLBACK))]

    @staticmethod
    def _edge_artifact(frame: np.ndarray, det: det_mod.Det) -> bool:
        # Weak Plastic boxes spanning both vertical limits and a side recur
        # on bare backgrounds. No reference image or brightness test here.
        h, w = frame.shape[:2]
        return (det.raw == "Plastic" and det.conf < 0.25
                and det.y1 <= .01 * h and det.y2 >= .99 * h
                and (det.x1 <= .01 * w or det.x2 >= .99 * w))

    def _plausible(self, frame: np.ndarray, dets: list, *, tray_only: bool = False) -> list:
        """Filter boxes by geometry only, independent of lighting and saved photos."""
        h, w = frame.shape[:2]
        lo = float(self.c.cfg.get("det_min_area_frac"))
        hi = float(self.c.cfg.get("det_max_area_frac"))
        return [d for d in dets if lo <= d.area / (h * w) <= hi
                and (not tray_only or vision.overlaps_tray(h, w, d.x1, d.y1, d.x2, d.y2))]

    def _box_of(self, det: det_mod.Det, frame: np.ndarray, *, trim=True) -> vision.Box:
        h, w = frame.shape[:2]
        box = vision.Box(det.x1, det.y1, det.x2 - det.x1, det.y2 - det.y1, det.area / float(h * w))
        return vision.trim_battery_shadow(frame, box) if trim and det.raw == "Battery" else box

    def _decide_det(self, det: det_mod.Det, probs: Optional[np.ndarray],
                    frames: Optional[list[Optional[det_mod.Det]]] = None) -> inference.Decision:
        _, _, tau = self._det_params()
        thresholds = self.c.cfg.get("det_tau_by_class")
        if frames:
            # Battery and Electronic must each pass their own threshold before
            # pooling votes for bin 2. Their mean has no single threshold.
            votes = sum(d is not None and d.cls == det.cls and d.passes(tau, thresholds) for d in frames)
            uncertain = votes * 2 <= len(frames)
        else:
            uncertain = not det.passes(tau, thresholds)
        label = labels.FALLBACK if uncertain else det.label
        if probs is None:
            probs = np.zeros(len(labels.LABEL_IDS))
            probs[det.cls] = 1.0
        return inference.Decision(label, float(det.conf), uncertain, {k: float(v) for k, v in zip(labels.LABEL_IDS, probs)})

    async def _cycle_detect(self, source: str, first: Optional[np.ndarray]) -> dict:
        cfg, n = self.c.cfg, int(self.c.cfg.get("vote_frames"))
        frames, dets, sharp, alls, blurry = [], [], [], [], False
        t_cycle, det_ms = time.perf_counter(), 0.0
        for attempt in range(3):
            self._set("capture", attempt=attempt)
            frames = await self._grab(n, first if attempt == 0 else None)
            if source == "auto" and self._obstructed(frames):
                return {"ok": True, "has_object": False, "reason": "tray_obstructed"}
            self._set("detect")
            # one low-threshold pass per frame: used both to find the item and to score every bin
            t_det = time.perf_counter()
            alls = [await asyncio.to_thread(self.c.detector.detect, f, self.SCORE_FLOOR) for f in frames]
            det_ms += (time.perf_counter() - t_det) * 1000.0
            objects = [self._locate(f, a, tray_only=source == "auto") for f, a in zip(frames, alls)]
            most = max(range(len(objects)), key=lambda i: len(objects[i]))
            if len(objects[most]) > 1:
                result = self._multiple_items(objects[most], frames[most], source)
                self.last = result
                self.c.bus.publish("result", result)
                return result
            dets = [group[0] if group else None for group in objects]
            # Presence and classification are separate: a fleeting cue must not
            # dispatch bin 3, but a persistent unknown object still belongs there.
            if not any(dets) or (source == "auto" and sum(d is not None for d in dets) * 2 <= len(frames)):
                return {"ok": True, "has_object": False}
            sharp = [vision.sharpness(vision.crop_box(f, self._box_of(d, f, trim=False) if d else None))
                     for f, d in zip(frames, dets)]
            blurry = max(sharp) < cfg.get("blur_min")
            if not blurry:
                break
        weights = np.clip(sharp, 1.0, None)
        if blurry:
            dets = [replace(d, conf=d.conf * 0.85) if d else None for d in dets]
        probs, best = det_mod.vote_detections(dets, weights, self._det_params()[2], cfg.get("det_tau_by_class"))
        if best is None:  # only cue hits: something is on the tray but the model cannot name it
            best = next(d for d in dets if d is not None)
        decision = self._decide_det(best, probs, dets)
        idx = max((i for i, d in enumerate(dets) if d is not None), key=lambda i: sharp[i])
        box = self._box_of(best, frames[idx])
        result = self._result(decision, box, frames[idx], source, blurry)
        result["mode"] = "detect"
        sc, wsum = np.zeros(len(labels.LABEL_IDS)), 0.0
        for a, d, w in zip(alls, dets, weights):
            if d is not None:
                sc += det_mod.class_scores(a, d) * w
                wsum += w
        self._attach_scores(result, sc / wsum if wsum else sc)
        raw: dict[str, float] = {}
        for a, d, w in zip(alls, dets, weights):
            if d is not None:
                for k, v in det_mod.raw_scores(a, d).items():
                    raw[k] = raw.get(k, 0.0) + v * w
        self._attach_item(result, {k: v / wsum for k, v in raw.items()} if wsum else {}, best.raw)
        result["timing"] = {"detect_ms": round(det_ms / max(1, len(frames) * (attempt + 1)), 1), "frames": len(frames),
                            "total_ms": round((time.perf_counter() - t_cycle) * 1000.0)}
        return await self._finish(result, vision.crop_box(frames[idx], box), source, frames[-1], frames[idx], best)

    def _multiple_items(self, detections: list[det_mod.Det], frame: np.ndarray, source: str) -> dict:
        return {
            "ok": True, "has_object": True, "mode": "detect", "source": source,
            "frame": [frame.shape[1], frame.shape[0]], "ts": time.time(),
            "dispatched": False,
            "detections": [
                {"box": self._box_of(d, frame).as_list(), "item": d.raw or d.label,
                 "label": d.label, "confidence": round(d.conf, 4)}
                for d in detections
            ],
        }

    def _attach_scores(self, result: dict, scores) -> None:
        """Per-bin scores (0..1) and the gap between the two best, for the result card."""
        sc = {k: round(float(v), 4) for k, v in zip(labels.LABEL_IDS, scores)}
        top = sorted(sc.values(), reverse=True) + [0.0, 0.0]
        result["scores"] = sc
        result["margin"] = round(top[0] - top[1], 4)

    def _pool_uncertain(self, frame: np.ndarray, result: dict, best: det_mod.Det, source: str) -> None:
        """Save the frame for the next training round when the model was unsure: below the threshold, or two raw
        classes nearly tied. Cue-only hits (the model saw nothing at all) are the most useful ones."""
        if not self.c.cfg.get("al_pool"):
            return
        sc = sorted(result.get("raw_scores", {}).values(), reverse=True) + [0.0, 0.0]
        close = sc[0] > 0 and sc[0] - sc[1] < float(self.c.cfg.get("al_pool_margin"))
        why = "uncertain" if result["uncertain"] else "no_detection" if best.conf == 0.0 else "close_call" if close else ""
        if not why:
            return
        raw_idx = self.c.detector.raw_index(result.get("item") or "")
        try:
            self.c.pool.save_uncertain(frame, result["box"], raw_idx if best.conf > 0 else None, {
                "why": why, "item": result.get("item"), "item_conf": result.get("item_conf"), "label": result["label"],
                "confidence": result["confidence"], "raw_scores": result.get("raw_scores", {}), "source": source})
            result["pooled"] = why
        except OSError as exc:
            log.warning("al_pool: %s", exc)

    async def capture_empty(self, *, confirmed_empty: bool = False) -> dict:
        """Photo of the empty tray: becomes the change reference AND a negative training sample (the dataset has none)."""
        cap = self.c.cfg.get("capture")
        frame = vision.decode_jpeg(await self.c.cam.capture(cap["res"], cap["q"]))
        if frame is None:
            raise DeviceError("bad frame")
        found = []
        if self.c.detector.available and not confirmed_empty:
            found = [{"item": d.raw or d.label, "conf": round(d.conf, 3)}
                     for d in self.c.detector.detect(frame, self._det_params()[0]) if not self._edge_artifact(frame, d)]
        if found:   # ask the operator to verify the tray before saving a background sample
            return {"ok": False, "error": "tray_not_empty", "detections": found}
        self.c.ref.set(frame)
        self.c.save_reference(frame)
        name = self.c.pool.save_empty(frame)
        return {"ok": True, "saved": name, "pool": self.c.pool.counts()}

    def _attach_item(self, result: dict, raw: dict, voted: str = "") -> None:
        """The model's own class for the item (English names) and the score of every raw class.
        item = what the model saw; label/bin = what the system decided. They differ when the decision was uncertain."""
        scores = {k: round(float(v), 4) for k, v in sorted(raw.items(), key=lambda kv: -kv[1])}
        item = voted if voted in scores else next(iter(scores), "")
        result["item"] = item or None
        result["item_conf"] = scores.get(item) if item else None
        result["raw_scores"] = scores

    async def _finish(self, result: dict, crop, source: str, last, frame=None, best=None) -> dict:
        await self._dispatch(result, last)
        if result["dispatch"]["state"] == "cancelled":
            if result.get("error"):
                raise DeviceError(result["error"])
            return {"ok": True, "has_object": False, "reason": "tray_obstructed", "dispatched": False}
        if best is not None:
            self._pool_uncertain(frame, result, best, source)
        if result.get("job_done"):
            rec = self.c.history.add(result["label"], result["confidence"], result["uncertain"], source, crop,
                                     weight_g=result.get("weight_g"), price_vnd=result.get("price_vnd"),
                                     item=result.get("item"), item_conf=result.get("item_conf"),
                                     raw_scores=result.get("raw_scores"))
            result["id"] = rec["id"]
        else:
            log.warning("sort not confirmed: source=%s bin=%s dispatch=%s error=%s",
                        source, result["bin"], result["dispatch"], result.get("error"))
        self.last = result
        self.c.bus.publish("result", result)
        return result

    def _result(self, d: inference.Decision, box, frame, source: str, blurry: bool) -> dict:
        meta = labels.get(d.label)
        return {
            "ok": True, "has_object": True, "label": d.label, "bin": meta["bin"],
            "name_vi": meta["name_vi"], "confidence": round(d.confidence, 4),
            "uncertain": d.uncertain, "blurry": blurry, "probs": d.probs,
            "box": box.as_list() if box else None,
            "frame": [frame.shape[1], frame.shape[0]], "source": source,
            "dispatched": False, "job_id": "", "job_done": False, "ts": time.time(),
            "weighed": False, "weight_g": None, "price_vnd": None,   # filled when the bin has the load cell
            "item": None, "item_conf": None, "raw_scores": {},       # the detector's own classes (filled in detect mode)
        }

    @staticmethod
    def _bin_full(st: dict, bin_no: int) -> bool:
        """True when the actuator reports the target bin as full (per-bin flags, or bin1_full on old firmware)."""
        flags = st.get("full")
        if isinstance(flags, list) and 1 <= bin_no <= len(flags):
            return bool(flags[bin_no - 1])
        return bin_no == 1 and bool(st.get("bin1_full"))

    async def _dispatch(self, result: dict, last: np.ndarray) -> None:
        """Send the bin to the actuator and wait for the job; result['dispatch'] says what happened."""
        self._set("verify")
        t0 = time.monotonic()
        info = {"state": "sent", "job_id": "", "ms": 0}
        result["dispatch"] = info
        unresolved = False
        try:
            deadline = time.monotonic() + float(self.c.cfg.get("job_timeout_sec"))
            while True:  # 409 busy (e.g. lid auto-open): retry until the deadline
                st = await self._status(max_age=0)
                if not st.get("online"):
                    raise DeviceError("actuator status unavailable")
                if st.get("tray_lost"):
                    result["error"], info["state"] = "needs_home", "error"
                    if self.auto:
                        self.set_auto(False)
                    return
                if self._bin_full(st, result["bin"]):
                    code, data = 409, {"error": "bin_full"}
                    break
                if st.get("lid_open") and st.get("state") == "idle":
                    result["error"], info["state"] = "lid_open", "busy"
                    return
                try:
                    confirmed = await self._clear_before_sort(last, result)
                except DeviceError as exc:
                    log.warning("sort cancelled: final frame unavailable: %s", exc)
                    info["state"] = "cancelled"
                    result["error"] = str(exc)
                    return
                if not confirmed:
                    info["state"] = "cancelled"
                    log.info("sort cancelled: tray not confirmed")
                    return
                self._set("dispatch", label=result["label"])
                unresolved = True
                code, data = await self.c.act.action(result["bin"], result["label"], result["name_vi"])
                if code in (400, 401, 403, 409, 422):
                    unresolved = False  # explicit rejection, no motion accepted
                # Auto must observe the tray again after a busy response.
                if result.get("source") == "auto" or code != 409 or data.get("error") != "busy" or time.monotonic() > deadline:
                    break
                await asyncio.sleep(1.0)
            if data.get("error") == "bin_full":
                result["error"], info["state"] = "bin_full", "bin_full"
                self._full_bin = result["bin"]
                self.c.bus.publish("alert", {"kind": "bin_full", "bin": result["bin"]})
                return
            if code not in (200, 202):
                err = data.get("error", f"actuator {code}")
                result["error"], info["state"] = err, ("busy" if err == "busy" else "error")
                return
            result["dispatched"], result["job_id"] = True, data.get("job_id", "")
            info["job_id"] = result["job_id"]
            self.pending = {**result, "dispatch": {**info, "state": "pending"}}
            self.c.bus.publish("result", self.pending)
            self._set("wait", job_id=result["job_id"])
            # The board can restart between the preflight check and acceptance.
            baseline = {"boot_id": data["boot_id"]} if data.get("boot_id") else st
            result["job_done"] = await self._wait_job(result["job_id"], baseline, result)
            if result.get("error") == "actuator_restarted":
                info["state"] = "error"
                return
            info["state"] = "done" if result["job_done"] else "timeout"
            if result["job_done"]:
                unresolved = False
                self._apply_weight(result)
            if not result["job_done"]:
                result["error"] = "job timeout"
        except DeviceError as exc:
            result["error"], info["state"] = str(exc), "error"
        finally:
            info["ms"] = int((time.monotonic() - t0) * 1000)
            if unresolved:
                result["unconfirmed"] = True
                if self.auto:
                    self.set_auto(False)  # persist pause across restarts, never replay an ambiguous POST

    def _apply_weight(self, result: dict) -> None:
        """If the bin has the load cell, the actuator reports the item's weight with the id of the job that weighed it.
        weighed: this bin has a scale; weight_g: grams, None when it could not be weighed (never a guess)."""
        st = self._done_status
        if not st or not result.get("job_id") or st.get("last_item_job") != result["job_id"]:
            return
        g = st.get("last_item_g")
        g = round(float(g), 1) if isinstance(g, (int, float)) else None
        per_kg = (self.c.cfg.get("price_per_kg") or {}).get(result["label"], 0) or 0
        result["weighed"] = True
        result["weight_g"] = g
        result["price_vnd"] = int(round(g / 1000.0 * per_kg)) if g is not None else None

    def _bin_value(self, st: dict) -> Optional[int]:
        """Current contents at today's rate, independent of recorded item deltas."""
        grams = st.get("weight_g")
        if not st.get("scale_ok") or not isinstance(grams, (int, float)) or not math.isfinite(grams):
            return None
        label = next((b["id"] for b in labels.BINS if b["bin"] == st.get("scale_bin")), None)
        rate = (self.c.cfg.get("price_per_kg") or {}).get(label)
        if not isinstance(rate, (int, float)) or not math.isfinite(rate):
            return None
        return round(max(0, grams) / 1000 * max(0, rate))

    async def _status(self, max_age: float = 1.5) -> dict:
        """Latest actuator status from the monitor; polls directly only when the monitor is stale."""
        requested = time.monotonic()
        async with self._status_lock:
            url = self.c.registry.url("actuator")
            if url == self._act_url and self.act_ts >= requested - max_age:
                return self.act_status
            self._act_url = url
            start = time.monotonic()
            try:
                st = {"online": True, **await self.c.act.status()}
            except DeviceError as exc:
                prev = self.act_status
                log.warning("actuator status failed after %.2fs: %s (job=%s step=%s rssi=%s uptime=%s)",
                            time.monotonic() - start, exc, prev.get("job_id"), prev.get("step"),
                            prev.get("rssi"), prev.get("uptime"))
                self.act_status, self.act_ts = {}, time.monotonic()
                return {}
            if st.get("scale_bin"):
                st["bin_value_vnd"] = self._bin_value(st)
            previous = getattr(self, "_last_boot", {})
            if self._restarted(previous, st):
                log.warning("actuator restarted: uptime %s -> %s boot=%s reason=%s",
                            previous.get("uptime"), st.get("uptime"), st.get("boot_id"), st.get("reset_reason"))
            self._last_boot = st
            if time.monotonic() - start > 0.8:
                log.warning("slow actuator status %.2fs step=%s rssi=%s", time.monotonic() - start,
                            st.get("step"), st.get("rssi"))
            self._store_status(st)
            return st

    def _track_full(self, st: dict) -> None:
        """Publish a `bin_full` event whenever a bin turns full or stops being full (only bins with a sensor can)."""
        flags = st.get("full")
        if not isinstance(flags, list):
            return
        now, prev = [bool(f) for f in flags], self._full_flags
        self._full_flags = now
        fill = st.get("fill_cm") if isinstance(st.get("fill_cm"), list) else []
        for i, f in enumerate(now, 1):
            if (prev is not None and i <= len(prev) and prev[i - 1] == f) or (prev is None and not f):
                continue
            by_scale = i == st.get("scale_bin")
            info = {"bin": i, "full": f, "dist_cm": fill[i - 1] if i <= len(fill) else None,
                    "weight_g": st.get("weight_g") if by_scale else None}
            log.warning("bin %d %s", i, "FULL" if f else "no longer full")
            self.c.bus.publish("bin_full", info)

    async def _full_blocks(self) -> bool:
        """True while the bin that refused the last item is still full. Re-reads the status itself: the monitor only polls
        while a browser is connected."""
        b = self._full_bin
        if not b:
            return False
        st = await self._status(max_age=0)
        flags = st.get("full") if st else None
        if isinstance(flags, list) and 1 <= b <= len(flags) and flags[b - 1]:
            return True
        self._full_bin = 0
        return False

    def _store_status(self, st: dict) -> None:
        self.act_status, self.act_ts = st, time.monotonic()
        self._track_full(st)
        self._act_evt.set()
        self._act_evt = asyncio.Event()

    @staticmethod
    def _restarted(before: dict, after: dict) -> bool:
        if before.get("boot_id") and after.get("boot_id"):
            return before["boot_id"] != after["boot_id"]
        old, new = before.get("uptime"), after.get("uptime")
        return isinstance(old, (int, float)) and isinstance(new, (int, float)) and new < old

    async def _wait_job(self, job_id: str, baseline: dict, result: dict) -> bool:
        timeout = float(self.c.cfg.get("job_timeout_sec"))
        deadline = time.monotonic() + timeout
        self._fast_until = deadline           # monitor polls every 250 ms while the job runs
        step = ""
        try:
            while time.monotonic() < deadline:
                evt = self._act_evt
                try:
                    await asyncio.wait_for(evt.wait(), 1.0)
                    st = self.act_status
                except asyncio.TimeoutError:     # monitor not running (tests, no SSE): poll ourselves
                    st = await self._status(max_age=0)
                    await asyncio.sleep(0.25)
                if self._restarted(baseline, st):
                    result.update(error="actuator_restarted", reset_reason=st.get("reset_reason") or "unknown")
                    log.warning("job %s interrupted by actuator restart: %s", job_id, result["reset_reason"])
                    return False
                if st.get("job_id") != job_id:
                    continue
                if st.get("job_done") is True:
                    self._done_status = st   # carries last_item_g / last_item_job of this very job
                    return True
                if st.get("step") and st["step"] != step:
                    step = st["step"]
                    self._set("wait", job_id=job_id, step=step)   # live "what the servo is doing now"
            return False
        finally:
            self._fast_until = 0.0

    # ---- background loops ----------------------------------------------
    async def auto_loop(self) -> None:
        """Poll the tray; start a cycle when an object stays for two polls."""
        streak, empty = 0, 0
        while True:
            await asyncio.sleep(float(self.c.cfg.get("auto_interval_sec")))
            detect_mode = self.c.detector.available
            if (not self.auto or self.c.model_state != "ready" or self._lock.locked()
                    or (not detect_mode and not self.c.ref.ready)):
                streak = 0
                continue
            st = await self._status(max_age=0.35)
            if not st or st.get("lid_open") or st.get("state", "idle") != "idle" or await self._full_blocks():
                streak = 0
                continue
            try:
                frame = await self._peek()
                if not self.auto or self._lock.locked() or frame is None or vision.hand_in_frame(frame):
                    streak, empty = 0, 0
                    continue
                if self.c.ref.misaligned(frame):
                    streak = empty = 0
                    # Require a fresh independent frame, even if the stream stalled.
                    check = (await self._grab(1, None))[0]
                    if (self.auto and not self._lock.locked() and not vision.hand_in_frame(check)
                            and self.c.ref.misaligned(check)):
                        self._pause_for_alignment()
                    continue
                if detect_mode:
                    present = bool(await asyncio.to_thread(self._locate, frame, tray_only=True))
                else:
                    present = vision.find_object(frame, self.c.ref, self.c.cfg.get("min_area_frac"),
                                                 tray_only=True) is not None
                if not present:
                    streak, empty = 0, empty + 1
                    if empty % 5 == 0 and self.c.ref.ready:
                        self.c.ref.update(frame)  # keep the empty-tray reference fresh
                    continue
                streak, empty = streak + 1, 0
                if streak >= 2:
                    streak = 0
                    await self.run_once("auto", first_frame=frame)
            except DeviceError:
                streak = 0
            except Exception:  # noqa: BLE001
                streak = 0
                log.exception("auto loop")

    @staticmethod
    def _signature(st: dict) -> str:
        """Status without the jitter of the ultrasonic readings, to publish only real changes."""
        q = dict(st)
        for k in ("dist_full_cm", "dist_lid_cm"):
            if isinstance(q.get(k), (int, float)):
                q[k] = round(q[k] * 2) / 2
        q.pop("uptime", None)
        q.pop("uptime_s", None)
        return json.dumps(q, sort_keys=True, default=str)

    async def _sync_config(self, st: dict) -> None:
        """Keep server/var/device_config.json in step with the board's saved calibration and scale data.
        - board has data saved (calib_saved / scale_saved) and its revision changed -> copy it to the file;
        - board has nothing saved (fresh or erased flash) and the file has data -> push the file to the board.
        The file is only ever written from a board that really has saved data, never from factory defaults."""
        if "calib_saved" not in st:       # older firmware: no backup support
            return
        now = time.monotonic()
        try:
            await self._sync_one(st, "calib", st["calib_saved"], st.get("calib_ver"), now,
                                 self.c.act.calib_get, self.c.act.calib_set)
            await self._sync_one(st, "scale", st.get("scale_saved", False), st.get("scale_rev"), now,
                                 self.c.act.scale_get, self._push_scale)
        except DeviceError:
            pass

    async def _push_scale(self, values: dict) -> dict:
        code, data = await self.c.act.scale_set({k: values[k] for k in ("offset", "factor", "cal") if k in values})
        if code >= 400:
            raise DeviceError(f"scale restore refused: {data}")
        return data

    async def _sync_one(self, st, key, saved, rev, now, fetch, push) -> None:
        seen, tried = self._cfg_seen, self._cfg_tried
        if saved:
            if seen.get(key) == rev:
                return
            data = await fetch()
            for volatile in ("version", "rev", "saved"):   # change on every save: would rewrite the file for nothing
                data.pop(volatile, None)
            seen[key] = rev
            if self.c.backup.put("actuator", key, data):
                log.info("backup: actuator %s saved to %s", key, self.c.backup.path.name)
            return
        stored = self.c.backup.get("actuator").get(key)
        if stored and now - tried.get(key, -1e9) > 30.0:       # retry at most every 30 s
            tried[key] = now
            await push(stored)
            log.info("restore: actuator %s pushed from %s", key, self.c.backup.path.name)
            self.c.bus.publish("restore", {"role": "actuator", "what": key})
            seen.pop(key, None)

    async def restore_now(self) -> dict:
        """Manual: push everything in the file to the board (also when the board has saved data)."""
        stored, done = self.c.backup.get("actuator"), []
        if "calib" in stored:
            await self.c.act.calib_set(stored["calib"])
            done.append("calib")
        if "scale" in stored:
            await self._push_scale(stored["scale"])
            done.append("scale")
        self._cfg_seen.clear()
        return {"ok": True, "restored": done}

    async def status_loop(self) -> None:
        """Actuator monitor: poll every 350 ms with a viewer, 250 ms during a job.
        SSE gets a message only when something changed (plus a 5 s heartbeat)."""
        last_sig, last_pub = "", 0.0
        while True:
            fast = time.monotonic() < self._fast_until
            await asyncio.sleep(0.25 if fast else 0.35 if self.c.bus.count else 1.0)
            if not self.c.registry.url("actuator") or (self.c.bus.count == 0 and not fast):
                continue
            st = await self._status(max_age=0.1) or {"online": False}
            if st["online"] and not fast:
                await self._sync_config(st)
            sig, now = self._signature(st), time.monotonic()
            if sig != last_sig or now - last_pub > 5.0:
                self.c.bus.publish("actuator", st)
                last_sig, last_pub = sig, now
            self.c.registry.sweep()
