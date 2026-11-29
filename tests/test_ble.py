"""The Bluetooth backend, exercised against a fake SolixBLE device class."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from SolixBLE.states import DisplayTimeout, LightStatus

from solixmanager.devices import ControlError, DeviceManager, DeviceState
from solixmanager.devices.ble import BleDevice, is_solix, normalise, read_properties
from solixmanager.events import EventBus
from solixmanager.store import Store

from .conftest import FakeClock


class C200DC:
    """Stands in for SolixBLE.C200DC; the name selects the descriptor."""

    connect_result = True

    def __init__(self, ble_device: Any, advertisement: Any) -> None:
        self.callbacks: list[Any] = []
        self.negotiated = False
        self.available = False
        self.calls: list[tuple[str, Any]] = []

    def add_callback(self, callback: Any) -> None:
        self.callbacks.append(callback)

    async def connect(self) -> bool:
        self.negotiated = self.connect_result
        return self.connect_result

    async def disconnect(self) -> None:
        self.negotiated = False

    def push_telemetry(self) -> None:
        self.available = True
        for callback in self.callbacks:
            callback()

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
        ("set_display_mode", LightStatus.HIGH),
    ]


async def test_control_failure_is_reported() -> None:
    device = make_device()
    await device.start()
    with pytest.raises(ControlError, match="device said no"):
        await device.control("display_timeout", "S60")
