"""Regression tests for the boundary between a prediction and a motor command."""
import asyncio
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


@pytest.mark.parametrize("reply", [b"not json", b"{}", b"[]"])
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
