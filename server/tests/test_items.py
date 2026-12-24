"""Detector classes carried from the detector to the result, history, stats and CSV."""
import numpy as np

from services.detector import Detector
from fake_devices import BLUE, GREEN


def _det(rgb, conf):
    """Fake YOLO that also names the raw class: blue -> Paper(4), green -> Electronic(1, bin 2); a second box 'Plastic' on blue."""
    bgr = rgb[:, :, ::-1].astype(int)
    mask = ((bgr.max(axis=2) - bgr.min(axis=2)) > 60).astype(np.uint8)
    if mask.sum() < 200:
        return []
    ys, xs = np.nonzero(mask)
    b = rgb[mask > 0].mean(axis=0)[2] > 150
    box = (xs.min(), ys.min(), xs.max(), ys.max())
    if b:
        return [(*box, 0.80, 0, "Paper"), (*box, 0.30, 3, "Plastic")]
    return [(*box, 0.90, 1, "Electronic")]


def test_item_in_result_history_stats_csv(env):
    env.container.detector = Detector(predict_fn=_det)
    env.container.classifier._fn = None
    env.devices.state.object = True
    env.devices.state.color = BLUE
    r = env.client.post("/sort/capture", json={}).json()
    assert r["label"] == "paper" and r["bin"] == 1
    assert r["item"] == "Paper" and r["item_conf"] > 0.7
    assert set(r["raw_scores"]) == {"Paper", "Plastic"} and r["raw_scores"]["Paper"] > r["raw_scores"]["Plastic"]
    env.devices.state.color = GREEN
    g = env.client.post("/sort/capture", json={}).json()
    assert g["item"] == "Electronic" and g["bin"] == 2

    items = env.client.get("/history").json()
    by_item = items["stats"]["by_item"]
    assert by_item["Paper"]["n"] == 1 and by_item["Electronic"]["n"] == 1 and 0.7 < by_item["Paper"]["avg_conf"] <= 1
    newest = items["items"][0]
    assert newest["item"] == "Electronic" and newest["raw_scores"]["Electronic"] > 0.8

    csv_text = env.client.get("/history/export.csv").content.decode("utf-8-sig")
    head, *rows = csv_text.strip().splitlines()
    assert "item" in head and "score_Paper" in head and "score_Electronic" in head and len(rows) == 2


def test_old_database_without_item_columns_still_opens(tmp_path):
    import sqlite3
    from services.history_repo import HistoryRepo
    db = sqlite3.connect(tmp_path / "h.db")
    db.execute("CREATE TABLE history (id TEXT PRIMARY KEY, ts REAL, label TEXT, bin INTEGER, confidence REAL,"
               " uncertain INTEGER, source TEXT)")
    db.execute("INSERT INTO history VALUES ('a', 1.0, 'paper', 1, 0.9, 0, 'auto')")
    db.commit(); db.close()
    repo = HistoryRepo(tmp_path / "h.db", tmp_path / "t")
    rows = repo.list()
    assert rows[0]["item"] is None and rows[0]["raw_scores"] == {}
    assert repo.stats()["by_item"] == {}
