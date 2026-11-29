"""Load cell: weight and price on the result, history columns, stats, tare/calibration proxy."""
import sqlite3

from fake_devices import BLUE, GREEN


def _sort(env, color):
    env.devices.state.object = True
    env.devices.state.color = color
    return env.client.post("/sort/capture", json={}).json()


def _ready(env):
    env.devices.state.object = False
    assert env.client.post("/camera/reference").json()["ok"]


def test_glass_gets_weight_and_price(env):
    _ready(env)
    env.devices.state.item_g = 250.0
    res = _sort(env, GREEN)                      # glass -> bin 2 (scale bin)
    assert res["label"] == "glass" and res["weighed"] is True
    assert res["weight_g"] == 250.0 and res["price_vnd"] == 500   # 0.25 kg * 2000 d/kg
    item = env.client.get("/history").json()["items"][0]
    assert item["weight_g"] == 250.0 and item["price_vnd"] == 500


def test_other_bins_have_no_weight(env):
    _ready(env)
    res = _sort(env, BLUE)                       # paper -> bin 1: no scale
    assert res["weighed"] is False and res["weight_g"] is None and res["price_vnd"] is None


def test_unweighable_item_is_null_not_zero(env):
    _ready(env)
    env.devices.state.item_g = None
    res = _sort(env, GREEN)
    assert res["weighed"] is True and res["weight_g"] is None and res["price_vnd"] is None


def test_price_is_editable(env):
    _ready(env)
    env.client.patch("/settings", json={"values": {"price_per_kg": {"glass": 5000}}})
    env.devices.state.item_g = 100.0
    assert _sort(env, GREEN)["price_vnd"] == 500


def test_stats_totals(env):
    _ready(env)
    env.devices.state.item_g = 300.0
    _sort(env, GREEN)
    _sort(env, BLUE)
    st = env.client.get("/history/stats").json()
    assert st["weight_g"] == 300.0 and st["price_vnd"] == 600 and st["weighed"] == 1
    assert st["by_label_weight"]["glass"] == 300.0 and st["by_label_price"]["paper"] == 0


def test_old_database_is_migrated(tmp_path):
    from services.history_repo import HistoryRepo
    db = tmp_path / "h.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE history (id TEXT PRIMARY KEY, ts REAL, label TEXT, bin INTEGER,"
              " confidence REAL, uncertain INTEGER, source TEXT)")
    c.execute("INSERT INTO history VALUES ('a', 1.0, 'paper', 1, 0.9, 0, 'x')")
    c.commit()
    c.close()
    repo = HistoryRepo(db, tmp_path / "t")
    row = repo.list()[0]
    assert row["weight_g"] is None and row["price_vnd"] is None
    assert repo.stats()["total"] == 1


def test_tare_and_cal_proxy(env):
    assert env.client.post("/actuator/scale/tare").json()["ok"]
    assert env.client.post("/actuator/scale/cal", json={"grams": 500}).json()["ok"]
    assert env.client.post("/actuator/scale/cal", json={"grams": 5}).status_code == 422
