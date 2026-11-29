from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from mcp.client.client import Client as McpClient
from mcp.client.stdio import StdioServerParameters
from mcp.types import TextContent

from solixmanager import insights
from solixmanager.api import create_app
from solixmanager.client import Client, DaemonError
from solixmanager.config import Config
from solixmanager.daemon import Daemon
from solixmanager.devices import DeviceState
from solixmanager.devices.mock import MockDevice
from solixmanager.mcp_server import build_server
from solixmanager.service import LocalService, RemoteService, ServiceError

from .conftest import FakeClock


def payload(result: Any) -> Any:
    assert not result.is_error, result.content
    return json.loads(text(result))


def text(result: Any) -> str:
    (content,) = result.content
    assert isinstance(content, TextContent)
    return content.text


@pytest.fixture
async def daemon(tmp_path: Path, clock: FakeClock) -> AsyncIterator[Daemon]:
    config = Config()
    config.storage.path = tmp_path / "telemetry.sqlite"
    config.devices.bluetooth = False
    daemon = Daemon(config, clock=clock)
    device = MockDevice(1, interval=3600, clock=clock, seed=7)
    await daemon.manager.add(device)
    await device.stop()
    device._set_state(DeviceState.CONNECTED)
    for _ in range(360):
        clock.advance(10)
        device.tick()
    yield daemon
    await daemon.manager.stop()
    daemon.store.close()


async def test_read_only_tools_by_default(daemon: Daemon) -> None:
    server = build_server(LocalService(daemon))
    names = {tool.name for tool in await server.list_tools()}
    assert names == {
        "list_devices",
        "get_status",
        "query_history",
        "get_summary",
        "estimate_runtime",
        "list_events",
    }
    assert all(tool.description for tool in await server.list_tools())


async def test_tools_answer_from_the_daemon(daemon: Daemon) -> None:
    async with McpClient(build_server(LocalService(daemon))) as client:
        devices = payload(await client.call_tool("list_devices", {}))["devices"]
        assert devices[0]["id"] == "c200dc"

        status = payload(await client.call_tool("get_status", {"device": "c200dc"}))
        assert {m["key"] for m in status["metrics"]} >= {"power_out", "battery_percentage"}

        history = payload(
            await client.call_tool(
                "query_history",
                {"device": "c200dc", "metrics": ["power_out"], "period": "1h", "points": 12},
            )
        )
        assert 10 <= len(history["series"]["power_out"]) <= 13

        summary = payload(
            await client.call_tool("get_summary", {"device": "c200dc", "period": "1h"})
        )
        assert summary["energy_out_wh"] >= 0

        events = payload(await client.call_tool("list_events", {"limit": 5}))["events"]
        assert isinstance(events, list)


async def test_estimate_runtime_answers_can_i_run_this(daemon: Daemon) -> None:
    async with McpClient(build_server(LocalService(daemon))) as client:
        idle = payload(await client.call_tool("estimate_runtime", {"device": "c200dc"}))
        stored = idle["stored_energy_wh"]
        assert idle["available"] is True and 0 <= stored <= 192

        small = payload(
            await client.call_tool(
                "estimate_runtime", {"device": "c200dc", "load_watts": 1, "hours": 1}
            )
        )
        assert small["can_sustain"] is True and small["energy_needed_wh"] == 1

        huge = payload(
            await client.call_tool(
                "estimate_runtime", {"device": "c200dc", "load_watts": 5000, "hours": 10}
            )
        )
        assert huge["can_sustain"] is False
        assert huge["ending_battery_percentage"] == 0
        expected = stored / (5000 - huge["recent_power_in_w"])
        assert huge["hours_until_empty"] == pytest.approx(expected, abs=0.006)


async def test_estimate_arithmetic(daemon: Daemon, clock: FakeClock) -> None:
    service = LocalService(daemon)
    view = daemon.manager.view("c200dc")
    assert view is not None
    # Pin the readings: half of a 192 Wh battery, nothing coming in. The
    # device's own capacity reading is deliberately absurd: it must be ignored.
    live = daemon.manager._by_slug["c200dc"]
    live.telemetry = {**live.telemetry, "battery_percentage": 50, "battery_capacity": 65535}
    clock.advance(3600)  # no recent history, so current readings are used
    live.telemetry["power_in"] = 0
    result = await service.estimate("c200dc", load_watts=24, hours=2)
    assert result["battery_capacity_wh"] == 192
    assert result["stored_energy_wh"] == 96
    assert result["hours_until_empty"] == 4
    assert result["can_sustain"] is True
    assert result["ending_battery_percentage"] == 25


async def test_estimate_needs_a_known_capacity(daemon: Daemon) -> None:
    live = daemon.manager._by_slug["c200dc"]
    view = daemon.manager.view("c200dc")
    record = daemon.manager.record("c200dc")
    assert view is not None and record is not None
    view.model = "Generic"
    result = insights.estimate(daemon.store, record, view, daemon.now())
    assert result["available"] is False and "Generic" in result["reason"]
    assert live.model == "C200DC"


async def test_estimate_rejects_nonsense(daemon: Daemon) -> None:
    service = LocalService(daemon)
    for load in (-5, float("nan"), float("inf")):
        with pytest.raises(ServiceError, match="load_watts"):
            await service.estimate("c200dc", load_watts=load)
    for hours in (0, float("nan"), float("inf")):
        with pytest.raises(ServiceError, match="hours"):
            await service.estimate("c200dc", hours=hours)
    with pytest.raises(ServiceError, match="limit"):
        await service.events(limit=0)
    with pytest.raises(ServiceError, match="points"):
        await service.history("c200dc", ["power_out"], points=0)
    with pytest.raises(ServiceError, match="No device"):
        await service.estimate("nope")


async def test_errors_reach_the_agent_as_tool_errors(daemon: Daemon) -> None:
    async with McpClient(build_server(LocalService(daemon))) as client:
        result = await client.call_tool("get_status", {"device": "nope"})
        assert result.is_error and "No device with id 'nope'" in text(result)


async def test_control_tool_only_when_enabled(daemon: Daemon) -> None:
    async with McpClient(build_server(LocalService(daemon), allow_control=True)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert "change_setting" in names
        payload(
            await client.call_tool(
                "change_setting", {"device": "c200dc", "setting": "display", "value": "off"}
            )
        )
    view = daemon.manager.view("c200dc")
    assert view is not None and view.telemetry["is_display_on"] is False


@pytest.fixture
async def served(tmp_path: Path) -> AsyncIterator[Config]:
    config = Config()
    config.storage.path = tmp_path / "telemetry.sqlite"
    config.devices.bluetooth = False
    config.devices.mock = 1
    config.devices.mock_interval = 0.05
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(Daemon(config)),
            host="127.0.0.1",
            port=0,
            log_config=None,
            timeout_graceful_shutdown=1,
        )
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    config.server.port = server.servers[0].sockets[0].getsockname()[1]
    await asyncio.sleep(0.7)
    yield config
    server.should_exit = True
    await task


async def test_mcp_over_http(served: Config) -> None:
    async with McpClient(f"http://127.0.0.1:{served.server.port}/mcp") as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert "estimate_runtime" in names and "change_setting" not in names
        devices = payload(await client.call_tool("list_devices", {}))["devices"]
        assert devices[0]["state"] == "connected"


async def test_remote_service_matches_local(served: Config) -> None:
    remote = RemoteService(Client(served))
    assert (await remote.devices())[0]["id"] == "c200dc"
    assert (await remote.device("c200dc"))["described"] is True
    history = await remote.history("c200dc", ["power_out"], span="1m", points=5)
    assert "power_out" in history["series"]
    assert (await remote.summary("c200dc", span="1h"))["device"] == "c200dc"
    assert (await remote.estimate("c200dc", load_watts=10, hours=1))["available"] is True
    assert isinstance(await remote.events(limit=3), list)
    assert (await remote.control("c200dc", "display", "off"))["value"] == "off"
    with pytest.raises(ServiceError) as caught:
        await remote.device("nope")
    assert caught.value.status == 404


async def test_stdio_bridge_relays_to_the_daemon(served: Config, tmp_path: Path) -> None:
    config_file = tmp_path / "config.toml"
    config_file.write_text(f"[server]\nport = {served.server.port}\n")
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "solixmanager", "--config", str(config_file), "mcp"],
    )
    async with McpClient(parameters) as client:
        devices = payload(await client.call_tool("list_devices", {}))["devices"]
        assert devices[0]["id"] == "c200dc"


async def test_misspelt_arguments_are_refused_not_ignored(daemon: Daemon) -> None:
    async with McpClient(build_server(LocalService(daemon))) as client:
        wrong = await client.call_tool("get_summary", {"device": "c200dc", "range": "1h"})
        assert wrong.is_error
        assert "no argument 'range'" in text(wrong) and "device, period" in text(wrong)
        wrong = await client.call_tool("list_devices", {"verbose": True})
        assert wrong.is_error and "Its arguments are: none" in text(wrong)
        right = payload(await client.call_tool("get_summary", {"device": "c200dc", "period": "1h"}))
        assert right["end"] - right["start"] == 3600


async def test_bridge_works_with_a_daemon_that_has_no_pending_list(
    served: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = Client(served)
    request = client.request

    def older_daemon(method: str, path: str, body: Any = None) -> Any:
        if path == "/api/v1/pending":
            raise DaemonError(404, "Not Found")
        return request(method, path, body)

    monkeypatch.setattr(client, "request", older_daemon)
    assert client.pending() == []
    async with McpClient(build_server(RemoteService(client))) as mcp_client:
        listing = payload(await mcp_client.call_tool("list_devices", {}))
    assert listing["devices"][0]["id"] == "c200dc" and listing["pending"] == []
