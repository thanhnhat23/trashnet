import asyncio

import httpx
import pytest

from services.device_clients import DeviceError


def test_collector_rescan_without_sorter(tmp_path, monkeypatch):
    import collect_app

    settings = collect_app.Settings
    monkeypatch.setattr(collect_app, "Settings", lambda: settings(tmp_path / "settings.json"))

    async def check():
        app = collect_app.create_collect_app(network=False)
        c = app.state.tn
        await c.http.aclose()
        for role in ("cam", "actuator"):
            c.registry.update(role, f"http://{role}")

        def status(request):
            return httpx.Response(200, json={"role": request.url.host})

        async with httpx.AsyncClient(transport=httpx.MockTransport(status)) as devices:
            c.http = c.cam.http = devices
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                result = (await client.post("/api/rescan")).json()
                assert result["cam"]["online"]
                assert (await c.cam.status())["role"] == "cam"
                c.registry.update("cam", "http://actuator")
                with pytest.raises(DeviceError):
                    await c.cam.status()

    asyncio.run(check())
