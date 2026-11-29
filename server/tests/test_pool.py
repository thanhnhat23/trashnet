"""Anti false-background filters, the active-learning pool and the empty-tray capture."""
import json

from services.detector import Detector
from fake_devices import BLUE


def _bg_box(conf):
    """A detector that 'sees' something in a corner of the frame whatever is there (a false hit on the background)."""
    def fn(rgb, c):
        return [(20, 20, 120, 100, conf, 0, "Paper")] if conf >= c else []
    return fn


def test_weak_box_on_unchanged_background_is_dropped(env):
    st = env.devices.state
    st.object = False
    env.client.post("/camera/reference")
    env.container.detector = Detector(predict_fn=_bg_box(0.40))
    env.container.classifier._fn = None
    r = env.client.post("/sort/capture", json={}).json()
    assert r["ok"] and r["has_object"] is False          # looks like the empty tray: no item
    env.container.detector = Detector(predict_fn=_bg_box(0.90))
    r = env.client.post("/sort/capture", json={}).json()
    assert r["has_object"] is True and r["item"] == "Paper"   # a confident box is trusted even without a visible change


def test_oversized_and_tiny_boxes_are_dropped(env):
    env.devices.state.object = False
    env.container.classifier._fn = None
    env.container.detector = Detector(predict_fn=lambda rgb, c: [(0, 0, 319, 239, 0.95, 0, "Paper")])   # the whole tray
    assert env.client.post("/sort/capture", json={}).json()["has_object"] is False
    env.container.detector = Detector(predict_fn=lambda rgb, c: [(10, 10, 14, 14, 0.95, 0, "Paper")])   # a speck
    assert env.client.post("/sort/capture", json={}).json()["has_object"] is False


def test_unsure_frame_goes_to_the_pool_with_a_yolo_label(env):
    env.devices.state.object = True
    env.devices.state.color = BLUE
    env.container.classifier._fn = None
    env.container.detector = Detector(predict_fn=lambda rgb, c: [(100, 70, 220, 170, 0.35, 5 % 4, "Paper")] if c <= 0.35 else [])
    env.container.detector.metrics = {"classes": ["Battery", "Bio", "Glass", "Mask", "Metal", "Paper", "Plastic"]}
    r = env.client.post("/sort/capture", json={}).json()
    assert r["uncertain"] and r["label"] == "other" and r.get("pooled") == "uncertain"
    pool = env.container.pool.root
    jpgs = list(pool.glob("*.jpg"))
    assert len(jpgs) == 1
    cls, cx, cy, w, h = jpgs[0].with_suffix(".txt").read_text().split()
    assert cls == "5" and 0 < float(cx) < 1 and 0 < float(w) < 1                      # Paper = raw class 5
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


def test_pool_is_capped(tmp_path):
    import numpy as np
    from services.pool import AlPool
    p = AlPool(tmp_path, max_files=3)
    for _ in range(6):
        p.save_uncertain(np.zeros((20, 20, 3), np.uint8), [1, 1, 10, 10], 0, {"why": "t"})
    assert p.counts()["uncertain"] == 3 and len(list(tmp_path.glob("*.json"))) == 3
