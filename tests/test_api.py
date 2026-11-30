from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from prometheus_client.parser import text_string_to_metric_families

from solixmanager.api import create_app, event_stream
from solixmanager.config import Config
from solixmanager.daemon import Daemon
from solixmanager.devices import DeviceState
from solixmanager.devices.mock import MockDevice

from .conftest import FakeClock

BASE = "http://127.0.0.1:8377"


def make_config(tmp_path: Path, token: str | None = None) -> Config:
    config = Config()
    config.storage.path = tmp_path / "telemetry.sqlite"
    config.devices.bluetooth = False
    if token:
        config.server.host = "0.0.0.0"
        config.server.token = token
    return config


@pytest.fixture
async def daemon(tmp_path: Path, clock: FakeClock) -> AsyncIterator[Daemon]:
    daemon = Daemon(make_config(tmp_path), clock=clock)
    yield daemon
    await daemon.manager.stop()
    daemon.store.close()


@pytest.fixture
async def device(daemon: Daemon, clock: FakeClock) -> MockDevice:
    """A connected simulated device with an hour of history."""
    device = MockDevice(1, interval=3600, clock=clock)
    await daemon.manager.add(device)
    await device.stop()  # drive the simulation by hand instead of on a timer
    device._set_state(DeviceState.CONNECTED)
    for _ in range(360):
        clock.advance(10)
        device.tick()
    return device


@pytest.fixture
async def client(daemon: Daemon) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(daemon, manage_daemon=False))
    async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
        yield client


async def test_status(client: httpx.AsyncClient, device: MockDevice) -> None:
    status = (await client.get("/api/v1/status")).json()
    assert status["bluetooth"] is False
    assert status["rows"]["samples_raw"] > 0


async def test_device_list_and_detail(client: httpx.AsyncClient, device: MockDevice) -> None:
    listing = (await client.get("/api/v1/devices")).json()
    assert [d["id"] for d in listing] == ["c200dc"]
    assert listing[0]["state"] == "connected"
    assert "serial" not in listing[0]

    detail = (await client.get("/api/v1/devices/c200dc")).json()
    assert detail["described"] is True
    assert {c["name"] for c in detail["controls"]} == {
        "display",
        "display_mode",
        "display_timeout",
        "device_timeout",
        "temperature_unit",
    }
    units = {m["key"]: m["unit"] for m in detail["metrics"]}
    assert units["power_in"] == "W"


async def test_unknown_device_is_404(client: httpx.AsyncClient) -> None:
    for path in ("/api/v1/devices/nope", "/api/v1/devices/nope/history?metrics=power_in"):
        response = await client.get(path)
        assert response.status_code == 404
        assert "nope" in response.json()["detail"]


async def test_history(client: httpx.AsyncClient, device: MockDevice) -> None:
    response = await client.get(
        "/api/v1/devices/c200dc/history",
        params={"metrics": "power_out, battery_percentage,unknown", "range": "30m", "step": "60s"},
    )
    body = response.json()
    assert response.status_code == 200
    assert body["columns"] == ["time", "average", "minimum", "maximum"]
    assert len(body["series"]["power_out"]) == 30
    assert len(body["series"]["battery_percentage"]) == 30
    assert body["series"]["unknown"] == []
    assert body["end"] - body["start"] == 1800


@pytest.mark.parametrize(
    "params",
    [
        {"metrics": "power_out", "range": "soon"},
        {"metrics": "power_out", "range": "1h", "start": "0"},
        {"metrics": "power_out", "start": "tomorrow"},
        {"metrics": "power_out", "step": "fast"},
        {"metrics": " , "},
    ],
)
async def test_history_rejects_bad_parameters(
    client: httpx.AsyncClient, device: MockDevice, params: dict[str, str]
) -> None:
    response = await client.get("/api/v1/devices/c200dc/history", params=params)
    assert response.status_code == 400
    assert response.json()["detail"]


async def test_summary_reports_energy(client: httpx.AsyncClient, device: MockDevice) -> None:
    body = (await client.get("/api/v1/devices/c200dc/summary", params={"range": "1h"})).json()
    assert body["energy_out_wh"] >= 0 and body["energy_in_wh"] >= 0
    assert body["energy_net_wh"] == pytest.approx(body["energy_in_wh"] - body["energy_out_wh"])
    battery = body["battery_percentage"]
    assert battery["minimum"] <= battery["average"] <= battery["maximum"]


async def test_control(client: httpx.AsyncClient, device: MockDevice) -> None:
    response = await client.post("/api/v1/devices/c200dc/controls/display", json={"value": "off"})
    assert response.status_code == 200
    detail = (await client.get("/api/v1/devices/c200dc")).json()
    assert detail["telemetry"]["is_display_on"] is False
    events = (await client.get("/api/v1/events", params={"device": "c200dc"})).json()
    assert events[0]["kind"] in ("command", "state")
    assert any(e["kind"] == "command" and e["key"] == "display" for e in events)


async def test_control_errors(client: httpx.AsyncClient, device: MockDevice) -> None:
    bad_value = await client.post(
        "/api/v1/devices/c200dc/controls/display_mode", json={"value": "BLINDING"}
    )
    assert bad_value.status_code == 400 and "choose one of" in bad_value.json()["detail"]
    missing = await client.post("/api/v1/devices/nope/controls/display", json={"value": "on"})
    assert missing.status_code == 404
    no_body = await client.post("/api/v1/devices/c200dc/controls/display", json={})
    assert no_body.status_code == 422

    device._set_state(DeviceState.OFFLINE)
    offline = await client.post("/api/v1/devices/c200dc/controls/display", json={"value": "on"})
    assert offline.status_code == 409


async def test_metrics_are_valid_prometheus(client: httpx.AsyncClient, device: MockDevice) -> None:
    response = await client.get("/metrics")
    assert response.headers["content-type"].startswith("text/plain")
    families = {f.name: f for f in text_string_to_metric_families(response.text)}
    labels = {"device": "c200dc", "model": "C200DC"}

    def value(name: str) -> float:
        (sample,) = families[name].samples
        assert sample.labels == labels
        return sample.value

    assert value("solix_device_connected") == 1
    assert 0 <= value("solix_battery_percent") <= 100
    assert value("solix_battery_capacity") == 192
    assert "solix_power_in_watts" in families and "solix_temperature_celsius" in families
    assert value("solix_is_display_on") == 1
    states = {s.labels["key"]: s.labels["value"] for s in families["solix_device_state"].samples}
    assert states["display_mode"] == "MEDIUM"
    assert "serial_number" not in states and "MOCK" not in response.text


async def test_metrics_hide_stale_values(client: httpx.AsyncClient, device: MockDevice) -> None:
    device._set_state(DeviceState.OFFLINE)
    text = (await client.get("/metrics")).text
    assert 'solix_device_connected{device="c200dc",model="C200DC"} 0.0' in text
    assert "solix_battery_percent" not in text


async def test_requests_must_be_addressed_to_localhost(daemon: Daemon) -> None:
    transport = httpx.ASGITransport(app=create_app(daemon, manage_daemon=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://evil.example") as client:
        response = await client.get("/api/v1/devices")
    assert response.status_code == 403


@pytest.mark.parametrize(
    ("origin", "status"),
    [
        ("http://evil.example", 403),
        ("null", 403),
        ("http://localhost:8377", 200),
        ("http://127.0.0.1:8377", 200),
    ],
)
async def test_cross_site_requests_are_refused(
    client: httpx.AsyncClient, origin: str, status: int
) -> None:
    response = await client.get("/api/v1/devices", headers={"Origin": origin})
    assert response.status_code == status


async def test_token_is_required_beyond_loopback(tmp_path: Path, clock: FakeClock) -> None:
    daemon = Daemon(make_config(tmp_path, token="s3cret"), clock=clock)
    transport = httpx.ASGITransport(app=create_app(daemon, manage_daemon=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://192.168.1.5:8377") as client:
        assert (await client.get("/api/v1/devices")).status_code == 401
        assert (await client.get("/metrics")).status_code == 401
        wrong = await client.get("/api/v1/devices", headers={"Authorization": "Bearer nope"})
        assert wrong.status_code == 401
        bearer = await client.get("/api/v1/devices", headers={"Authorization": "Bearer s3cret"})
        assert bearer.status_code == 200
        assert (await client.get("/api/v1/devices?token=s3cret")).status_code == 200
        assert (await client.get("/api/v1/devices?token=%C3%A9")).status_code == 401
        cookie = await client.get(
            "/api/v1/devices", headers={"Cookie": "solixmanager_token=s3cret"}
        )
        assert cookie.status_code == 200
    daemon.store.close()


async def test_event_stream_sends_snapshot_then_updates(
    daemon: Daemon, device: MockDevice, clock: FakeClock
) -> None:
    stream = event_stream(daemon, keepalive=0.05)
    first = await anext(stream)
    assert first.startswith("event: device\n")
    assert json.loads(first.split("data: ", 1)[1])["id"] == "c200dc"

    pending = asyncio.ensure_future(anext(stream))
    await asyncio.sleep(0)
    clock.advance(10)
    device.tick()
    update = await pending
    assert update.startswith("event: telemetry\n")
    assert json.loads(update.split("data: ", 1)[1])["device"] == "c200dc"

    assert await anext(stream) == ": keepalive\n\n"
    await stream.aclose()


async def test_out_of_range_parameters_are_refused(
    client: httpx.AsyncClient, device: MockDevice
) -> None:
    for path in (
        "/api/v1/events?limit=0",
        "/api/v1/events?limit=5000",
        "/api/v1/devices/c200dc/history?metrics=power_out&points=0",
        "/api/v1/devices/c200dc/estimate?load_watts=nan&hours=1",
        "/api/v1/devices/c200dc/estimate?hours=inf",
    ):
        response = await client.get(path)
        assert response.status_code == 400, path
