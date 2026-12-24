"""ml/ tools that run without torch: evaluation logic and the pool review mode of al_review."""
import sys
from pathlib import Path

import numpy as np

ML = Path(__file__).resolve().parents[2] / "ml"
sys.path.insert(0, str(ML))

import al_review  # noqa: E402
import eval_detect7 as ev  # noqa: E402

NAMES = ["Battery", "Electronic", "Mask", "Metal", "Paper", "Plastic"]


def test_training_and_bin_order():
    from detect_classes import CLASSES
    from domain import labels
    from services.detector import Detector
    from collect_app import CLASS_TO_BIN
    assert CLASSES == labels.DETECT_CLASSES == NAMES
    detector = Detector()
    for i, name in enumerate(NAMES):
        assert detector.raw_index(name) == i
        assert labels.bin_of(name) == CLASS_TO_BIN[i]
    assert labels.bin_of("unknown") == 3
    assert detector.raw_index("unknown") is None


def _img(gt, pred):
    """gt: [(cls, cx)], pred: [(cls, cx, conf)] - boxes are 0.2 wide on a line."""
    box = lambda cx: [cx, 0.5, 0.2, 0.2]  # noqa: E731
    return {"gt_cls": [g[0] for g in gt], "gt_box": [box(g[1]) for g in gt],
            "pr_cls": [p[0] for p in pred], "pr_box": [box(p[1]) for p in pred], "pr_conf": [p[2] for p in pred]}


def test_confusion_matrix_has_background_row_and_column():
    images = [_img([(4, 0.3)], [(4, 0.3, 0.9)]),                    # Paper found
              _img([(2, 0.3)], [(5, 0.3, 0.8)]),                    # Mask seen as Plastic
              _img([(0, 0.3)], []),                                 # Battery missed
              _img([], [(1, 0.7, 0.7)])]                            # Electronic on an empty tray
    m = ev.confusion(images, 6, 0.5)
    assert m[4, 4] == 1 and m[2, 5] == 1 and m[0, 6] == 1 and m[6, 1] == 1 and m.sum() == 4
    bm, bins = ev.collapse(m, NAMES)
    assert bins == ["Paper", "E-waste", "Other", "Plastic"]
    assert bm[2, 3] == 1 and bm[0, 0] == 1                          # Other -> Plastic, Paper correct
    assert bm[1, 4] == 1 and bm[4, 1] == 1                          # Missed Battery, false Electronic


def test_battery_seen_as_metal_is_a_class_and_bin_error():
    images = [_img([(0, 0.3)], [(3, 0.3, 0.9)])] * 3
    m = ev.confusion(images, 6, 0.5)
    assert m[0, 3] == 3
    bm, bins = ev.collapse(m, NAMES)
    assert bm[bins.index("E-waste"), bins.index("Other")] == 3


def test_suggested_thresholds():
    rng = np.random.default_rng(0)
    images = []
    for _ in range(200):                                            # high confidence = right, low confidence = often wrong
        right = rng.random() < 0.5
        conf = rng.uniform(0.7, 0.99) if right else rng.uniform(0.15, 0.5)
        pred_cls = 4 if (right or rng.random() < 0.2) else 5        # Paper truth; the wrong ones say Plastic
        images.append(_img([(4, 0.3)], [(pred_cls, 0.3, conf)]))
    conf, sweep = ev.best_conf(images, 6)
    assert 0.1 <= conf <= 0.9 and len(sweep) > 10
    tau = ev.best_tau(images, NAMES, 0.1, target=0.95)
    assert tau["bin_accuracy"] >= 0.95 and tau["tau"] >= 0.5 and 0.3 < tau["coverage"] < 0.7
    text, data = ev.report(images, NAMES, 0.95)
    assert "det_conf" in text and "Confusion 4 bins" in text and data["per_class"]["Paper"]["support"] == 200


def test_pool_review_and_merge(tmp_path):
    import json, types
    pool, data, review = tmp_path / "pool", tmp_path / "data" / "detect", tmp_path / "review"
    (pool / "empty").mkdir(parents=True)
    (data / "train" / "images").mkdir(parents=True)
    (data / "train" / "labels").mkdir(parents=True)
    (data / "data.yaml").write_text("names:\n" + "".join(f"  {i}: {n}\n" for i, n in enumerate(NAMES)))
    (pool / "a1.jpg").write_bytes(b"jpg"); (pool / "a1.txt").write_text("5 0.5 0.5 0.2 0.2\n")
    (pool / "a1.json").write_text(json.dumps({"why": "uncertain", "item": "Paper", "item_conf": 0.35}))
    (pool / "empty" / "e1.jpg").write_bytes(b"jpg"); (pool / "empty" / "e1.txt").write_text("")
    a = types.SimpleNamespace(pool=pool, data=data, review=review, split="train")
    al_review.cmd_pool(a)
    batch = review / "batch"
    assert (batch / "images" / "pool_a1.jpg").exists() and (batch / "images" / "empty_e1.jpg").exists()
    assert (batch / "labels" / "pool_a1.txt").read_text().startswith("4 ")
    assert (batch / "labels" / "empty_e1.txt").read_text() == "" and "Battery" in (batch / "labels" / "classes.txt").read_text()
    (batch / "labels" / "pool_a1.txt").write_text("2 0.4 0.4 0.2 0.2\n")       # the reviewer fixes Paper -> Mask
    al_review.cmd_merge(a)
    assert (data / "train" / "labels" / "al3_pool_a1.txt").read_text().startswith("2 ")
    assert (data / "train" / "images" / "al3_empty_e1.jpg").exists() and (data / "train" / "labels" / "al3_empty_e1.txt").read_text() == ""
    assert not (pool / "a1.jpg").exists() and (pool / "_merged" / "a1.jpg").exists() and not list(pool.glob("*.jpg"))
    assert not (review / "batch").exists() and list(review.glob("done_*"))
