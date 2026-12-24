"""Bin-full handling: only bins with a sensor can be full, other bins keep sorting, events on change, auto waits for the bin."""
import time

from fake_devices import BLUE, GRAY
from test_detect import _use_detector

BROWN = (60, 60, 140)   # BGR; the fake detector calls this class 2 (Battery & co): bin 3


def test_manual_lid_pauses_auto_until_closed(env):
    st = env.devices.state
    _use_detector(env)
    st.object, st.color = True, BLUE
    env.container.cfg.update({"auto_interval_sec": 0.15})
    url = "/actuator/control"
    assert env.client.post(url, json={"action": "lid_open"}).is_success
    env.client.post("/sort/auto", json={"enabled": True})
    try:
        time.sleep(3.6)
        assert env.client.get("/actuator/status").json()["lid_open"]
        assert not st.actions and "capture" not in st.calls
        assert env.client.post(url, json={"action": "lid_close"}).is_success
        for _ in range(60):
            if st.actions:
                break
            time.sleep(0.1)
        assert st.actions and st.actions[0]["bin"] == 1
    finally:
        env.client.post("/sort/auto", json={"enabled": False})


def _sort(env, color):
    env.devices.state.object = True
    env.devices.state.color = color
    return env.client.post("/sort/capture", json={}).json()


def test_recheck_full_when_busy_job_finishes(env, monkeypatch):
    st = env.devices.state
    env.client.post("/camera/reference")
    attempts = []

    async def busy_then_full(bin_no, label, name):
        attempts.append(bin_no)
        st.full[bin_no - 1] = True
        return 409, {"error": "busy"}

    monkeypatch.setattr(env.container.act, "action", busy_then_full)
    blocked = _sort(env, GRAY)
    assert blocked["error"] == "bin_full" and attempts == [3]


def _events(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def test_full_lid_bin_does_not_block_other_bins(env):
    st = env.devices.state
    st.object = False
    env.client.post("/camera/reference")
    st.full = [False, False, True, False]            # bin 3 (CB1) is full, nothing else
    ok = _sort(env, BLUE)                             # paper -> bin 1: must go through
    assert ok["bin"] == 1 and ok["dispatched"] and not ok.get("error")
    blocked = _sort(env, GRAY)                        # uncertain -> other -> bin 3: refused
    assert blocked["bin"] == 3 and blocked["error"] == "bin_full" and not blocked["dispatched"]
    assert env.container.orch._full_bin == 3
    st.full = [False] * 4
    assert _sort(env, GRAY)["dispatched"]


def test_bin_full_events_only_on_change(env):
    orch, q = env.container.orch, env.container.bus.open()
    base = {"online": True, "scale_bin": 2, "weight_g": 150.0}
    orch._track_full({**base, "full": [False] * 4, "fill_cm": [None, None, 12.0, None]})
    assert _events(q) == []                           # nothing full at start: nothing to say
    orch._track_full({**base, "full": [False, False, True, False], "fill_cm": [None, None, 2.8, None]})
    ev = _events(q)
    assert [(e["type"], e["data"]["bin"], e["data"]["full"], e["data"]["dist_cm"]) for e in ev] == [("bin_full", 3, True, 2.8)]
    orch._track_full({**base, "full": [False, False, True, False], "fill_cm": [None, None, 2.9, None]})
    assert _events(q) == []                           # same state: silent
    orch._track_full({**base, "full": [False, True, True, False], "fill_cm": [None, None, 2.9, None]})
    ev = _events(q)
    assert len(ev) == 1 and ev[0]["data"]["bin"] == 2 and ev[0]["data"]["weight_g"] == 150.0   # full by weight
    orch._track_full({**base, "full": [False] * 4, "fill_cm": [None, None, 9.0, None]})
    assert sorted((e["data"]["bin"], e["data"]["full"]) for e in _events(q)) == [(2, False), (3, False)]
    env.container.bus.close(q)


def test_auto_waits_for_the_full_bin_then_sorts_the_item(env):
    st, cfg = env.devices.state, env.container.cfg
    cfg.update({"auto_interval_sec": 0.2, "cooldown_sec": 0.05})
    _use_detector(env)                                # the auto loop of the real system runs on the detector
    st.full = [False, False, True, False]
    st.object, st.color = True, BROWN                 # "other": goes to bin 3 (full)
    env.client.post("/sort/auto", json={"enabled": True})
    for _ in range(80):                               # the loop was already asleep on the default 3 s interval
        if env.container.orch._full_bin:
            break
        time.sleep(0.1)
    assert env.container.orch._full_bin == 3          # the item was due, bin 3 refused it
    time.sleep(1.0)
    assert st.actions == []                           # nothing dumped, and no endless retry either
    st.full = [False] * 4                             # the user empties the bin
    for _ in range(60):
        if st.actions:
            break
        time.sleep(0.1)
    env.client.post("/sort/auto", json={"enabled": False})
    assert st.actions and st.actions[0]["bin"] == 3
    assert env.container.orch._full_bin == 0
