"""The daemon served over a real socket, as the command line and browsers use it."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import uvicorn

from solixmanager.api import create_app
from solixmanager.api.timeparse import parse_span, parse_time, resolve_period
from solixmanager.cli import main
from solixmanager.client import Client, DaemonUnavailable
from solixmanager.config import Config
from solixmanager.daemon import Daemon


@pytest.fixture
async def served(tmp_path: Path) -> AsyncIterator[Config]:
    config = Config()
    config.storage.path = tmp_path / "telemetry.sqlite"
    config.devices.bluetooth = False
    config.devices.mock = 1
    config.devices.mock_interval = 0.05
    config.server.port = 0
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
    await asyncio.sleep(0.7)  # the simulated device connects and reports
    yield config
    server.should_exit = True
    await task


async def test_client_reads_devices(served: Config) -> None:
    devices = await asyncio.to_thread(Client(served).get, "/api/v1/devices")
    assert devices[0]["id"] == "c200dc" and devices[0]["state"] == "connected"


async def test_client_reports_api_errors(served: Config) -> None:
    client = Client(served)
    with pytest.raises(DaemonUnavailable, match="choose one of"):
        await asyncio.to_thread(
            client.post, "/api/v1/devices/c200dc/controls/display", {"value": "sideways"}
        )


async def test_stream_delivers_live_updates(served: Config) -> None:
    url = f"http://127.0.0.1:{served.server.port}/api/v1/stream"
    kinds = []
    async with httpx.AsyncClient() as client, client.stream("GET", url) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                kinds.append(line[7:])
            if line.startswith("data: ") and kinds[-1] == "telemetry":
                assert json.loads(line[6:])["telemetry"]["battery_capacity"] == 230
                break
    assert kinds[0] == "device" and "telemetry" in kinds


async def test_cli_commands_against_running_daemon(
    served: Config, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_file = tmp_path / "config.toml"
    config_file.write_text(f"[server]\nport = {served.server.port}\n")
    prefix = ["--config", str(config_file)]

    assert await asyncio.to_thread(main, [*prefix, "devices"]) == 0
    assert "c200dc" in capsys.readouterr().out
    assert await asyncio.to_thread(main, [*prefix, "status"]) == 0
    assert "Simulated devices: 1" in capsys.readouterr().out
    assert await asyncio.to_thread(main, [*prefix, "set", "c200dc", "display_mode", "LOW"]) == 0
    assert "display_mode set to LOW" in capsys.readouterr().out
    assert await asyncio.to_thread(main, [*prefix, "set", "c200dc", "display_mode", "X"]) == 1
    assert "choose one of" in capsys.readouterr().err


def test_cli_explains_when_daemon_is_not_running(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_file = tmp_path / "config.toml"
    config_file.write_text("[server]\nport = 1\n")
    assert main(["--config", str(config_file), "devices"]) == 1
    assert "Is 'solixmanager run' running?" in capsys.readouterr().err


def test_time_parsing() -> None:
    assert parse_span("90s") == 90 and parse_span("6h") == 21600 and parse_span("2w") == 1209600
    assert parse_time("1700000000") == 1700000000
    assert parse_time("2026-01-02T00:00:00+00:00") == 1767312000
    assert resolve_period(1000, "10m", None, None) == (400, 1000)
    assert resolve_period(1000, None, "100", "200") == (100, 200)
    assert resolve_period(100000, None, None, None) == (100000 - 21600, 100000)
    for bad in ("", "h", "0h", "-5m", "5 years"):
        with pytest.raises(ValueError):
            parse_span(bad)
    with pytest.raises(ValueError, match="before its end"):
        resolve_period(1000, None, "2000", None)
