"""Load cell: weight and price on the result, history columns, stats, tare/calibration proxy."""
import sqlite3

from fake_devices import BLUE, GREEN


def test_invalid_rates_leave_saved_prices_intact(env):
    initial = env.container.cfg.get("price_per_kg")
    for bad in [None, [], {"ewaste": -1}, {"ewaste": True}, {"ewaste": "5000"}, {"unknown": 10}, {"ewaste": 1_000_001}]:
        response = env.client.patch("/settings", json={"values": {"price_per_kg": bad}})
        assert response.status_code == 422
        assert env.container.cfg.get("price_per_kg") == initial
    for valid in (0, 1_000_000):
        env.client.patch("/settings", json={"values": {"price_per_kg": {"ewaste": valid}}}).raise_for_status()
        assert env.container.cfg.get("price_per_kg")["ewaste"] == valid


def test_live_zero_band_preserves_item_and_missing_sensor(env):
    st = env.devices.state
    st.item_job, st.item_g = "job1", 1.5
    for value in (-2.1, -2, -0.4, 0, 1.7, 2, 2.1, 250):
        st.weight_g = value
        data = env.client.get("/actuator/status").json()
        assert data["weight_g"] == (0 if abs(value) <= 2 else value)
        assert data["last_item_g"] == 1.5
    st.scale_ok = False
    assert env.client.get("/actuator/status").json()["weight_g"] is None


def _sort(env, color):
    env.devices.state.object = True
    env.devices.state.color = color
    return env.client.post("/sort/capture", json={}).json()


def _ready(env):
    env.devices.state.object = False
    assert env.client.post("/camera/reference").json()["ok"]


def test_ewaste_gets_weight_and_price(env):
    _ready(env)
    env.devices.state.item_g = 250.0
    res = _sort(env, GREEN)                      # ewaste -> bin 2 (scale bin)
    assert res["label"] == "ewaste" and res["weighed"] is True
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
    env.client.patch("/settings", json={"values": {"price_per_kg": {"ewaste": 5000}}})
    env.devices.state.item_g = 100.0
    assert _sort(env, GREEN)["price_vnd"] == 500


def test_stats_totals(env):
    _ready(env)
    env.devices.state.item_g = 300.0
    _sort(env, GREEN)
    _sort(env, BLUE)
    st = env.client.get("/history/stats").json()
    assert st["weight_g"] == 300.0 and st["price_vnd"] == 600 and st["weighed"] == 1
    assert st["by_label_weight"]["ewaste"] == 300.0 and st["by_label_price"]["paper"] == 0


def test_live_bin_value_changes_without_repricing_history(env):
    _ready(env)
    st = env.devices.state
    st.item_g = 250
    assert _sort(env, GREEN)["price_vnd"] == 500
    st.weight_g = 400
    assert env.client.get("/actuator/status").json()["bin_value_vnd"] == 800
    env.client.patch("/settings", json={"values": {"price_per_kg": {"ewaste": 5000}}})
    for grams, expected in [(400, 2000), (150, 750), (2, 0), (0, 0), (-35, 0)]:
        st.weight_g = grams
        assert env.client.get("/actuator/status").json()["bin_value_vnd"] == expected
    st.weight_g = 400
    env.client.patch("/settings", json={"values": {"price_per_kg": {"ewaste": 0}}})
    assert env.client.get("/actuator/status").json()["bin_value_vnd"] == 0
    st.scale_ok = False
    assert env.client.get("/actuator/status").json()["bin_value_vnd"] is None
    totals = env.client.get("/history/stats").json()
    assert (totals["weight_g"], totals["price_vnd"], totals["weighed"]) == (250, 500, 1)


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
