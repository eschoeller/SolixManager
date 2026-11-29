"""A power station that asks for its button to be pressed before it trusts this computer."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from mcp.client.client import Client as McpClient

from solixmanager.api import create_app
from solixmanager.cli import pending_message, print_devices
from solixmanager.config import Config
from solixmanager.daemon import Daemon
from solixmanager.devices import DeviceManager, DeviceState, ble
from solixmanager.devices.ble import BleSupervisor
from solixmanager.events import EventBus
from solixmanager.mcp_server import build_server
from solixmanager.service import LocalService
from solixmanager.store import Store

from .conftest import FakeClock
from .test_ble import C200DC, advertising, make_device
from .test_mcp import payload

ADDRESS = "00:11:22:33:44:55"


class NeedsButton(C200DC):
    """Asks for a button press, like a C200 DC meeting a client for the first time."""

    button: asyncio.Event
    window = 0.05

    async def connect(self) -> bool:
        if self.advertisement is None:
            # The older handshake needs no approval.
            return await super().connect()
        self.announcement = SimpleNamespace(registration_status=9, confirmation_window=180)
        try:
            await asyncio.wait_for(type(self).button.wait(), type(self).window)
        except TimeoutError:
            return False
        self.announcement.registration_status = 0
        return await super().connect()


@pytest.fixture(autouse=True)
def fast_polling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ble, "CONFIRM_POLL_SECONDS", 0.005)
    NeedsButton.button = asyncio.Event()
    NeedsButton.window = 0.05


@pytest.fixture
def supervisor(
    store: Store, bus: EventBus, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> BleSupervisor:
    monkeypatch.setattr(ble, "device_class_from_advertisement", lambda *_: NeedsButton)
    return BleSupervisor(DeviceManager(store, bus, clock=clock, host="test-host"))


async def test_device_reports_that_it_awaits_its_button() -> None:
    NeedsButton.window = 5
    device = make_device(NeedsButton)
    states: list[str] = []
    device.set_listener(lambda changed, kind: states.append(changed.state.value))
    connecting = asyncio.create_task(device.start())
    await asyncio.sleep(0.05)
    assert device.state is DeviceState.AWAITING_CONFIRMATION
    assert device.confirmation_window == 180

    NeedsButton.button.set()  # the person presses the button
    await connecting
    assert states == ["connecting", "awaiting_confirmation", "connected"]
    await device.stop()


async def test_pending_says_press_the_button_while_the_window_is_open(
    supervisor: BleSupervisor,
) -> None:
    NeedsButton.window = 5
    supervisor._detected(*advertising())
    await asyncio.sleep(0.05)
    (entry,) = supervisor.pending()
    assert entry["phase"] == "press_button"
    assert entry["name"] == "Anker SOLIX C200 DC" and entry["confirmation_window"] == 180
    assert "address" not in entry

    NeedsButton.button.set()
    await asyncio.sleep(0.05)
    assert supervisor.pending() == [], "an approved device is no longer pending"
    assert supervisor._good_hint[ADDRESS] is True
    await supervisor.stop()
    await supervisor._manager.stop()


async def test_unapproved_device_is_asked_again_soon(supervisor: BleSupervisor) -> None:
    supervisor._detected(*advertising())
    await asyncio.sleep(0.15)
    (entry,) = supervisor.pending()
    assert entry["phase"] == "waiting_to_retry" and entry["attempts"] == 1
    assert 0 <= entry["retry_in"] <= ble.CONFIRM_RETRY_SECONDS
    assert supervisor.retry_delay(ADDRESS) == ble.CONFIRM_RETRY_SECONDS
    # Not being approved is not a reason to drop to the older handshake.
    assert supervisor._failures.get(ADDRESS, 0) == 0
    assert supervisor._use_hint(ADDRESS) is True
    await supervisor.stop()
    await supervisor._manager.stop()


async def test_prompting_backs_off_after_the_quick_attempts(supervisor: BleSupervisor) -> None:
    supervisor._unconfirmed[ADDRESS] = 5
    assert supervisor.retry_delay(ADDRESS) == ble.CONFIRM_RETRY_SECONDS
    supervisor._unconfirmed[ADDRESS] = 6
    assert supervisor.retry_delay(ADDRESS) == 60
    supervisor._unconfirmed[ADDRESS] = 8
    assert supervisor.retry_delay(ADDRESS) == 240
    supervisor._unconfirmed[ADDRESS] = 40
    assert supervisor.retry_delay(ADDRESS) == ble.MAX_RETRY_SECONDS
    assert supervisor._use_hint(ADDRESS) is True, "it keeps asking; it never connects unapproved"


async def test_older_handshake_is_used_only_when_configured(
    store: Store, bus: EventBus, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ble, "device_class_from_advertisement", lambda *_: NeedsButton)
    manager = DeviceManager(store, bus, clock=clock, host="test-host")
    supervisor = BleSupervisor(manager, confirm_attempts=2, legacy_fallback=True)
    for _ in range(2):
        supervisor.retry_now()
        supervisor._detected(*advertising())
        await asyncio.sleep(0.15)
        assert supervisor._devices[ADDRESS].state is DeviceState.OFFLINE

    supervisor._attempted.clear()
    supervisor._detected(*advertising())
    await asyncio.sleep(0.1)
    device = supervisor._devices[ADDRESS]
    assert device.used_hint is False and device.state is DeviceState.CONNECTED
    await supervisor.stop()
    await manager.stop()


async def test_try_again_and_button_wake_skip_the_wait(supervisor: BleSupervisor) -> None:
    supervisor._detected(*advertising())
    await asyncio.sleep(0.15)
    first = supervisor._devices[ADDRESS]

    supervisor._detected(*advertising())  # inside the wait: nothing happens
    await asyncio.sleep(0.02)
    assert supervisor._devices[ADDRESS] is first

    supervisor.retry_now()
    supervisor._detected(*advertising())
    await asyncio.sleep(0.15)
    second = supervisor._devices[ADDRESS]
    assert second is not first

    # Silent for a while, then advertising again: someone pressed the button.
    supervisor._heard[ADDRESS] = time.monotonic() - 2 * ble.REAPPEARED_SECONDS
    supervisor._detected(*advertising())
    await asyncio.sleep(0.15)
    assert supervisor._devices[ADDRESS] is not second
    await supervisor.stop()
    await supervisor._manager.stop()


WAITING = {
    "name": "Anker SOLIX C200 DC",
    "model": "C200DC",
    "device": None,
    "phase": "press_button",
    "retry_in": None,
    "confirmation_window": 180,
    "attempts": 0,
}


def daemon_with_pending(tmp_path: Path, clock: FakeClock, calls: list[str]) -> Daemon:
    config = Config()
    config.storage.path = tmp_path / "telemetry.sqlite"
    config.devices.bluetooth = False
    daemon = Daemon(config, clock=clock)
    daemon._supervisor = SimpleNamespace(
        pending=lambda: [WAITING], retry_now=lambda: calls.append("retry")
    )
    return daemon


async def test_api_lists_pending_devices_and_retries(tmp_path: Path, clock: FakeClock) -> None:
    calls: list[str] = []
    daemon = daemon_with_pending(tmp_path, clock, calls)
    transport = httpx.ASGITransport(app=create_app(daemon, manage_daemon=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8377") as client:
        assert (await client.get("/api/v1/pending")).json() == [WAITING]
        assert (await client.post("/api/v1/pending/retry")).json() == {"retrying": True}
    assert calls == ["retry"]
    daemon.store.close()


async def test_no_bluetooth_means_nothing_pending(tmp_path: Path, clock: FakeClock) -> None:
    config = Config()
    config.storage.path = tmp_path / "telemetry.sqlite"
    config.devices.bluetooth = False
    daemon = Daemon(config, clock=clock)
    assert daemon.pending() == []
    daemon.retry_pending()
    daemon.store.close()


async def test_agents_are_told_about_pending_devices(tmp_path: Path, clock: FakeClock) -> None:
    daemon = daemon_with_pending(tmp_path, clock, [])
    async with McpClient(build_server(LocalService(daemon))) as client:
        listing = payload(await client.call_tool("list_devices", {}))
    assert listing["devices"] == [] and listing["pending"][0]["phase"] == "press_button"
    daemon.store.close()


def test_command_line_tells_the_user_what_to_do(capsys: pytest.CaptureFixture[str]) -> None:
    assert "press its Bluetooth (IoT) button once now" in pending_message(WAITING)
    later: dict[str, Any] = {**WAITING, "phase": "waiting_to_retry", "retry_in": 42}
    assert "asked again in 42 s" in pending_message(later)
    assert "connecting" in pending_message({**WAITING, "phase": "connecting"})

    print_devices([], [WAITING])
    output = capsys.readouterr().out
    assert "waiting for approval" in output and "No devices yet" not in output
