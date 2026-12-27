"""Alignment uses only the two lower rim segments, never foreground pixels."""
import json
import time
import asyncio
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest

from config import DEFAULTS
from services.detector import Detector
from services.vision import TrayReference


def tray(angle=0, dx=0, dy=0):
    frame = np.full((600, 800, 3), 165, np.uint8)
    for triangle in [[(0, 458), (106, 599), (0, 599)], [(799, 458), (693, 599), (799, 599)]]:
        cv2.fillConvexPoly(frame, np.array(triangle), (60, 60, 60))
    transform = cv2.getRotationMatrix2D((400, 300), angle, 1)
    transform[:, 2] += (dx, dy)
    return cv2.warpAffine(frame, transform, (800, 600), borderMode=cv2.BORDER_REPLICATE)


@pytest.mark.parametrize("angle", [-12, -9, 9, 12])
def test_rim_rotation(angle):
    ref = TrayReference()
    ref.set(tray())
    moved = tray(angle)
    for _ in range(30):
        ref.update(moved)
    assert ref.misaligned(moved)


@pytest.mark.parametrize("angle,dx,dy", [(0, 0, 0), (3, 0, 0), (-3, 0, 0), (0, 6, 0), (0, 0, -6)])
def test_small_changes_and_lighting(angle, dx, dy):
    ref = TrayReference()
    ref.set(tray())
    frame = tray(angle, dx, dy)
    for offset in [-60, 0, 60]:
        assert not ref.misaligned(cv2.add(frame, (offset,) * 3 + (0,)))
    frame[:, :400] //= 2
    frame[70:550, 160:630] = 20
    assert not ref.misaligned(frame)


def test_missing_or_obscured_rim_is_not_drift():
    ref = TrayReference()
    assert not ref.misaligned(tray(12))
    ref.set(tray())
    partial = tray(12)
    partial[:, :400] = 0
    assert not ref.misaligned(partial)
    assert not ref.misaligned(np.zeros_like(partial))
    ref.set(tray(12))
    assert not ref.misaligned(tray(12))


def test_auto_pauses_before_action_and_reports_on_reconnect(env):
    c = env.container
    c.ref.set(tray())
    c.cfg.update({"auto_interval_sec": .1})
    c.detector = Detector(predict_fn=lambda *_: [(250, 150, 550, 450, .98, 0, "Paper")])
    env.devices.state.frame = lambda: tray(10)
    env.client.post("/sort/auto", json={"enabled": True})
    end = time.monotonic() + 6
    while c.orch.auto and time.monotonic() < end:
        time.sleep(.05)
    assert not c.orch.auto and not c.cfg.get("auto_enabled")
    assert not env.devices.state.actions
    snapshot = json.loads(env.client.get("/events?once=1").text.split("data: ", 1)[1])
    assert snapshot["tray_misaligned"]
    assert env.client.get("/sort/state").json()["tray_misaligned"]
    assert not env.client.get("/history/stats").json()["total"]


def test_default_area_limit():
    assert DEFAULTS["det_max_area_frac"] == .90


@pytest.mark.parametrize("dx,dy", [(45, 0), (-45, 0), (0, 50), (0, -50)])
def test_both_edges_translate(dx, dy):
    ref = TrayReference()
    ref.set(tray())
    assert ref.misaligned(tray(dx=dx, dy=dy))


@pytest.mark.parametrize("source,angle,allowed", [("auto", 10, False), ("manual", 10, True), ("auto", 0, True)])
def test_last_check_keeps_manual_and_aligned_yolo(env, source, angle, allowed):
    c = env.container
    c.ref.set(tray())
    c.orch.set_auto(True)
    frame = tray(angle)
    box = [250, 150, 550, 450]
    c.detector = Detector(predict_fn=lambda *_: [(*box, .98, 0, "Paper")])
    c.orch._stream_frames = AsyncMock(return_value=[frame])
    result = {"source": source, "confidence": .98, "box": box}
    assert asyncio.run(c.orch._clear_before_sort(frame, result)) == allowed
    assert c.orch.auto == allowed


def test_one_bad_frame_recovers_without_stopping_auto(env):
    c = env.container
    c.ref.set(tray())
    c.cfg.update({"auto_interval_sec": .1})
    tilted, home = tray(10), tray()
    c.orch._peek = AsyncMock(return_value=tilted)
    c.orch._grab = AsyncMock(return_value=[home])
    c.detector = Detector(predict_fn=lambda *_: [(250, 150, 550, 450, .98, 0, "Paper")])
    env.client.post("/sort/auto", json={"enabled": True})
    end = time.monotonic() + 6
    while c.orch._grab.await_count < 2 and time.monotonic() < end:
        time.sleep(.05)
    assert c.orch._grab.await_count >= 2 and c.orch.auto
    assert not env.devices.state.actions
