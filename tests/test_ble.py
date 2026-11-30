"""The Bluetooth backend, exercised against a fake SolixBLE device class."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import SolixBLE.states
from SolixBLE.states import DisplayTimeout, LightStatus

from solixmanager.devices import ControlError, DeviceManager, DeviceState, ble
from solixmanager.devices.ble import (
    BleDevice,
    BleSupervisor,
    is_solix,
    normalise,
    read_properties,
)
from solixmanager.events import EventBus
from solixmanager.store import Store

from .conftest import FakeClock

# Display brightness has its own type in newer versions of the library.
BRIGHTNESS: Any = getattr(SolixBLE.states, "DisplayBrightness", LightStatus)


class C200DC:
    """Stands in for SolixBLE.C200DC; the name selects the descriptor."""

    connect_result = True

    def __init__(self, ble_device: Any, advertisement: Any) -> None:
        self.advertisement = advertisement
        self.callbacks: list[Any] = []
        self.negotiated = False
        self.available = False
        self.calls: list[tuple[str, Any]] = []
        self.last_update: datetime | None = None
        self.packets = 0

    def add_callback(self, callback: Any) -> None:
        self.callbacks.append(callback)

    async def connect(self) -> bool:
        self.negotiated = self.connect_result
        return self.connect_result

    async def disconnect(self) -> None:
        self.negotiated = False

    def receive_packet(self, changed: bool = True) -> None:
        """A telemetry packet arrives; SolixBLE only calls back if it changed anything."""
        self.available = True
        self.packets += 1
        self.last_update = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=self.packets)
        if changed:
            for callback in self.callbacks:
                callback()

    def push_telemetry(self) -> None:
        self.receive_packet()

    @property
    def battery_percentage(self) -> int:
        return 87

    @property
    def display_mode(self) -> LightStatus:
        return LightStatus.LOW

    @property
    def serial_number(self) -> str:
        return "TESTSERIAL000001"

    @property
    def broken(self) -> int:
        raise KeyError("f7")

    async def turn_display_off(self) -> None:
        self.calls.append(("turn_display_off", None))

    async def set_display_mode(self, mode: LightStatus) -> None:
        self.calls.append(("set_display_mode", mode))

    async def set_display_timeout(self, timeout: DisplayTimeout) -> None:
        raise ValueError("device said no")


def make_device(device_class: type[Any] = C200DC) -> BleDevice:
    ble_device = SimpleNamespace(address="00:11:22:33:44:55", name="Anker SOLIX C200 DC")
    advertisement = SimpleNamespace(local_name="Anker SOLIX C200 DC")
    return BleDevice(ble_device, advertisement, device_class)  # type: ignore[arg-type]


def test_normalise() -> None:
    assert normalise(LightStatus.HIGH) == "HIGH"
    assert normalise(True) is True
    assert normalise(3.5) == 3.5
    assert normalise(None) is None
    assert normalise(datetime(2026, 1, 2, tzinfo=UTC)) == "2026-01-02T00:00:00+00:00"


def test_read_properties_skips_failures_and_base_properties() -> None:
    values = read_properties(C200DC(None, None))
    assert values == {
        "battery_percentage": 87,
        "display_mode": "LOW",
        "serial_number": "TESTSERIAL000001",
    }


@pytest.mark.parametrize(
    ("name", "manufacturer", "services", "expected"),
    [
        ("Anker SOLIX C200 DC", {0xFFFF: b""}, [], True),
        ("A2345_1A2B", {0xFFFF: b""}, [], True),
        ("Some Headphones", {0xFFFF: b""}, [], False),
        ("Anker SOLIX C200 DC", {}, [], False),
    ],
)
def test_is_solix(
    name: str, manufacturer: dict[int, bytes], services: list[str], expected: bool
) -> None:
    advertisement = SimpleNamespace(manufacturer_data=manufacturer, service_uuids=services)
    assert is_solix(name, advertisement) is expected  # type: ignore[arg-type]


async def test_connect_then_telemetry_registers_by_serial(
    store: Store, bus: EventBus, clock: FakeClock
) -> None:
    manager = DeviceManager(store, bus, clock=clock, host="test-host")
    device = make_device()
    await manager.add(device)
    assert device.state is DeviceState.CONNECTED
    assert manager.pending == 1 and manager.views() == []

    device._device.push_telemetry()
    views = manager.views()
    assert [v.slug for v in views] == ["c200dc"]
    assert views[0].serial == "TESTSERIAL000001"
    assert manager.pending == 0
    known = store.device_for_address("test-host", "00:11:22:33:44:55")
    assert known is not None and known.slug == "c200dc"
    await manager.stop()


async def test_known_address_is_recognised_before_telemetry(
    store: Store, bus: EventBus, clock: FakeClock
) -> None:
    manager = DeviceManager(store, bus, clock=clock, host="test-host")
    first = make_device()
    await manager.add(first)
    first._device.push_telemetry()
    await manager.remove(first)

    again = make_device()
    await manager.add(again)
    view = manager.view("c200dc")
    assert again.slug == "c200dc"
    assert view is not None and view.state is DeviceState.CONNECTED
    await manager.stop()


async def test_failed_connect_leaves_device_offline(
    store: Store, bus: EventBus, clock: FakeClock
) -> None:
    class Unreachable(C200DC):
        connect_result = False

    manager = DeviceManager(store, bus, clock=clock, host="test-host")
    device = make_device(Unreachable)
    await manager.add(device)
    assert device.state is DeviceState.OFFLINE
    await manager.stop()


async def test_lost_connection_goes_offline() -> None:
    device = make_device()
    await device.start()
    device._device.negotiated = False
    device._device.callbacks[0]()
    assert device.state is DeviceState.OFFLINE


async def test_controls_call_the_right_solixble_methods() -> None:
    device = make_device()
    await device.start()
    await device.control("display", "off")
    await device.control("display_mode", "HIGH")
    assert device._device.calls == [
        ("turn_display_off", None),
        ("set_display_mode", BRIGHTNESS.HIGH),
    ]


async def test_control_failure_is_reported() -> None:
    device = make_device()
    await device.start()
    with pytest.raises(ControlError, match="device said no"):
        await device.control("display_timeout", "S60")


async def test_unchanged_packets_are_still_recorded(
    store: Store, bus: EventBus, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ble, "POLL_SECONDS", 0.01)
    manager = DeviceManager(store, bus, clock=clock, host="test-host")
    device = make_device()
    await manager.add(device)
    device._device.receive_packet()
    first = device.last_update
    # A steady load: packets keep arriving but SolixBLE stays silent.
    for _ in range(3):
        device._device.receive_packet(changed=False)
        await asyncio.sleep(0.05)
    assert device.last_update is not None and first is not None
    assert device.last_update == first + 3
    record = store.device("c200dc")
    assert record is not None
    clock.now = first + 60  # the store judges tiers by its own clock
    points = store.history(record.id, ["battery_percentage"], first - 1, first + 10, step=1)
    assert len(points["battery_percentage"]) == 4, "one stored sample per packet"

    # No new packet, nothing new stored.
    await asyncio.sleep(0.05)
    assert device.last_update == first + 3
    await manager.stop()


async def test_link_lost_during_setup_does_not_stay_connecting() -> None:
    class DropsDuringSetup(C200DC):
        async def connect(self) -> bool:
            self.negotiated = False  # SolixBLE reports success but the link is gone
            return True

    device = make_device(DropsDuringSetup)
    await device.start()
    assert device.state is DeviceState.OFFLINE
    await device.stop()


async def test_connect_that_never_finishes_is_abandoned(monkeypatch: pytest.MonkeyPatch) -> None:
    class Hangs(C200DC):
        async def connect(self) -> bool:
            await asyncio.sleep(3600)
            return True

    monkeypatch.setattr(ble, "CONNECT_TIMEOUT", 0.05)
    device = make_device(Hangs)
    await device.start()
    assert device.state is DeviceState.OFFLINE


async def test_supervisor_makes_one_attempt_per_address_at_a_time(
    store: Store, bus: EventBus, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = 0
    release = asyncio.Event()

    class Slow(C200DC):
        async def connect(self) -> bool:
            nonlocal attempts
            attempts += 1
            await release.wait()
            return await super().connect()

    monkeypatch.setattr(ble, "device_class_from_advertisement", lambda *_: Slow)
    manager = DeviceManager(store, bus, clock=clock, host="test-host")
    supervisor = BleSupervisor(manager, retry_after=0)
    ble_device = SimpleNamespace(address="00:11:22:33:44:55", name="Anker SOLIX C200 DC")
    advertisement = SimpleNamespace(
        local_name="Anker SOLIX C200 DC", manufacturer_data={0xFFFF: b""}, service_uuids=[]
    )
    for _ in range(3):
        supervisor._detected(ble_device, advertisement)  # type: ignore[arg-type]
        await asyncio.sleep(0.01)
    assert attempts == 1, "repeated advertisements do not start overlapping attempts"

    release.set()
    await asyncio.sleep(0.05)
    assert supervisor._busy == set()
    supervisor._detected(ble_device, advertisement)  # type: ignore[arg-type]
    await asyncio.sleep(0.01)
    assert attempts == 1, "a connected device is left alone"
    await supervisor.stop()
    await manager.stop()


def advertising() -> tuple[Any, Any]:
    ble_device = SimpleNamespace(address="00:11:22:33:44:55", name="Anker SOLIX C200 DC")
    advertisement = SimpleNamespace(
        local_name="Anker SOLIX C200 DC", manufacturer_data={0xFFFF: b""}, service_uuids=[]
    )
    return ble_device, advertisement


async def test_failed_attempt_is_retried_without_the_protocol_hint(
    store: Store, bus: EventBus, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    class MisleadingCapability(C200DC):
        """Like the real C200 DC: advertises a capability it does not honour."""

        async def connect(self) -> bool:
            if self.advertisement is not None:
                return False
            return await super().connect()

    monkeypatch.setattr(ble, "device_class_from_advertisement", lambda *_: MisleadingCapability)
    manager = DeviceManager(store, bus, clock=clock, host="test-host")
    supervisor = BleSupervisor(manager, retry_after=0)
    ble_device, advertisement = advertising()

    supervisor._detected(ble_device, advertisement)
    await asyncio.sleep(0.02)
    first = supervisor._devices["00:11:22:33:44:55"]
    assert first.used_hint is True and first.state is DeviceState.OFFLINE

    supervisor._detected(ble_device, advertisement)
    await asyncio.sleep(0.02)
    second = supervisor._devices["00:11:22:33:44:55"]
    assert second.used_hint is False and second.state is DeviceState.CONNECTED
    assert supervisor._failures["00:11:22:33:44:55"] == 0

    # After a later drop the mode that worked is tried first.
    second._set_state(DeviceState.OFFLINE)
    supervisor._detected(ble_device, advertisement)
    await asyncio.sleep(0.02)
    third = supervisor._devices["00:11:22:33:44:55"]
    assert third.used_hint is False and third.state is DeviceState.CONNECTED
    await supervisor.stop()
    await manager.stop()


async def test_repeated_failures_back_off(
    store: Store, bus: EventBus, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = 0

    class Unreachable(C200DC):
        async def connect(self) -> bool:
            nonlocal attempts
            attempts += 1
            return False

    monkeypatch.setattr(ble, "device_class_from_advertisement", lambda *_: Unreachable)
    manager = DeviceManager(store, bus, clock=clock, host="test-host")
    supervisor = BleSupervisor(manager, retry_after=30)
    ble_device, advertisement = advertising()
    address = ble_device.address

    assert supervisor.retry_delay(address) == 30
    supervisor._detected(ble_device, advertisement)
    await asyncio.sleep(0.02)
    assert attempts == 1 and supervisor.retry_delay(address) == 60

    # Advertisements keep arriving, but nothing is attempted inside the delay.
    for _ in range(5):
        supervisor._detected(ble_device, advertisement)
    await asyncio.sleep(0.02)
    assert attempts == 1

    supervisor._failures[address] = 20
    assert supervisor.retry_delay(address) == ble.MAX_RETRY_SECONDS
    await supervisor.stop()
    await manager.stop()


async def test_settings_added_by_a_newer_library_reach_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """Device timeout and temperature unit, and brightness under its newer type name."""
    from enum import Enum

    import SolixBLE.states as states

    class DeviceTimeout(Enum):
        M60 = 60

    class DisplayBrightness(Enum):
        HIGH = 3

    monkeypatch.setattr(states, "DeviceTimeout", DeviceTimeout, raising=False)
    monkeypatch.setattr(states, "DisplayBrightness", DisplayBrightness, raising=False)
    device = make_device()
    calls: list[tuple[str, object]] = []

    async def record(value: object) -> None:
        calls.append(("set_device_timeout", value))

    device._device.set_device_timeout = record
    await device.control("device_timeout", "M60")
    await device.control("display_mode", "HIGH")
    assert calls == [("set_device_timeout", DeviceTimeout.M60)]
    assert device._device.calls[-1] == ("set_display_mode", DisplayBrightness.HIGH)


async def test_a_setting_the_library_lacks_is_refused_clearly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import SolixBLE.states as states

    monkeypatch.delattr(states, "DeviceTimeout", raising=False)
    device = make_device()
    with pytest.raises(ControlError, match="too old"):
        await device.control("device_timeout", "M60")


async def test_a_silent_connection_is_shown_as_stale_until_it_reports_again(
    store: Store, bus: EventBus, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Out of range, Bluetooth can keep a dead connection open for minutes."""
    monkeypatch.setattr(ble, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(ble, "STALE_SECONDS", 0.08)
    manager = DeviceManager(store, bus, clock=clock, host="test-host")
    device = make_device()
    await manager.add(device)
    device._device.receive_packet()
    assert device.state is DeviceState.CONNECTED

    await asyncio.sleep(0.04)
    assert device.state is DeviceState.CONNECTED, "a short pause is normal"
    await asyncio.sleep(0.15)
    assert device.state.value == "stale"
    with pytest.raises(ControlError, match="not connected"):
        await manager.control("c200dc", "display", "off")

    device._device.receive_packet(changed=False)
    await asyncio.sleep(0.05)
    assert device.state.value == "connected", "back as soon as a reading arrives"
    await manager.stop()


async def test_stale_is_noticed_even_after_the_session_is_gone(
    store: Store, bus: EventBus, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seen on hardware: a power station switched itself off and stayed "connected"."""
    monkeypatch.setattr(ble, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(ble, "STALE_SECONDS", 0.08)
    manager = DeviceManager(store, bus, clock=clock, host="test-host")
    device = make_device()
    await manager.add(device)
    device._device.receive_packet()
    device._device.negotiated = False  # the library has lost its session, silently
    await asyncio.sleep(0.2)
    assert device.state.value == "stale"
    await manager.stop()
