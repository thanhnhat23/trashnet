"""Regression tests for the boundary between a prediction and a motor command."""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import numpy as np
import pytest

from services.detector import Detector
from services.device_clients import ActuatorClient, DeviceError
from services.orchestrator import Orchestrator
from services.vision import TrayReference


def test_yolo_receives_opencv_bgr_and_custom_predictor_receives_rgb():
    pixels = np.array([[[7, 29, 193], [0, 0, 0]]], dtype=np.uint8)[:, :1]
    hook = Mock(return_value=[])
    det = Detector(predict_fn=hook)
    det.detect(pixels)
    assert hook.call_args.args[0].tolist() == [[[193, 29, 7]]]
    empty = Mock()
    empty.cpu.return_value.numpy.return_value = []
    boxes = SimpleNamespace(xyxy=empty, conf=empty, cls=empty)
    det._model = Mock()
    det._model.predict.return_value = [SimpleNamespace(boxes=boxes)]
    det._fn = det._yolo_detect
    det.detect(pixels)
    assert det._model.predict.call_args.kwargs["source"].tolist() == pixels.tolist()


@pytest.mark.parametrize("case", ["missing", "resized", "moved", "multiple", "disabled", "valid"])
def test_final_camera_check(case):
    frame = np.full((240, 320, 3), 150, dtype=np.uint8)
    rows = [(100, 80, 150, 130, .89, 0, "Paper")]
    if case == "missing":
        rows.clear()
    if case == "moved":
        rows[0] = (180, 80, 230, 130, .89, 0, "Paper")
    if case == "multiple":
        rows.append((180, 80, 230, 130, .89, 0, "Paper"))
    from config import DEFAULTS
    c = SimpleNamespace(ref=TrayReference(), cfg=DEFAULTS, detector=Detector(predict_fn=lambda *_: rows))
    orch = Orchestrator(c)
    orch.auto = case != "disabled"
    orch._stream_frames = AsyncMock(return_value=[frame[:150] if case == "resized" else frame])
    result = {"source": "auto", "confidence": .89, "box": [100, 80, 150, 130]}
    assert asyncio.run(orch._clear_before_sort(frame, result)) == (case == "valid")


@pytest.mark.parametrize("inside, expected", [(0, False), (2, False), (3, True), (4, True), (9, True)])
def test_auto_accepts_at_least_one_third_of_box_on_tray(monkeypatch, inside, expected):
    from services import vision

    mask = np.zeros((5, 5), dtype=np.uint8)
    mask[1:4, 1:4] = (np.arange(9) < inside).reshape(3, 3)
    monkeypatch.setattr(vision, "_tray_interior", lambda h, w: mask)
    assert vision.overlaps_tray(5, 5, 1, 1, 4, 4) is expected


@pytest.mark.parametrize("brightness", [60, 150, 230])
@pytest.mark.parametrize("position", ["center", "rim"])
def test_auto_box_geometry_is_independent_of_lighting(brightness, position):
    from config import DEFAULTS

    frame = np.full((240, 320, 3), brightness, np.uint8)
    ref = TrayReference()
    ref.set(np.full_like(frame, 150))
    box = (40, 10, 280, 220) if position == "center" else (0, 100, 76, 240)
    detector = Detector(predict_fn=lambda *_: [(*box, .79, 2, "Metal")])
    orch = Orchestrator(SimpleNamespace(ref=ref, cfg=DEFAULTS, detector=detector))
    orch.auto = True
    orch._stream_frames = AsyncMock(return_value=[frame])
    result = {"source": "auto", "confidence": .79, "box": box}
    assert asyncio.run(orch._clear_before_sort(frame, result)) == (position == "center")


@pytest.mark.parametrize("reply", [b"not json", b"{}", b"[]", b'{"job_id":true}', b'{"job_id":" "}'])
def test_invalid_action_acknowledgement_is_not_retried(reply):
    act = ActuatorClient(None, None, None)
    act.request = AsyncMock(return_value=httpx.Response(202, content=reply))
    with pytest.raises(DeviceError):
        asyncio.run(act.action(2, "ewaste"))
    act.request.assert_awaited_once()


@pytest.mark.parametrize("failure", ["offline", "bad_status", "camera_error", "busy_then_removed"])
def test_no_command_without_fresh_checks(env, monkeypatch, failure):
    c = env.container
    env.devices.state.object = True
    c.detector = Detector(predict_fn=lambda *_: [(100, 75, 215, 165, .98, 0, "Paper")])
    if failure == "offline":
        monkeypatch.setattr(c.act, "status", AsyncMock(side_effect=DeviceError("offline")))
    elif failure == "bad_status":
        monkeypatch.setattr(c.act, "request", AsyncMock(return_value=httpx.Response(200, json={"role": "cam"})))
    elif failure == "camera_error":
        monkeypatch.setattr(c.orch, "_clear_before_sort", AsyncMock(side_effect=DeviceError("camera offline")))
    else:
        monkeypatch.setattr(c.orch, "_clear_before_sort", AsyncMock(side_effect=[True, False]))
    action = AsyncMock(return_value=(409, {"error": "busy"}))
    monkeypatch.setattr(c.act, "action", action)
    result = env.client.post("/sort/capture", json={}).json()
    assert not result.get("dispatched") and not env.devices.state.actions
    assert action.await_count == int(failure == "busy_then_removed")
    if failure in ("camera_error", "busy_then_removed"):
        assert not env.client.get("/history").json()["items"]


@pytest.mark.parametrize("before,after", [
    ({"uptime": 300}, {"uptime": 4}),
    ({"boot_id": "A", "uptime": 1}, {"boot_id": "B", "uptime": 5}),
])
def test_restart_during_sort(env, monkeypatch, before, after):
    c = env.container
    env.devices.state.object = True
    c.detector = Detector(predict_fn=lambda *_: [(100, 75, 215, 165, .98, 0, "Paper")])
    c.cfg.update({"auto_interval_sec": 30})
    c.orch.set_auto(True)
    action = AsyncMock(return_value=(202, {"job_id": "accepted"}))
    monkeypatch.setattr(c.act, "action", action)

    async def status():
        if not action.await_count:
            return before
        return dict(after, job_id="", job_done=True, step="home", reset_reason="brownout")

    monkeypatch.setattr(c.act, "status", status)
    r = env.client.post("/sort/capture", json={}).json()
    assert r["error"] == "actuator_restarted" and r["reset_reason"] == "brownout"
    assert r["unconfirmed"] and not r["job_done"] and action.await_count == 1
    assert not c.orch.auto and not c.cfg.get("auto_enabled") and not c.orch.pending
    assert env.client.get("/history/stats").json()["total"] == 0


def test_lost_tray_blocks_dispatch(env, monkeypatch):
    c = env.container
    c.orch.set_auto(True)
    monkeypatch.setattr(c.act, "status", AsyncMock(return_value={"tray_lost": True, "position": 3}))
    action = AsyncMock()
    monkeypatch.setattr(c.act, "action", action)
    result = {"bin": 3}
    asyncio.run(c.orch._dispatch(result, None))
    assert result["error"] == "needs_home" and not c.orch.auto
    action.assert_not_awaited()


def test_unrelated_step_is_ignored(monkeypatch):
    orch = Orchestrator(SimpleNamespace(cfg={"job_timeout_sec": 5}, bus=Mock()))
    statuses = [{"job_id": "", "job_done": True, "step": "home"},
                {"job_id": "wanted", "job_done": True}]
    monkeypatch.setattr(orch, "_status", AsyncMock(side_effect=statuses))
    assert asyncio.run(orch._wait_job("wanted", {}, {}))
    orch.c.bus.publish.assert_not_called()


def test_transient_status_loss_during_motion_does_not_resend(env, monkeypatch):
    c = env.container
    st = env.devices.state
    st.object = True
    st.job_seconds = 1.2
    c.detector = Detector(predict_fn=lambda *_: [(100, 75, 215, 165, .98, 0, "Paper")])
    read = c.act.status
    failures = []

    async def interrupted():
        if st.actions and not failures:
            failures.append(True)
            raise DeviceError("timeout")
        return await read()

    monkeypatch.setattr(c.act, "status", interrupted)
    result = env.client.post("/sort/capture", json={}).json()
    assert failures and result["job_done"] and len(st.actions) == 1


@pytest.mark.parametrize("box,score,raw,expected", [
    ((0, 1, 280, 599), .202, "Plastic", False),
    ((0, 1, 798, 600), .201, "Plastic", False),
    ((0, 1, 280, 599), .25, "Plastic", True),
    ((120, 1, 580, 599), .202, "Plastic", True),
    ((0, 1, 280, 599), .202, "Paper", True),
    ((40, 24, 760, 576), .787, "Metal", True),
])
def test_detection_edges(box, score, raw, expected):
    from config import DEFAULTS
    frame = np.full((600, 800, 3), 150, np.uint8)
    detector = Detector(predict_fn=lambda *_: [(*box, score, 3, raw)])
    ref = TrayReference()
    ref.set(frame)
    orch = Orchestrator(SimpleNamespace(ref=ref, cfg=DEFAULTS, detector=detector))
    assert bool(orch._locate(frame)) == expected


@pytest.mark.parametrize("failure", ["lost", "timeout", "server_error", "full", "offline"])
def test_only_confirmed_jobs_count(env, monkeypatch, failure):
    c = env.container
    env.devices.state.object = True
    c.detector = Detector(predict_fn=lambda *_: [(100, 75, 215, 165, .98, 0, "Paper")])
    c.cfg.update({"auto_interval_sec": 30})
    c.orch.set_auto(True)
    action = AsyncMock(return_value=(202, {"job_id": "accepted"}))
    monkeypatch.setattr(c.act, "action", action)
    if failure == "lost":
        action.side_effect = DeviceError("lost acknowledgement")
    elif failure == "timeout":
        monkeypatch.setattr(c.orch, "_wait_job", AsyncMock(return_value=False))
    elif failure == "server_error":
        action.return_value = (502, {})
    elif failure == "full":
        action.return_value = (409, {"error": "bin_full"})
    else:
        monkeypatch.setattr(c.act, "status", AsyncMock(side_effect=DeviceError("offline")))
    r = env.client.post("/sort/capture", json={}).json()
    assert r.get("error") and not r.get("job_done")
    assert env.client.get("/history/stats").json()["total"] == 0
    assert action.await_count == int(failure != "offline")
    uncertain = failure in ("lost", "timeout", "server_error")
    assert bool(r.get("unconfirmed")) == uncertain
    assert c.orch.auto == c.cfg.get("auto_enabled") == (not uncertain)


@pytest.mark.parametrize("status,body", [(502, b'{"flash":true}'), (200, b'{}'), (200, b'bad'), (200, b'{"flash":false}')])
def test_flash_needs_matching_acknowledgement(status, body):
    from services.device_clients import CameraClient
    cam = CameraClient(None, None, None)
    cam.request = AsyncMock(return_value=httpx.Response(status, content=body))
    with pytest.raises(DeviceError):
        asyncio.run(cam.flash(True))


def test_auto_loses_reply_after_device_accepts(env, monkeypatch):
    c, st = env.container, env.devices.state
    st.object = True
    c.cfg.update({"auto_interval_sec": .1})
    c.detector = Detector(predict_fn=lambda *_: [(100, 75, 215, 165, .98, 0, "Paper")])
    send = c.act.action

    async def lose_reply(*args):
        code, _ = await send(*args)
        assert code == 202
        raise DeviceError("reply dropped after acceptance")

    monkeypatch.setattr(c.act, "action", lose_reply)
    env.client.post("/sort/auto", json={"enabled": True})
    deadline = time.monotonic() + 6
    while c.orch.auto and time.monotonic() < deadline:
        time.sleep(.05)
    assert not c.orch.auto and not c.cfg.get("auto_enabled")
    assert len(st.actions) == 1
    assert env.client.get("/history/stats").json()["total"] == 0
