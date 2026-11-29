"""The server keeps the board's calibration in var/device_config.json and restores it after a flash erase."""
import json
import time


def _wait(fn, secs=8.0):
    end = time.time() + secs
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.2)
    return False


def _sse(env):
    """The monitor only polls the board while a browser listens: hold one SSE connection open."""
    import httpx
    import threading

    def run():
        try:
            with httpx.stream("GET", f"http://127.0.0.1:{env.port}/api/v1/events", timeout=30) as r:
                for _ in r.iter_lines():
                    pass
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=run, daemon=True).start()


def test_changes_are_backed_up(env):
    _sse(env)
    path = env.container.backup.path
    assert _wait(lambda: path.exists())
    assert env.client.post("/actuator/calib", json={"t90_fwd_ms": 777}).json()["t90_fwd_ms"] == 777
    assert _wait(lambda: json.loads(path.read_text())["actuator"]["calib"].get("t90_fwd_ms") == 777)
    data = json.loads(path.read_text())["actuator"]
    assert "version" not in data["calib"] and data["scale"]["factor"] == 430.0


def test_erased_board_gets_its_config_back(env):
    _sse(env)
    st = env.devices.state
    env.client.post("/actuator/calib", json={"t90_fwd_ms": 888})
    assert _wait(lambda: env.container.backup.get("actuator").get("calib", {}).get("t90_fwd_ms") == 888)
    st.scale.update({"offset": 4242, "factor": 399.5, "cal": True})
    st.scale_rev += 1
    assert _wait(lambda: env.container.backup.get("actuator").get("scale", {}).get("offset") == 4242)
    # simulate clean_flash: defaults, nothing saved
    st.calib.update({"t90_fwd_ms": 950})
    st.scale.update({"offset": 0, "factor": 430.0, "cal": False})
    st.calib_saved = st.scale_saved = False
    assert _wait(lambda: st.calib_saved and st.scale_saved)
    assert st.calib["t90_fwd_ms"] == 888 and st.scale["offset"] == 4242 and st.scale["cal"] is True


def test_defaults_never_overwrite_backup(env):
    _sse(env)
    env.client.post("/actuator/calib", json={"t90_fwd_ms": 901})
    assert _wait(lambda: env.container.backup.get("actuator").get("calib", {}).get("t90_fwd_ms") == 901)
    env.devices.state.calib_saved = False                 # board reports "nothing saved" ...
    env.devices.state.calib.update({"t90_fwd_ms": 950})   # ... and shows defaults
    time.sleep(1.5)
    assert env.container.backup.get("actuator")["calib"]["t90_fwd_ms"] in (901,)


def test_manual_restore_and_info(env):
    _sse(env)
    env.client.post("/actuator/calib", json={"t90_fwd_ms": 910})
    assert _wait(lambda: env.container.backup.get("actuator").get("calib", {}).get("t90_fwd_ms") == 910)
    env.devices.state.calib["t90_fwd_ms"] = 1
    info = env.client.get("/actuator/backup").json()
    assert info["has_calib"] and info["has_scale"] and info["path"].endswith("device_config.json")
    assert env.client.post("/actuator/backup/restore").json()["restored"]
    assert env.devices.state.calib["t90_fwd_ms"] == 910
