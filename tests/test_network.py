"""Access from other computers: off by default, view-only when on, never a way in for web pages."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from mcp.client.client import Client as McpClient

from solixmanager import network
from solixmanager.api import create_app
from solixmanager.cli import main
from solixmanager.config import Config, load_config, parse_config, save_settings
from solixmanager.daemon import Daemon, run
from solixmanager.devices import DeviceState
from solixmanager.devices.mock import MockDevice
from solixmanager.mcp_server import build_server
from solixmanager.service import REMOTE_CLIENT, LocalService

from .conftest import FakeClock
from .test_mcp import text

OTHER_COMPUTER = ("192.168.1.50", 51000)
THIS_COMPUTER = ("127.0.0.1", 51000)
LAN = "http://192.168.1.20:8377"


@pytest.fixture
async def daemon(tmp_path: Path, clock: FakeClock) -> AsyncIterator[Daemon]:
    config = Config()
    config.storage.path = tmp_path / "telemetry.sqlite"
    config.devices.bluetooth = False
    config.settings_file = tmp_path / "settings.json"
    daemon = Daemon(config, clock=clock)
    device = MockDevice(1, interval=3600, clock=clock, seed=7)
    await daemon.manager.add(device)
    await device.stop()
    device._set_state(DeviceState.CONNECTED)
    device.tick()
    yield daemon
    await daemon.manager.stop()
    daemon.store.close()


def browser(
    daemon: Daemon, client: tuple[str, int], base_url: str = LAN, **headers: str
) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=create_app(daemon, manage_daemon=False), client=client)
    return httpx.AsyncClient(transport=transport, base_url=base_url, headers=headers)


async def test_other_computers_are_refused_by_default(daemon: Daemon) -> None:
    assert daemon.config.server.bind_host == "127.0.0.1"
    async with browser(daemon, OTHER_COMPUTER) as client:
        response = await client.get("/api/v1/devices")
    assert response.status_code == 403
    assert "turned off" in response.json()["detail"]


async def test_with_network_access_other_computers_can_view(daemon: Daemon) -> None:
    daemon.config.server.network = True
    assert daemon.config.server.bind_host == "0.0.0.0"
    async with browser(daemon, OTHER_COMPUTER) as client:
        assert (await client.get("/")).status_code == 200
        assert (await client.get("/api/v1/devices")).json()[0]["id"] == "c200dc"
        assert (await client.get("/metrics")).status_code == 200
        status = (await client.get("/api/v1/status")).json()
    assert status["client"] == {"remote": True, "can_control": False}
    assert status["network"]["enabled"] is True and status["network"]["token_required"] is False


async def test_other_computers_cannot_change_settings_unless_allowed(daemon: Daemon) -> None:
    daemon.config.server.network = True
    path = "/api/v1/devices/c200dc/controls/display"
    async with browser(daemon, OTHER_COMPUTER) as client:
        refused = await client.post(path, json={"value": "off"})
        assert refused.status_code == 403 and "another computer" in refused.json()["detail"]
        daemon.config.server.remote_control = True
        assert (await client.post(path, json={"value": "off"})).status_code == 200
        assert (await client.get("/api/v1/status")).json()["client"]["can_control"] is True
    daemon.config.server.remote_control = False
    async with browser(daemon, THIS_COMPUTER, "http://127.0.0.1:8377") as client:
        assert (await client.post(path, json={"value": "on"})).status_code == 200


async def test_agents_on_other_computers_cannot_change_settings(daemon: Daemon) -> None:
    server = build_server(LocalService(daemon), allow_control=True)
    arguments = {"device": "c200dc", "setting": "display", "value": "off"}
    marker = REMOTE_CLIENT.set(True)
    try:
        async with McpClient(server) as client:
            refused = await client.call_tool("change_setting", arguments)
            assert refused.is_error and "another computer" in text(refused)
            daemon.config.server.remote_control = True
            assert not (await client.call_tool("change_setting", arguments)).is_error
    finally:
        REMOTE_CLIENT.reset(marker)


async def test_only_this_computer_can_switch_network_access(
    daemon: Daemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    rebinds: list[bool] = []
    monkeypatch.setattr(daemon, "request_rebind", lambda: rebinds.append(True))
    daemon.config.server.network = True
    async with browser(daemon, OTHER_COMPUTER) as client:
        response = await client.post("/api/v1/system/network", json={"remote_control": True})
        assert response.status_code == 403
    assert daemon.config.server.remote_control is False

    async with browser(daemon, THIS_COMPUTER, "http://127.0.0.1:8377") as client:
        state = (await client.post("/api/v1/system/network", json={"remote_control": True})).json()
        assert state["remote_control"] is True and not rebinds, "same address: no restart needed"
        state = (await client.post("/api/v1/system/network", json={"enabled": False})).json()
        assert state["enabled"] is False and state["addresses"] == [] and rebinds == [True]
    assert daemon.config.settings_file is not None
    saved = json.loads(daemon.config.settings_file.read_text())
    assert saved == {"server": {"network": False, "remote_control": False}}, (
        "switching access off also withdraws permission to change settings"
    )


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("192.168.1.20:8377", 200),
        ("[fe80::1]:8377", 200),
        ("thisbox.local:8377", 200),
        ("THISBOX:8377", 200),
        ("power.example.net", 200),
        ("attacker.example:8377", 403),
        ("", 403),
    ],
)
async def test_answers_only_to_its_own_names(
    daemon: Daemon, monkeypatch: pytest.MonkeyPatch, host: str, expected: int
) -> None:
    """A hostile page reaches a local service by pointing its own name at it."""
    monkeypatch.setattr(network, "own_names", lambda: frozenset({"thisbox", "thisbox.local"}))
    monkeypatch.setattr("solixmanager.api.security.own_names", network.own_names)
    daemon.config.server.network = True
    daemon.config.server.allowed_hosts = ["power.example.net"]
    async with browser(daemon, OTHER_COMPUTER) as client:
        response = await client.get("/api/v1/devices", headers={"Host": host})
    assert response.status_code == expected


async def test_pages_from_other_sites_cannot_call_it(daemon: Daemon) -> None:
    daemon.config.server.network = True
    daemon.config.server.remote_control = True
    path = "/api/v1/devices/c200dc/controls/display"
    async with browser(daemon, OTHER_COMPUTER) as client:
        hostile = await client.post(
            path, json={"value": "off"}, headers={"Origin": "https://evil.example"}
        )
        assert hostile.status_code == 403
        own = await client.post(path, json={"value": "off"}, headers={"Origin": LAN})
        assert own.status_code == 200


async def test_token_is_optional_and_enforced_when_set(daemon: Daemon) -> None:
    daemon.config.server.network = True
    daemon.config.server.token = "s3cret"
    async with browser(daemon, OTHER_COMPUTER) as client:
        assert (await client.get("/api/v1/devices")).status_code == 401
        allowed = await client.get("/api/v1/devices", headers={"Authorization": "Bearer s3cret"})
        assert allowed.status_code == 200


def test_network_access_needs_no_token_and_is_off_by_default() -> None:
    assert Config().server.network_enabled is False
    config = parse_config({"server": {"network": True}})
    assert config.server.bind_host == "0.0.0.0" and config.server.token is None
    fixed = parse_config({"server": {"host": "192.168.1.20"}})
    assert fixed.server.network_locked and fixed.server.bind_host == "192.168.1.20"


def test_choices_made_in_the_interface_survive_a_restart(tmp_path: Path) -> None:
    config_file = tmp_path / "config.toml"
    config_file.write_text("[server]\nport = 9000\n")
    config = load_config(config_file)
    assert config.server.network is False
    config.server.network = True
    save_settings(config)
    again = load_config(config_file)
    assert again.server.network is True and again.server.port == 9000

    (tmp_path / "settings.json").write_text('{"server": {"network": "yes", "port": 1}}')
    careful = load_config(config_file)
    assert careful.server.network is False and careful.server.port == 9000, "only known switches"


def test_network_command_records_the_choice_when_the_daemon_is_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_file = tmp_path / "config.toml"
    with socket.socket() as spare:
        spare.bind(("127.0.0.1", 0))
        config_file.write_text(f"[server]\nport = {spare.getsockname()[1]}\n")
    assert main(["--config", str(config_file), "network", "on"]) == 0
    output = capsys.readouterr().out
    assert "not running" in output and "Network access: on" in output and "not allowed" in output
    assert load_config(config_file).server.network is True
    assert main(["--config", str(config_file), "network"]) == 0
    assert "Network access: on" in capsys.readouterr().out


async def test_switching_network_access_keeps_devices_connected(tmp_path: Path) -> None:
    """The HTTP server is restarted on the new address; the rest of the daemon is not."""
    config = Config()
    config.storage.path = tmp_path / "telemetry.sqlite"
    config.devices.bluetooth = False
    config.devices.mock = 1
    config.settings_file = tmp_path / "settings.json"
    with socket.socket() as spare:
        spare.bind(("127.0.0.1", 0))
        config.server.port = spare.getsockname()[1]
    base = f"http://127.0.0.1:{config.server.port}"
    running = asyncio.create_task(run(config))

    async def get(client: httpx.AsyncClient, path: str) -> httpx.Response:
        for _ in range(100):
            with contextlib.suppress(httpx.TransportError):
                return await client.get(path)
            await asyncio.sleep(0.05)
        raise AssertionError("the daemon did not answer")

    try:
        async with httpx.AsyncClient(base_url=base) as client:
            started = (await get(client, "/api/v1/status")).json()
            assert started["network"]["enabled"] is False
            await client.post("/api/v1/system/network", json={"enabled": True})
            await asyncio.sleep(1.0)
            status = (await get(client, "/api/v1/status")).json()
            assert status["network"]["enabled"] is True
            assert status["uptime"] >= started["uptime"], "the daemon itself kept running"
            assert (await get(client, "/api/v1/devices")).json()[0]["state"] == "connected"
        address = network.primary_address()
        if address:
            async with httpx.AsyncClient(base_url=f"http://{address}:{config.server.port}") as lan:
                seen = (await get(lan, "/api/v1/status")).json()
            assert seen["client"] == {"remote": True, "can_control": False}
    finally:
        running.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await running
