"""Browser smoke test: loads every view, runs one sort cycle against fake devices."""
import os
import re
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402

from fake_devices import BLUE  # noqa: E402

SHOTS = os.environ.get("TN_SHOTS", "")


@pytest.mark.parametrize("role", ["cam", "actuator"])
def test_wifi_setup_page(role):
    html = (Path(__file__).resolve().parents[2] / "firmware/tn_common/prov_page.html").read_text("utf-8")
    sent = []

    def device(route):
        path = route.request.url.split("/")[-1]
        if not path:
            return route.fulfill(content_type="text/html", body=html)
        if path == "status":
            return route.fulfill(json={"role": role})
        if path == "scan":
            return route.fulfill(json=[{"ssid": "Lab", "rssi": -58, "lock": True}])
        if path == "wifi" and route.request.method == "POST":
            sent.append(route.request.post_data_json)
            return route.fulfill(json={"ok": True, "sync": role == "actuator" and sent[-1]["sync"]})
        return route.fulfill(content_type="application/json", body="null")

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("TN_BROWSER_CHANNEL"))
        page = browser.new_page()
        page.route("**/*", device)
        page.goto("http://localhost/")
        page.get_by_text("Lab").click()
        assert page.locator("#pair").is_visible() == (role == "actuator")
        assert page.locator("#manual").is_visible() == (role == "cam")
        page.fill("#pw", "test-only")
        page.click("#go")
        page.wait_for_selector("#msg.ok")
        assert sent[0]["ssid"] == "Lab"
        if role == "actuator":
            assert sent[0]["sync"] and "camera" in page.inner_text("#msg")
        else:
            assert sent[0]["sync"] is False
        browser.close()


def test_alignment_on_live_and_reload(env):
    from playwright.sync_api import expect
    from test_alignment import tray
    c = env.container
    c.ref.set(tray())
    c.cfg.update({"auto_interval_sec": .1})
    env.devices.state.frame = lambda: tray(10)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("TN_BROWSER_CHANNEL"))
        page = browser.new_page()
        page.goto(f"http://127.0.0.1:{env.port}/", wait_until="domcontentloaded")
        auto = page.get_by_role("switch").first
        auto.click()
        warning = page.get_by_text("Auto đã tạm dừng")
        expect(warning).to_be_visible(timeout=9000)
        expect(auto).to_have_attribute("aria-checked", "false")
        page.reload(wait_until="domcontentloaded")
        expect(warning).to_be_visible()
        env.devices.state.frame = lambda: tray()
        auto.click()
        expect(warning).to_have_count(0)
        expect(auto).to_have_attribute("aria-checked", "true")
        assert not env.devices.state.actions
        browser.close()


def test_live_faults(env):
    from playwright.sync_api import expect
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("TN_BROWSER_CHANNEL"))
        page = browser.new_page()
        page.route("**/api/v1/events", lambda route: route.abort())
        page.goto(f"http://127.0.0.1:{env.port}/", wait_until="domcontentloaded")
        capture = page.get_by_text("Chụp & phân loại", exact=True)
        expect(capture).to_be_disabled()
        page.unroute("**/api/v1/events")
        page.reload(wait_until="domcontentloaded")
        expect(capture).to_be_enabled()
        env.client.post("/devices/heartbeat", json={"role": "cam", "ip": f"127.0.0.1:{env.devices.cam_port}",
                                                  "stream_port": env.devices.stream_port, "brownout_boot": True})
        expect(page.get_by_text("khởi động lại do sụt áp")).to_be_visible()
        page.route("**/api/v1/camera/flash", lambda r: r.fulfill(status=502, json={"detail": "offline"}))
        flash = page.get_by_role("switch").nth(1)
        flash.click()
        expect(page.locator(".toast").last).to_contain_text("offline")
        expect(flash).to_have_attribute("aria-checked", "false")
        page.unroute("**/api/v1/camera/flash")
        flash.click()
        expect(flash).to_have_attribute("aria-checked", "true")
        browser.close()


def test_silent_event_stream_requires_new_snapshot(env):
    from playwright.sync_api import expect
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("TN_BROWSER_CHANNEL"))
        page = browser.new_page()
        page.clock.install()
        page.add_init_script("""
          window.streams = [];
          window.EventSource = class extends EventTarget {
            constructor() { super(); streams.push(this); }
            close() { this.closed = true; }
            hello() {
              const data = JSON.stringify({devices: [], state: 'idle', auto: false});
              this.dispatchEvent(new MessageEvent('hello', {data}));
            }
          };
        """)
        page.goto(f"http://127.0.0.1:{env.port}/", wait_until="domcontentloaded")
        capture = page.get_by_text("Chụp & phân loại", exact=True)
        expect(capture).to_be_disabled()
        page.evaluate("streams[0].hello()")
        expect(capture).to_be_enabled()
        page.clock.fast_forward(18000)
        expect(capture).to_be_disabled()
        assert page.evaluate("streams.length === 2 && streams[0].closed")
        page.evaluate("streams[1].hello()")
        expect(capture).to_be_enabled()
        browser.close()


def test_live_bin_contents(env):
    from playwright.sync_api import expect
    st = env.devices.state
    st.weight_g = 250
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("TN_BROWSER_CHANNEL"))
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        page.goto(f"http://127.0.0.1:{env.port}/", wait_until="domcontentloaded")
        sensors = page.locator(".sensors")
        value = sensors.locator(".bin-value strong")
        expect(value).to_have_text("500 đ")
        expect(sensors).to_contain_text("250 g")
        stage = page.locator(".stage").bounding_box()
        assert sensors.bounding_box()["x"] >= stage["x"] + stage["width"]
        controls = page.locator(".live-auto .panel").bounding_box()
        assert sensors.bounding_box()["y"] >= controls["y"] + controls["height"]
        assert abs(page.locator(".res-card").bounding_box()["y"] - stage["y"]) < 2
        panel = sensors.bounding_box()
        readings = sensors.locator(":scope > div:not(.bin-value)")
        assert readings.count() == 3
        assert len({r.bounding_box()["y"] for r in readings.all()}) == 1
        assert abs(panel["y"] + panel["height"] - stage["y"] - stage["height"]) < 2
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/bin.png")
        env.container.orch.last = {
            "label": "ewaste", "bin": 2, "confidence": .89, "item": "Electronic", "item_conf": .89,
            "raw_scores": {"Electronic": .89, "Mask": .06, "Plastic": .04, "Paper": .01, "Battery": .05, "Metal": .03},
            "scores": {"ewaste": .89, "paper": .01, "plastic": .04, "other": .06},
            "timing": {"detect_ms": 25, "total_ms": 250}, "weighed": True, "weight_g": 250, "price_vnd": 500,
            "dispatch": {"state": "done", "ms": 3050},
        }
        page.reload(wait_until="domcontentloaded")
        expect(page.locator(".disp.ok")).to_be_visible()
        for width in (1366, 1100):
            page.set_viewport_size({"width": width, "height": 768})
            panel = sensors.bounding_box()
            stage = page.locator(".stage").bounding_box()
            assert abs(panel["y"] + panel["height"] - stage["y"] - stage["height"]) < 2
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/long-result.png")
        page.locator(".ai-details summary").click()
        expect(page.locator(".raw-chips")).to_be_visible()
        assert sensors.bounding_box() == panel
        env.client.patch("/settings", json={"values": {"price_per_kg": {"ewaste": 5000}}})
        expect(value).to_have_text("1.250 đ")
        st.weight_g = -27
        expect(value).to_have_text("0 đ")
        expect(sensors).to_contain_text("0 g")
        expect(sensors).not_to_contain_text("-27")
        page.click('#nav a[href="#/devices"]')
        expect(page.locator(".scale-read .bin-value")).to_contain_text("0 đ")
        expect(page.locator(".scale-read .mono")).to_have_text("0 g")
        page.click('#nav a[href="#/live"]')
        st.weight_g = 125
        expect(value).to_have_text("625 đ")
        st.weight_g = 0
        expect(value).to_have_text("0 đ")
        st.scale_ok = False
        expect(value).to_have_text("—")
        page.set_viewport_size({"width": 375, "height": 812})
        assert len({r.bounding_box()["y"] for r in readings.all()}) == 1
        controls = page.locator(".live-auto .panel").bounding_box()
        assert sensors.bounding_box()["y"] >= controls["y"] + controls["height"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()


def test_english_live_weight_and_value(env):
    from playwright.sync_api import expect
    st = env.devices.state
    st.weight_g = 1250
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("TN_BROWSER_CHANNEL"))
        page = browser.new_page(viewport={"width": 375, "height": 812})
        page.add_init_script("localStorage.setItem('tn_lang','en')")
        page.goto(f"http://127.0.0.1:{env.port}/", wait_until="domcontentloaded")
        panel = page.locator(".sensors")
        value = panel.locator(".bin-value strong")
        expect(panel).to_contain_text("Current bin value")
        expect(value).to_have_text("2,500 VND")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        st.weight_g = -100
        expect(value).to_have_text("0 VND")
        expect(panel).to_contain_text("0 g")
        st.scale_ok = False
        expect(value).to_have_text("—")
        expect(panel).to_contain_text("Signal lost")
        browser.close()


def test_actuator_restart_on_live(env, monkeypatch):
    from playwright.sync_api import expect
    st = env.devices.state
    read = env.container.act.status

    async def status():
        data = await read()
        if st.actions:
            return dict(data, boot_id="B", reset_reason="brownout", job_id="", job_done=True,
                        state="idle", step="home", tray_lost=True, position=0)
        return dict(data, boot_id="A")

    monkeypatch.setattr(env.container.act, "status", status)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("TN_BROWSER_CHANNEL"))
        page = browser.new_page()
        page.goto(f"http://127.0.0.1:{env.port}/", wait_until="domcontentloaded")
        page.get_by_text("Chụp khay trống").click()
        page.wait_for_selector(".toast")
        st.object, st.color = True, BLUE
        page.get_by_text("Chụp & phân loại").click()
        expect(page.locator(".disp.bad")).to_contain_text("brownout", timeout=12000)
        page.reload(wait_until="domcontentloaded")
        expect(page.locator(".disp.bad")).to_contain_text("brownout")
        page.click("#languageToggle")
        expect(page.locator(".disp.bad")).to_contain_text("Actuator restarted")
        page.click('#nav a[href="#/devices"]')
        expect(page.get_by_text("Last reset: brownout")).to_be_visible()
        expect(page.get_by_text("Alignment required", exact=True)).to_be_visible()
        assert len(st.actions) == 1
        browser.close()


@pytest.mark.parametrize("language", ["vi", "en"])
def test_stats_layout(env, language):
    from datetime import date, timedelta
    today = date.today()
    data = dict(total=60, uncertain=6, avg_confidence=.82, weighed=3, weight_g=109.8, price_vnd=220,
                by_label=dict(paper=10, plastic=10, ewaste=20, other=20),
                by_label_weight=dict(ewaste=109.8, paper=0),
                by_item={label: dict(n=10, avg_conf=.82, uncertain=1)
                         for label in ("Electronic", "Paper", "Metal", "Battery", "Plastic", "Mask")},
                by_day=[dict(day=str(today - timedelta(days=2)), n=12), dict(day=str(today), n=5)])
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("TN_BROWSER_CHANNEL"))
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.add_init_script(f"localStorage.setItem('tn_lang','{language}')")
        page.route("**/api/v1/history/stats", lambda route: route.fulfill(json=data))
        page.goto(f"http://127.0.0.1:{env.port}/#/stats", wait_until="domcontentloaded")
        page.wait_for_selector(".class-table")
        page.evaluate("document.fonts.ready")
        assert page.locator(".tile").count() == 5
        from playwright.sync_api import expect
        value = page.locator(".tile-value").last
        expect(page.locator(".tile-value").nth(3)).to_have_text("109,8 g" if language == "vi" else "109.8 g")
        expect(value).to_have_text("220 đ" if language == "vi" else "220 VND")
        env.client.patch("/settings", json={"values": {"price_per_kg": {"ewaste": 5000, "paper": 1000}}})
        expect(value).to_have_text("549 đ" if language == "vi" else "549 VND")
        env.client.patch("/settings", json={"values": {"price_per_kg": {"ewaste": 0, "paper": 0}}})
        expect(value).to_have_text("0 đ" if language == "vi" else "0 VND")
        assert page.locator(".class-table tbody tr").count() == 6
        assert page.locator(".day-col").count() == 14
        assert page.locator(".day-col b").all_text_contents() == ["12", "5"]
        assert page.evaluate("document.documentElement.scrollHeight <= innerHeight")
        for width in (1024, 821, 375, 320):
            page.set_viewport_size({"width": width, "height": 768})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()


def test_settings_do_not_restore_an_old_price(env):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("TN_BROWSER_CHANNEL"))
        page = browser.new_page()
        page.goto(f"http://127.0.0.1:{env.port}/#/settings", wait_until="domcontentloaded")
        page.wait_for_selector(".thresholds input")
        env.client.patch("/settings", json={"values": {"price_per_kg": {"ewaste": 5000}}}).raise_for_status()
        page.locator(".thresholds input").first.fill("71")
        with page.expect_response(lambda r: r.request.method == "PATCH" and r.url.endswith("/settings")):
            page.locator(".savebar button").click()
        assert env.container.cfg.get("det_tau") == .71
        assert env.container.cfg.get("price_per_kg")["ewaste"] == 5000
        browser.close()


def test_quick_buttons_and_model_card(env):
    from playwright.sync_api import expect
    from services.detector import validation_metrics
    env.devices.state.calib["scale_full_g"] = 3000
    root = Path(__file__).resolve().parents[2]
    env.container.detector.validation = validation_metrics(root / "server/models/trashnet-det.pt",
                                                          root / "docs/split-evaluation.json")
    sent = []
    def control(route):
        sent.append(route.request.post_data_json)
        route.fulfill(json={"ok": True})
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("TN_BROWSER_CHANNEL"))
        page = browser.new_page(viewport={"width": 1024, "height": 768})
        page.add_init_script("localStorage.setItem('tn_lang','en')")
        page.route("**/api/v1/actuator/control", control)
        page.goto(f"http://127.0.0.1:{env.port}/#/devices", wait_until="domcontentloaded")
        buttons = page.locator(".quick-tests button")
        expect(buttons).to_have_count(12)
        expect(page.locator(".scale-read")).to_be_visible()
        expect(page.locator("#view")).not_to_contain_text("null")
        env.devices.state.weight_g = 1500
        expect(page.locator(".scale-read .bar i")).to_have_attribute("style", re.compile("width: 50%"))
        assert len({b.bounding_box()["y"] for b in buttons.all()}) == 1
        for button in buttons.all():
            with page.expect_response("**/api/v1/actuator/control"):
                button.click()
        assert sent == ([dict(action="rotate", bin=i) for i in range(1, 5)] +
                        [dict(action=a) for a in ("lid_open", "lid_close", "dump")] +
                        [dict(action="jog", dir=d, ms=t) for d, t in [(-1, 30), (-1, 10), (1, 10), (1, 30)]] +
                        [dict(action="home_set")])
        page.click('#nav a[href="#/settings"]')
        expect(page.get_by_text("Use model", exact=True).first).to_be_visible()
        expect(page.get_by_text("Use global", exact=True).first).to_be_visible()
        expect(page.locator(".validation")).to_contain_text("95.55%")
        expect(page.locator(".validation")).to_contain_text("96.54%")
        page.set_viewport_size({"width": 320, "height": 760})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()


def test_ui_flow(env):
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("TN_BROWSER_CHANNEL"))
        page = browser.new_page(viewport={"width": 1100, "height": 760})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(f"http://127.0.0.1:{env.port}/")
        try:
            page.wait_for_selector("#nav a", timeout=8000)
        except Exception:
            raise AssertionError(f"UI did not render: {errors}")

        env.devices.state.object = False
        sensors = page.locator('.sensors')
        sensors.get_by_text('12 cm', exact=True).wait_for()
        assert '78 cm' in sensors.inner_text() and '0 g' in sensors.inner_text()
        page.get_by_text("Chụp khay trống").click()
        page.wait_for_selector(".toast")
        env.devices.state.object, env.devices.state.color = True, BLUE
        env.devices.state.job_seconds = 3
        page.get_by_text("Chụp & phân loại").click()
        page.wait_for_selector(".disp.run", timeout=15000)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector(".disp.ok", timeout=15000)
        assert "ngăn 1" in page.locator(".disp.ok").inner_text()
        bounds = sensors.bounding_box()
        assert bounds["y"] + bounds["height"] <= page.viewport_size["height"]
        stage = page.locator(".stage").bounding_box()
        assert abs(bounds["y"] + bounds["height"] - stage["y"] - stage["height"]) < 2
        assert len(env.devices.state.actions) == 1
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/live.png")
        page.locator(".tabs >> text=Điều khiển").click()
        page.wait_for_selector(".bin-dot")
        assert page.locator(".bin-dot").count() == 4
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/live_remote.png")

        for name in ("history", "stats", "devices", "settings"):
            page.goto(f"http://127.0.0.1:{env.port}/#/{name}")
            page.wait_for_timeout(700)
            if SHOTS:
                page.screenshot(path=f"{SHOTS}/{name}.png")
        assert page.locator("#status .dot.ok").count() >= 2
        page.click("#languageToggle")
        page.wait_for_selector("html[lang=en] #nav")
        assert page.url.endswith("#/settings")
        page.set_viewport_size({"width": 320, "height": 760})
        for view, label in (("settings", "Detection threshold"), ("stats", "Average confidence"),
                            ("history", "Sorting history"), ("devices", "Reconnect"),
                            ("live", "Capture & sort")):
            page.click(f'#nav a[href="#/{view}"]')
            page.locator("#view").get_by_text(label).first.wait_for(timeout=5000)
            for text in page.locator('#view button, #view summary').all_text_contents():
                assert text.isascii() or not any(c.isalpha() and not c.isascii() for c in text), (view, text)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), view
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("html[lang=en] .sensors")
        page.click("#languageToggle")
        page.get_by_text("Chụp & phân loại").wait_for()
        browser.close()
    real = [e for e in errors if "favicon" not in e and "Failed to load resource" not in e]
    assert not real, real
