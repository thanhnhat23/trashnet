"""Detection thresholds, the active-learning pool and empty-tray capture."""
import json

from services.detector import Detector
from fake_devices import BLUE


def _bg_box(conf):
    """A detector that 'sees' something in a corner of the frame whatever is there (a false hit on the background)."""
    def fn(rgb, c):
        return [(20, 20, 120, 100, conf, 0, "Paper")] if conf >= c else []
    return fn


def test_saved_background_does_not_override_detector_threshold(env):
    st = env.devices.state
    st.object = False
    env.client.post("/camera/reference")
    env.container.cfg.update({"det_conf": 0.50})
    env.container.detector = Detector(predict_fn=_bg_box(0.40))
    env.container.classifier._fn = None
    r = env.client.post("/sort/capture", json={}).json()
    assert r["ok"] and not r["has_object"] and not st.actions
    env.container.detector = Detector(predict_fn=_bg_box(0.90))
    r = env.client.post("/sort/capture", json={}).json()
    assert r["ok"] and r["has_object"] and r["dispatched"]
    assert len(st.actions) == 1


def test_oversized_and_tiny_boxes_are_dropped(env):
    env.devices.state.object = False
    env.container.classifier._fn = None
    env.container.detector = Detector(predict_fn=lambda rgb, c: [(0, 0, 319, 239, 0.95, 0, "Paper")])   # the whole tray
    assert env.client.post("/sort/capture", json={}).json()["has_object"] is False
    env.container.detector = Detector(predict_fn=lambda rgb, c: [(10, 10, 14, 14, 0.95, 0, "Paper")])   # a speck
    assert env.client.post("/sort/capture", json={}).json()["has_object"] is False


def test_unsure_frame_goes_to_the_pool_with_a_yolo_label(env):
    env.container.cfg.update({"det_tau_by_class": {"Paper": 0.60}})  # make the 0.35 prediction uncertain regardless of installed metrics
    env.devices.state.object = True
    env.devices.state.color = BLUE
    env.container.classifier._fn = None
    env.container.detector = Detector(predict_fn=lambda rgb, c: [(100, 70, 220, 170, 0.35, 0, "Paper")] if c <= 0.35 else [])
    r = env.client.post("/sort/capture", json={}).json()
    assert r["uncertain"] and r["label"] == "other" and r.get("pooled") == "uncertain"
    pool = env.container.pool.root
    jpgs = list(pool.glob("*.jpg"))
    assert len(jpgs) == 1
    cls, cx, cy, w, h = jpgs[0].with_suffix(".txt").read_text().split()
    assert cls == "4" and 0 < float(cx) < 1 and 0 < float(w) < 1                      # Paper = raw class 4
    meta = json.loads(jpgs[0].with_suffix(".json").read_text())
    assert meta["why"] == "uncertain" and meta["raw_scores"]["Paper"] > 0.3


def test_confident_frame_is_not_pooled(env):
    env.devices.state.object = True
    env.container.classifier._fn = None
    env.container.detector = Detector(predict_fn=lambda rgb, c: [(100, 70, 220, 170, 0.95, 0, "Paper")])
    r = env.client.post("/sort/capture", json={}).json()
    assert not r["uncertain"] and "pooled" not in r and env.container.pool.counts() == {"uncertain": 0, "empty": 0}
    assert r["timing"]["detect_ms"] >= 0 and r["timing"]["total_ms"] >= 0


def test_capture_empty_tray(env):
    st = env.devices.state
    env.container.classifier._fn = None
    env.container.detector = Detector(predict_fn=lambda rgb, c: [(100, 70, 220, 170, 0.9, 0, "Paper")] if rgb[100, 150, 0] < 100 or rgb[100, 150, 2] > 150 else [])
    st.object, st.color = True, BLUE
    bad = env.client.post("/camera/empty").json()
    assert bad["ok"] is False and bad["error"] == "tray_not_empty" and bad["detections"]
    st.object = False
    ok = env.client.post("/camera/empty").json()
    assert ok["ok"] and ok["pool"]["empty"] == 1 and env.container.ref.ready
    img = next((env.container.pool.root / "empty").glob("*.jpg"))
    assert img.with_suffix(".txt").read_text() == ""                                # empty label file = background
    info = env.client.get("/info").json()
    assert info["pool"]["empty"] == 1 and "classes" in info["detector"]


def test_confirm_empty_tray_after_false_detection(env):
    env.devices.state.object = False
    env.container.classifier._fn = None
    env.container.detector = Detector(predict_fn=lambda rgb, c: [(20, 20, 120, 100, 0.40, 0, "Mask")])

    blocked = env.client.post("/camera/empty").json()
    assert blocked["error"] == "tray_not_empty" and blocked["detections"][0]["item"] == "Mask"
    assert not env.container.ref.ready and env.container.pool.counts()["empty"] == 0

    saved = env.client.post("/camera/empty", json={"confirmed_empty": True}).json()
    assert saved["ok"] and saved["pool"]["empty"] == 1
    assert env.container.ref_path.is_file()
    sample = env.container.pool.root / "empty" / (saved["saved"] + ".txt")
    assert sample.read_text() == ""
    # Confirming an empty sample labels it for training, not as a live exclusion mask.
    assert not env.devices.state.actions
    assert env.client.post("/camera/empty").json()["error"] == "tray_not_empty"
    env.container.detector = Detector(predict_fn=lambda *_: [])
    assert env.client.post("/sort/capture", json={}).json()["has_object"] is False
    assert not env.devices.state.actions


def test_pool_is_capped(tmp_path):
    import numpy as np
    from services.pool import AlPool
    p = AlPool(tmp_path, max_files=3)
    for _ in range(6):
        p.save_uncertain(np.zeros((20, 20, 3), np.uint8), [1, 1, 10, 10], 0, {"why": "t"})
    assert p.counts()["uncertain"] == 3 and len(list(tmp_path.glob("*.json"))) == 3
