from __future__ import annotations

import pytest

from solixmanager.devices import ControlError, DeviceManager, DeviceState
from solixmanager.devices.manager import describe
from solixmanager.devices.mock import MockDevice
from solixmanager.events import EventBus
from solixmanager.store import Store

from .conftest import FakeClock


@pytest.fixture
def manager(store: Store, bus: EventBus, clock: FakeClock) -> DeviceManager:
    return DeviceManager(store, bus, clock=clock, host="test-host")


def connected(device: MockDevice) -> MockDevice:
    device._set_state(DeviceState.CONNECTED)
    return device


async def add(manager: DeviceManager, clock: FakeClock, index: int = 1) -> MockDevice:
    device = MockDevice(index, interval=3600, clock=clock)
    await manager.add(device)
    await device.stop()  # drive the simulation by hand instead of on a timer
    return connected(device)


async def test_mock_device_is_registered_and_stored(
    manager: DeviceManager, store: Store, clock: FakeClock
) -> None:
    device = await add(manager, clock)
    device.tick()
    view = manager.view("c200dc")
    assert view is not None
    assert view.state is DeviceState.CONNECTED
    assert view.telemetry["battery_capacity"] == 192
    assert store.row_counts()["samples_raw"] > 10
    await manager.stop()


async def test_only_gauges_become_samples(
    manager: DeviceManager, store: Store, clock: FakeClock
) -> None:
    device = await add(manager, clock)
    device.tick()
    record = store.device("c200dc")
    assert record is not None
    history = store.history(
        record.id, ["power_out", "charging_status", "is_display_on"], 0, clock() + 1
    )
    assert len(history["power_out"]) == 1
    assert history["charging_status"] == [] and history["is_display_on"] == []
    await manager.stop()


async def test_two_devices_get_distinct_slugs(manager: DeviceManager, clock: FakeClock) -> None:
    await add(manager, clock, 1)
    await add(manager, clock, 2)
    assert [view.slug for view in manager.views()] == ["c200dc", "c200dc-2"]
    await manager.stop()


async def test_control_changes_setting_and_records_events(
    manager: DeviceManager, store: Store, clock: FakeClock
) -> None:
    device = await add(manager, clock)
    device.tick()
    await manager.control("c200dc", "display_mode", "HIGH")
    view = manager.view("c200dc")
    assert view is not None and view.telemetry["display_mode"] == "HIGH"
    kinds = {(e["kind"], e["key"], e["new"]) for e in store.events()}
    assert ("command", "display_mode", "HIGH") in kinds
    assert ("state", "display_mode", "HIGH") in kinds
    await manager.stop()


async def test_control_rejects_bad_requests(manager: DeviceManager, clock: FakeClock) -> None:
    device = await add(manager, clock)
    device.tick()
    with pytest.raises(ControlError, match="choose one of"):
        await manager.control("c200dc", "display_mode", "BLINDING")
    with pytest.raises(ControlError, match="no setting"):
        await manager.control("c200dc", "self_destruct", "on")
    with pytest.raises(ControlError, match="not connected"):
        await manager.control("missing", "display", "on")
    await manager.stop()


async def test_control_needs_a_connected_device(manager: DeviceManager, clock: FakeClock) -> None:
    device = await add(manager, clock)
    device.tick()
    device._set_state(DeviceState.OFFLINE)
    with pytest.raises(ControlError, match="not connected"):
        await manager.control("c200dc", "display", "off")
    await manager.stop()


async def test_updates_are_published(
    manager: DeviceManager, bus: EventBus, clock: FakeClock
) -> None:
    with bus.subscribe() as queue:
        device = await add(manager, clock)
        device.tick()
        events = [queue.get_nowait() for _ in range(queue.qsize())]
    assert {"type": "state", "device": "c200dc", "state": "connected"} in events
    telemetry = [e for e in events if e["type"] == "telemetry"]
    assert telemetry and telemetry[0]["device"] == "c200dc"
    await manager.stop()


async def test_updates_say_which_option_each_setting_is_on(
    manager: DeviceManager, bus: EventBus, clock: FakeClock
) -> None:
    """A device may report a new setting seconds after accepting it; clients follow these."""
    device = await add(manager, clock)
    with bus.subscribe() as queue:
        device.telemetry["is_display_on"] = False
        device.telemetry["display_mode"] = "HIGH"
        device._notify("telemetry")
        (event,) = [
            e
            for e in (queue.get_nowait() for _ in range(queue.qsize()))
            if e["type"] == "telemetry"
        ]
    assert event["controls"]["display"] == "off"
    assert event["controls"]["display_mode"] == "HIGH"
    await manager.stop()


async def test_known_device_is_listed_offline_after_restart(
    store: Store, bus: EventBus, clock: FakeClock
) -> None:
    first = DeviceManager(store, bus, clock=clock, host="test-host")
    device = MockDevice(1, interval=3600, clock=clock)
    await first.add(device)
    connected(device).tick()
    await first.stop()

    second = DeviceManager(store, bus, clock=clock, host="test-host")
    views = second.views()
    assert len(views) == 1
    assert views[0].state is DeviceState.OFFLINE
    assert views[0].telemetry["battery_capacity"] == 192, "last snapshot is remembered"


async def test_describe_lists_controls_with_current_value(
    manager: DeviceManager, clock: FakeClock
) -> None:
    device = await add(manager, clock)
    device.tick()
    view = manager.view("c200dc")
    assert view is not None
    description = describe(view)
    assert description["described"] is True
    controls = {c["name"]: c for c in description["controls"]}  # type: ignore[attr-defined]
    assert controls["display"]["value"] == "on"
    assert controls["display_timeout"]["value"] == "S30"
    metrics = {m["key"]: m for m in description["metrics"]}  # type: ignore[attr-defined]
    assert metrics["power_out"]["unit"] == "W"
    await manager.stop()


async def test_mock_battery_follows_power(clock: FakeClock) -> None:
    device = MockDevice(1, interval=10, clock=clock, seed=3)
    levels = []
    for _ in range(2000):
        clock.advance(10)
        device.tick()
        levels.append(device.telemetry["battery_percentage"])
    assert all(isinstance(level, int) and 0 <= level <= 100 for level in levels)
    assert len(set(levels)) > 3, "the simulated battery level moves"
