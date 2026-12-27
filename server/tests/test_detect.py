"""Detection mode: boxes trigger sorting; white paper on a white tray is still caught."""
import hashlib
import json
from itertools import product

import cv2
import numpy as np

from fake_devices import BLUE, GREEN
from services import vision
from services.detector import Detector, best_detection, vote_detections, Det, validation_metrics


def test_validation_follows_weights(tmp_path):
    weights, report = tmp_path / "model.pt", tmp_path / "report.json"
    weights.write_bytes(b"first")
    assert not validation_metrics(weights, report)
    report.write_text("{")
    assert not validation_metrics(weights, report)
    scores = dict(map50=.9, map50_95=.7, precision=.8, recall=.6)
    data = dict(model_sha256=hashlib.sha256(b"first").hexdigest(),
                val_real=dict(unique_images=98, metrics=scores),
                val_mixed=dict(unique_images=998, metrics=dict(scores, recall=.95)))
    report.write_text(json.dumps(data))
    validation = validation_metrics(weights, report)
    assert validation["val_real"] == dict(scores, val_images=98)
    assert validation["val_mixed"]["recall"] == .95
    weights.write_bytes(b"replacement")
    assert not validation_metrics(weights, report)


def colour_detector(rgb, conf):
    """Fake YOLO: boxes the saturated blob; class by colour; GRAY blobs only appear at low confidence."""
    bgr = rgb[:, :, ::-1].astype(int)
    sat = bgr.max(axis=2) - bgr.min(axis=2)
    mask = (sat > 60).astype(np.uint8)
    if mask.sum() < 200:
        return []
    ys, xs = np.nonzero(mask)
    r, g, b = rgb[mask > 0].mean(axis=0)
    cls = 0 if b > 150 else 1 if g > 120 and r < 100 else 3 if r > 150 else 2
    return [(xs.min(), ys.min(), xs.max(), ys.max(), 0.9, cls)]


def _use_detector(env):
    env.container.detector = Detector(predict_fn=colour_detector)
    env.container.classifier._fn = None  # prove the detector alone drives the cycle


def test_detect_mode_needs_no_reference_and_sorts(env):
    _use_detector(env)
    env.devices.state.object = True
    env.devices.state.color = BLUE
    res = env.client.post("/sort/capture", json={}).json()
    assert res["mode"] == "detect" and res["label"] == "paper" and res["bin"] == 1
    assert res["box"] and res["dispatched"] and res["job_done"]
    env.devices.state.color = GREEN
    assert env.client.post("/sort/capture", json={}).json()["label"] == "ewaste"


def test_detect_mode_empty_tray_returns_no_object(env):
    _use_detector(env)
    env.devices.state.object = False
    assert env.client.post("/sort/capture", json={}).json()["has_object"] is False


def test_multiple_boxes_are_reported_and_keep_the_tray_still(env):
    st = env.devices.state
    st.object = True

    def detect(rgb, conf):
        return [
            (15, 35, 100, 124, 0.93, 0, "Paper"),
            (16, 36, 100, 124, 0.80, 3, "Plastic"),  # competing label for the first object
            (200, 115, 295, 220, 0.88, 0, "Paper"),  # separate object, same class
        ]

    env.container.detector = Detector(predict_fn=detect)
    q = env.container.bus.open()
    try:
        captured = env.client.post("/sort/capture", json={}).json()
        uploaded = env.client.post("/predict", content=st.jpeg(), headers={"Content-Type": "image/jpeg"}).json()
        messages = []
        while not q.empty():
            messages.append(q.get_nowait())
    finally:
        env.container.bus.close(q)
    assert [m["data"] for m in messages if m["type"] == "result"] == [captured]
    assert captured["detections"] == uploaded["detections"] == [
        {"box": [15, 35, 100, 124], "item": "Paper", "label": "paper", "confidence": 0.93},
        {"box": [200, 115, 295, 220], "item": "Paper", "label": "paper", "confidence": 0.88},
    ]
    assert captured["frame"] == [320, 240] and captured["dispatched"] is False
    assert not st.actions and not env.client.get("/history").json()["items"]


def test_auto_waits_for_one_item_before_sorting(env):
    import time

    rows = [(100, 75, 215, 165, 0.93, 0, "Paper"), (235, 120, 308, 220, 0.88, 3, "Plastic")]
    st = env.devices.state
    st.object = True
    env.container.detector = Detector(predict_fn=lambda rgb, conf: rows)
    env.container.cfg.update({"auto_interval_sec": 0.1})
    env.client.post("/sort/auto", json={"enabled": True})
    try:
        for _ in range(60):
            last = env.container.orch.last
            if last is not None and last.get("detections"):
                break
            time.sleep(0.1)
        assert last and last["source"] == "auto" and len(last["detections"]) == 2
        assert not st.actions
        rows.pop()
        for _ in range(60):
            if st.actions:
                break
            time.sleep(0.1)
        assert st.actions and st.actions[0]["bin"] == 1
    finally:
        env.client.post("/sort/auto", json={"enabled": False})


def test_battery_shadow_keeps_cell_and_skips_ambiguous_edges(env):
    frame = np.full((240, 320, 3), 175, np.uint8)
    det = Det(110, 15, 210, 215, 0.9, 1, "Battery")
    box_of = env.container.orch._box_of
    assert box_of(det, frame).as_list() == [110, 15, 210, 215]
    cv2.rectangle(frame, (120, 20), (200, 170), (115, 115, 115), -1)
    frame = cv2.GaussianBlur(frame, (41, 41), 10)
    cv2.circle(frame, (160, 165), 40, (85, 40, 20), -1)
    x1, y1, x2, y2 = box_of(det, frame).as_list()
    assert x1 <= 120 and 105 < y1 <= 125 and x2 >= 200 and y2 >= 205
    cv2.rectangle(frame, (120, 20), (200, 165), (85, 40, 20), -1)
    assert box_of(det, frame).as_list() == [110, 15, 210, 215]


def test_auto_ignores_soft_shadow_but_finds_smaller_item():
    ref = vision.TrayReference()
    base = np.full((600, 800, 3), 170, np.uint8)
    ref.set(base)
    shadow = base - np.clip((np.arange(800) - 440) * 0.4, 0, 60).astype(np.uint8)[None, :, None]
    assert vision.find_object(shadow, ref, min_diff=8) is not None
    assert vision.find_object(shadow, ref, min_diff=8, tray_only=True) is None
    shadow[220:350, 250:380] = 70
    box = vision.find_object(shadow, ref, min_diff=8, tray_only=True)
    assert box is not None and box.x < 315 < box.x + box.w < 440


def test_auto_ignores_rotated_rim_but_sorts_unknown_inside(env):
    import time
    st = env.devices.state
    base = np.full((240, 320, 3), 150, np.uint8)
    tilted = base.copy()
    cv2.fillPoly(tilted, [np.array([[0, 100], [36, 210], [76, 239], [0, 239]])], (25, 25, 25))
    item = tilted.copy()
    item[80:150, 125:195] = 205
    st.frame = lambda: item if st.object else tilted
    c = env.container
    c.ref.set(base)
    assert vision.find_object(tilted, c.ref, min_diff=8) is not None
    # Both the change cue and a confident YOLO box on the edge must be rejected.
    c.detector = Detector(predict_fn=lambda rgb, conf: [])
    assert not c.orch._locate(tilted, tray_only=True)
    edge = Det(0, 100, 76, 240, 0.95, 2, "Metal")
    assert not c.orch._locate(tilted, [edge], tray_only=True)
    assert c.orch._locate(item, [edge], tray_only=True)[0].conf == 0
    c.cfg.update({"auto_interval_sec": 0.1, "vote_frames": 5})
    env.client.post("/sort/auto", json={"enabled": True})
    try:
        for _ in range(80):
            if st.calls.count("capture") >= 7:
                break
            time.sleep(0.05)
        assert st.calls.count("capture") >= 7
        assert not st.actions and c.orch.last is None and not c.pool.counts()["uncertain"]
        st.object = True
        for _ in range(100):
            if st.actions:
                break
            time.sleep(0.05)
        assert st.actions and st.actions[0]["bin"] == 3
    finally:
        env.client.post("/sort/auto", json={"enabled": False})


def test_auto_does_not_dispatch_a_transient_change(env, monkeypatch):
    import asyncio
    c = env.container
    c.detector = Detector(predict_fn=lambda rgb, conf: [])
    empty = np.full((240, 320, 3), 150, np.uint8)
    changed = empty.copy()
    changed[70:160, 100:220] = 40
    c.ref.set(empty)
    c.cfg.update({"vote_frames": 5})

    async def grab(n, first):
        return [changed, changed, empty, empty, empty]

    monkeypatch.setattr(c.orch, "_grab", grab)
    result = asyncio.run(c.orch._cycle_detect("auto", None))
    assert not result["has_object"] and not env.devices.state.actions


def test_auto_waits_for_hand_even_with_confident_paper(env):
    import time
    st, c = env.devices.state, env.container
    paper = np.full((240, 320, 3), 175, np.uint8)
    paper[75:165, 100:215] = BLUE
    hand = paper.copy()
    hand[:135, 130:] = (105, 130, 150)
    assert vision.hand_in_frame(hand)
    assert not vision.hand_in_frame(paper)
    st.frame = lambda: paper if st.object else hand
    c.detector = Detector(predict_fn=lambda rgb, conf: [(100, 75, 215, 165, .98, 0, "Paper")])
    c.cfg.update({"auto_interval_sec": 0.1})
    env.client.post("/sort/auto", json={"enabled": True})
    try:
        for _ in range(100):
            if st.calls.count("capture") >= 7:
                break
            time.sleep(.05)
        assert st.calls.count("capture") >= 7 and not st.actions and c.orch.last is None
        st.object = True
        for _ in range(100):
            if st.actions:
                break
            time.sleep(.05)
        assert st.actions and st.actions[0]["bin"] == 1
    finally:
        env.client.post("/sort/auto", json={"enabled": False})


def test_stable_yolo_detection_is_not_vetoed_by_saved_background(env, monkeypatch):
    st, c = env.devices.state, env.container
    base = np.full((240, 320, 3), 175, np.uint8)
    c.ref.set(base)
    st.frame = lambda: base - 35
    c.detector = Detector(predict_fn=lambda rgb, conf: [(40, 10, 280, 220, .79, 2, "Metal")])

    def unexpected_check(*args, **kwargs):
        raise AssertionError("A YOLO detection should not require a foreground mask")

    monkeypatch.setattr(vision, "find_object", unexpected_check)
    result = env.client.post("/sort/capture", json={}).json()
    assert result["item"] == "Metal" and result["bin"] == 3
    assert result["dispatched"] and len(st.actions) == 1


def test_small_item_removed_after_vote_blocks_action(env, monkeypatch):
    _use_detector(env)
    item = np.full((240, 320, 3), 175, np.uint8)
    empty = item.copy()
    item[90:112, 120:142] = BLUE
    assert not vision.tray_moving(item, empty)

    async def grab(n, first):
        return [item] * n

    async def fresh(n):
        return [empty]

    orch = env.container.orch
    monkeypatch.setattr(orch, "_grab", grab)
    monkeypatch.setattr(orch, "_stream_frames", fresh)
    result = env.client.post("/sort/capture", json={}).json()
    assert result["reason"] == "tray_obstructed"
    assert not env.devices.state.actions and orch.last is None


def test_hand_returns_during_inference(env, monkeypatch):
    import asyncio
    c = env.container
    _use_detector(env)
    paper = np.full((240, 320, 3), 175, np.uint8)
    paper[75:165, 100:215] = BLUE
    hand = paper.copy()
    hand[:135, 130:] = (105, 130, 150)

    async def grab(n, first):
        return [paper] * n

    async def fresh(n):
        return [hand]

    monkeypatch.setattr(c.orch, "_grab", grab)
    monkeypatch.setattr(c.orch, "_stream_frames", fresh)
    monkeypatch.setattr(c.orch, "auto", True)
    result = asyncio.run(c.orch._cycle_detect("auto", None))
    assert result["reason"] == "tray_obstructed" and not env.devices.state.actions
    assert c.orch.last is None


def test_auto_triggers_without_reference(env):
    import time
    _use_detector(env)
    env.container.cfg.update({"auto_interval_sec": 0.1, "cooldown_sec": 0.05})
    env.devices.state.object = True
    env.devices.state.color = BLUE
    env.client.post("/sort/auto", json={"enabled": True})
    for _ in range(60):
        if env.devices.state.actions:
            break
        time.sleep(0.1)
    env.client.post("/sort/auto", json={"enabled": False})
    assert env.devices.state.actions and env.devices.state.actions[0]["bin"] == 1


def _white_tray(paper: bool, seed=0):
    rng = np.random.default_rng(seed)
    img = np.full((240, 320, 3), 238, np.float32)
    if paper:
        shadow = np.zeros((240, 320), np.float32)
        cv2.rectangle(shadow, (116, 90), (220, 172), 1.0, -1)
        shadow = cv2.GaussianBlur(shadow, (0, 0), 6)
        img -= 10 * shadow[..., None]                                             # faint soft shadow
        cv2.rectangle(img, (112, 82), (212, 162), (252, 252, 252), -1)           # white paper on top
    img += rng.normal(0, 1.5, img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


def test_white_paper_on_white_tray_found_by_change_cue():
    ref = vision.TrayReference()
    ref.set(_white_tray(False, 1))
    frame = _white_tray(True, 2)
    assert vision.find_object(frame, ref, 0.015) is None                         # classic threshold: invisible
    box = vision.find_object(frame, ref, 0.015, min_diff=8)
    assert box is not None and 60 < box.w < 140 and 50 < box.h < 120
    assert vision.find_object(_white_tray(False, 3), ref, 0.015, min_diff=8) is None   # no false alarm on grain


def test_cue_only_hit_goes_to_other_not_silence(env):
    """Detector blind (white paper): the cue still triggers and the item lands in 'other'."""
    env.container.detector = Detector(predict_fn=lambda rgb, conf: [])
    env.container.cfg.update({"min_area_frac": 0.01})
    st = env.devices.state
    st.frame = lambda: _white_tray(st.object, 7)
    st.jpeg = lambda: cv2.imencode(".jpg", st.frame(), [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()
    st.object = False
    assert env.client.post("/camera/reference").json()["ok"]
    st.object = True
    res = env.client.post("/sort/capture", json={}).json()
    assert res["has_object"] and res["uncertain"] and res["label"] == "other" and res["bin"] == 3


def test_only_recognized_items_use_dedicated_bins(env):
    st = env.devices.state
    st.object = True
    for name, confidence, target in [
        ("Battery", 0.92, 2), ("Electronic", 0.92, 2), ("Paper", 0.92, 1),
        ("Plastic", 0.92, 4), ("Mask", 0.92, 3), ("Metal", 0.92, 3),
        ("Unknown object", 0.99, 3), ("Paper", 0.23, 1), ("Battery", 0.23, 2),
        ("Electronic", 0.34, 3), ("Plastic", 0.35, 4),
    ]:
        # Deliberately stale class index: route by the model's name.
        env.container.detector = Detector(predict_fn=lambda rgb, conf: [(90, 70, 220, 170, confidence, 0, name)])
        result = env.client.post("/sort/capture", json={}).json()
        assert result["bin"] == st.actions[-1]["bin"] == target
        if target == 3:
            assert result["label"] == "other"


def test_class_thresholds_saved_and_applied(env):
    from config import Settings
    client = env.client
    cfg = client.get("/settings").json()
    overrides = cfg["det_tau_by_class"]
    assert overrides == cfg["_meta"]["defaults"]["det_tau_by_class"]
    assert overrides["Battery"] == overrides["Paper"] == 0.20
    assert overrides["Electronic"] is None and cfg["_meta"]["model"]["det_tau"] == 0.35

    def patch(values):
        return client.patch("/settings", json={"values": {"det_tau_by_class": values}})

    for invalid in [None, {"Extra": 0.1}, {"Paper": -1}, {"Paper": 1.01}, {"Mask": True}]:
        assert patch(invalid).status_code == 422
    st = env.devices.state
    st.object = True
    env.container.detector = Detector(predict_fn=lambda rgb, c: [(90, 70, 220, 170, 0.23, 0, "Paper")])
    def predict():
        return client.post("/predict", content=st.jpeg(), headers={"Content-Type": "image/jpeg"}).json()["bin"]
    assert predict() == 1
    assert patch({"Paper": 0.4}).status_code == 200
    assert predict() == 3
    stored = Settings(env.container.cfg.path).get("det_tau_by_class")
    assert stored["Paper"] == 0.4 and stored["Battery"] == 0.2
    assert patch({"Paper": None}).status_code == 200
    assert predict() == 3
    assert patch({"Paper": 0.2}).status_code == 200
    assert predict() == 1


def test_battery_and_electronic_vote_after_thresholding(env):
    cfg = env.container.cfg
    cfg.update({"det_tau_by_class": {"Battery": 0.2, "Electronic": 0.6}})
    battery = Det(1, 1, 10, 10, 0.22, 1, "Battery")
    board = Det(1, 1, 10, 10, 0.61, 1, "Electronic")
    weak = Det(1, 1, 10, 10, 0.59, 1, "Electronic")
    for frames, expected in [([battery, board, board, weak, None], "ewaste"),
                             ([battery, board, weak, weak, None], "other")]:
        probs, best = vote_detections(frames, [1]*5, 0.35, cfg.get("det_tau_by_class"))
        assert env.container.orch._decide_det(best, probs, frames).label == expected


def test_strict_majority_in_every_five_frame_order(env):
    """Only three qualifying votes may select a dedicated bin, regardless of order or sharpness."""
    thresholds = {"Paper": .35, "Battery": .20, "Electronic": .60, "Plastic": .35}
    env.container.cfg.update({"det_tau_by_class": thresholds})
    orch = env.container.orch
    # Expected votes are specified independently of detector threshold and routing helpers.
    cases = [
        (None, None),
        (Det(1, 1, 10, 10, .35, 0, "Paper"), "paper"),
        (Det(1, 1, 10, 10, .20, 1, "Battery"), "ewaste"),
        (Det(1, 1, 10, 10, .60, 1, "Electronic"), "ewaste"),
        (Det(1, 1, 10, 10, .59, 1, "Electronic"), None),
        (Det(1, 1, 10, 10, .99, 3, "Plastic"), "plastic"),
    ]
    for series in product(cases, repeat=5):
        frames, votes = zip(*series)
        expected = next((v for v in ("paper", "ewaste", "plastic") if votes.count(v) >= 3), "other")
        probs, best = vote_detections(frames, [1, 1, 1, 1, 100], .35, thresholds)
        if not any(frames):
            assert best is None and probs is None
        else:
            assert orch._decide_det(best, probs, frames).label == expected, frames


def test_five_frame_thresholds_and_majority(env):
    env.container.detector = Detector(predict_fn=lambda rgb, conf: [])
    env.container.cfg.update({"vote_frames": 5, "det_tau_by_class": {"Paper": None}})
    orch = env.container.orch
    conf, _, tau = orch._det_params()
    assert (conf, tau) == (0.20, 0.35)
    paper = Det(90, 70, 220, 170, 0.35, 0, "Paper")
    weak = Det(90, 70, 220, 170, 0.34, 0, "Paper")
    plastic = Det(90, 70, 220, 170, 0.99, 3, "Plastic")
    for frames, expected in [
        ([paper, paper, paper, plastic, plastic], "paper"),
        ([paper, paper, paper, weak, None], "paper"),
        ([paper, paper, weak, plastic, None], "other"),
        ([weak] * 5, "other"),
    ]:
        probs, best = vote_detections(frames, [1, 1, 1, 100, 100], tau)
        assert orch._decide_det(best, probs, frames).label == expected


def test_single_confident_frame_cannot_override_unknown_frames(env):
    env.container.detector = Detector(predict_fn=lambda rgb, conf: [])
    paper = Det(90, 70, 220, 170, 0.95, 0, "Paper")
    unknown = Det(90, 70, 220, 170, 0.0, 2)
    for frames, expected in [([paper, unknown, unknown], "other"), ([paper, paper, unknown], "paper")]:
        probs, best = vote_detections(frames, [100, 1, 1])
        decision = env.container.orch._decide_det(best, probs, frames)
        assert decision.label == expected


def test_vote_and_best():
    a, b = Det(0, 0, 10, 10, 0.9, 0), Det(0, 0, 10, 10, 0.5, 1)
    assert best_detection([a, b]) is a and best_detection([]) is None
    probs, best = vote_detections([a, a, b], [1, 1, 1])
    assert best.cls == 0 and probs[0] > probs[1]
    assert vote_detections([None, None], [1, 1]) == (None, None)


def test_rescan_finds_devices(env, monkeypatch):
    # A physical board advertised on the LAN must not replace the fake camera.
    from unittest.mock import AsyncMock
    monkeypatch.setattr("services.rescan._resolve", AsyncMock(return_value=""))
    r = env.client.post("/devices/rescan?deep=false").json()["devices"]
    assert all(d["online"] for d in r)
    # stored URL points nowhere -> offline, then a manual fix + rescan brings it back
    env.container.registry.devices["cam"].url = "http://127.0.0.1:9"
    r = env.client.post("/devices/rescan?deep=false").json()["devices"]
    assert not {d["role"]: d for d in r}["cam"]["online"]
    env.client.post("/devices/manual", json={"role": "cam", "url": f"127.0.0.1:{env.devices.cam_port}"})
    r = env.client.post("/devices/rescan?deep=false").json()["devices"]
    assert {d["role"]: d for d in r}["cam"]["online"]
    assert env.client.post("/sort/cycle", json={"enabled": True}).status_code in (404, 405)   # test cycle removed: Auto covers it


def two_class_detector(rgb, conf):
    """Fake YOLO that is unsure: the same box as paper 0.7 and plastic 0.3 (and noise elsewhere at 0.05)."""
    rows = colour_detector(rgb, conf)
    if not rows:
        return []
    x1, y1, x2, y2, _, _ = rows[0]
    out = [(x1, y1, x2, y2, 0.7, 0), (x1 + 2, y1 + 2, x2, y2, 0.3, 3), (0, 0, 20, 20, 0.05, 1)]
    return [r for r in out if r[4] >= conf]


def test_scores_show_every_bin_and_margin(env):
    env.container.detector = Detector(predict_fn=two_class_detector)
    env.container.classifier._fn = None
    env.devices.state.object, env.devices.state.color = True, BLUE
    res = env.client.post("/sort/capture", json={}).json()
    assert res["label"] == "paper"
    sc = res["scores"]
    assert set(sc) == {"paper", "ewaste", "other", "plastic"}
    assert abs(sc["paper"] - 0.7) < 1e-3 and abs(sc["plastic"] - 0.3) < 1e-3
    assert sc["ewaste"] == 0          # the far-away box is another object, not a guess about this one
    assert abs(res["margin"] - 0.4) < 1e-3


def test_result_published_before_the_tray_finishes(env):
    """The card must show the decision while the actuator is still moving."""
    import asyncio
    _use_detector(env)
    bus = env.container.bus
    q = bus.open()
    try:
        env.devices.state.object, env.devices.state.color = True, BLUE
        env.client.post("/sort/capture", json={})
        msgs = []
        while not q.empty():
            msgs.append(q.get_nowait())
    finally:
        bus.close(q)
    results = [m["data"] for m in msgs if m["type"] == "result"]
    assert len(results) == 2
    assert results[0]["dispatch"]["state"] == "pending" and results[0]["label"] == "paper"
    assert results[1]["dispatch"]["state"] == "done" and results[1]["ts"] == results[0]["ts"]
    kinds = [m["type"] for m in msgs]
    first_result = kinds.index("result")
    waits = [i for i, m in enumerate(msgs) if m["type"] == "sort" and m["data"]["state"] == "wait"]
    assert waits and first_result < waits[0]


def test_capture_uses_live_stream_frames(env):
    """While someone watches the stream, sorting takes frames from it: no /capture, so the stream never freezes."""
    import threading
    import time as _t
    import httpx
    _use_detector(env)
    env.client.patch("/settings", json={"values": {"capture": {"res": "qvga", "q": 10, "flash": False, "warmup": 2}}})
    stop = threading.Event()

    def watch():
        with httpx.stream("GET", f"http://127.0.0.1:{env.port}/api/v1/camera/stream", timeout=10) as r:
            for _ in r.iter_bytes():
                if stop.is_set():
                    return

    t = threading.Thread(target=watch, daemon=True)
    t.start()
    for _ in range(40):
        if env.container.hub.live:
            break
        _t.sleep(0.1)
    assert env.container.hub.stats()["fps"] > 0
    env.devices.state.calls.clear()
    env.devices.state.object, env.devices.state.color = True, BLUE
    _t.sleep(0.3)
    res = env.client.post("/sort/capture", json={}).json()
    stop.set()
    assert res["label"] == "paper"
    assert "capture" not in env.devices.state.calls


def test_sse_result_arrives_while_actuator_still_moving(env):
    """End to end over real SSE: the first `result` event must reach the browser seconds before the POST returns."""
    import threading
    import time as _t
    import httpx
    _use_detector(env)
    env.devices.state.job_seconds = 3.0
    env.devices.state.object, env.devices.state.color = True, BLUE
    got = {}
    subscribed = threading.Event()

    def listen():
        with httpx.stream("GET", f"http://127.0.0.1:{env.port}/api/v1/events", timeout=20) as r:
            ev = ""
            for line in r.iter_lines():
                if line.startswith("event: "):
                    ev = line[7:]
                    if ev == "hello":
                        subscribed.set()
                elif line.startswith("data: ") and ev == "result":
                    got.setdefault("t", _t.monotonic())
                    got["state"] = line[6:]
                    return

    t = threading.Thread(target=listen, daemon=True)
    t.start()
    assert subscribed.wait(10), "SSE subscription did not open"
    t0 = _t.monotonic()
    env.client.post("/sort/capture", json={})
    t_post = _t.monotonic() - t0
    t.join(5)
    first = got["t"] - t0
    assert '"pending"' in got["state"]
    assert t_post > 2.5 and first < t_post - 2.0, (first, t_post)
