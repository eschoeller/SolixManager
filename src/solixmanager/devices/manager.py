"""Owns every device and turns their updates into stored history and events."""

from __future__ import annotations

import logging
import platform
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from ..events import EventBus
from ..models import Value, descriptor_for, metric_spec
from ..ports import ports
from ..store import DeviceRecord, Store
from .base import ControlError, DeviceState, ManagedDevice

_LOGGER = logging.getLogger(__name__)

_NO_SERIAL = ("", "Unknown")


@dataclass
class DeviceView:
    """What clients see of a device, whether or not it is currently reachable."""

    slug: str
    model: str
    name: str
    serial: str
    state: DeviceState
    last_update: float | None
    telemetry: dict[str, Value] = field(default_factory=dict)


class DeviceManager:
    def __init__(
        self,
        store: Store,
        bus: EventBus,
        clock: Callable[[], float] = time.time,
        host: str | None = None,
    ) -> None:
        self.store = store
        self.bus = bus
        self.host = host or platform.node()
        self._clock = clock
        self._devices: list[ManagedDevice] = []
        self._by_slug: dict[str, ManagedDevice] = {}
        self._records: dict[str, DeviceRecord] = {}

    # -- lifecycle ----------------------------------------------------------

    async def add(self, device: ManagedDevice) -> None:
        device.set_listener(self._on_event)
        self._devices.append(device)
        if device.serial is None and device.address is not None:
            known = self.store.device_for_address(self.host, device.address)
            if known is not None:
                device.serial = known.serial
        if device.serial is not None:
            self._register(device)
        await device.start()

    async def remove(self, device: ManagedDevice) -> None:
        await device.stop()
        device.set_listener(None)
        if device in self._devices:
            self._devices.remove(device)
        if device.slug is not None and self._by_slug.get(device.slug) is device:
            del self._by_slug[device.slug]

    async def stop(self) -> None:
        for device in list(self._devices):
            await self.remove(device)

    # -- views --------------------------------------------------------------

    def views(self) -> list[DeviceView]:
        return [self._view(record) for record in self.store.devices()]

    def view(self, slug: str) -> DeviceView | None:
        record = self.store.device(slug)
        return self._view(record) if record else None

    def record(self, slug: str) -> DeviceRecord | None:
        return self.store.device(slug)

    def _view(self, record: DeviceRecord) -> DeviceView:
        live = self._by_slug.get(record.slug)
        return DeviceView(
            slug=record.slug,
            model=record.model,
            name=record.name,
            serial=record.serial,
            state=live.state if live else DeviceState.OFFLINE,
            last_update=live.last_update if live and live.last_update else record.last_update,
            telemetry=dict(live.telemetry) if live and live.telemetry else record.snapshot,
        )

    @property
    def pending(self) -> int:
        """Devices found but not yet identified by a first telemetry update."""
        return sum(1 for device in self._devices if device.slug is None)

    # -- control ------------------------------------------------------------

    async def control(self, slug: str, name: str, option: str) -> None:
        device = self._by_slug.get(slug)
        if device is None or device.state is not DeviceState.CONNECTED:
            raise ControlError(f"Device '{slug}' is not connected")
        await device.control(name, option)
        record = self._records[slug]
        self.store.add_event(record.id, "command", name, new=option)
        _LOGGER.info("Set %s on %s to %s", name, slug, option)

    # -- updates ------------------------------------------------------------

    def _register(self, device: ManagedDevice) -> None:
        assert device.serial is not None
        record = self.store.upsert_device(device.serial, device.model, device.name)
        previous = self._by_slug.get(record.slug)
        if previous is not None and previous is not device:
            _LOGGER.warning("Two live devices claim '%s'; keeping the newest", record.slug)
        device.slug = record.slug
        self._by_slug[record.slug] = device
        self._records[record.slug] = record
        if device.address is not None:
            self.store.set_address(record.id, self.host, device.address)

    def _on_event(self, device: ManagedDevice, kind: str) -> None:
        try:
            if kind == "telemetry":
                self._on_telemetry(device)
            else:
                self._on_state(device)
        except Exception:
            # A storage error must not kill the Bluetooth callback that got us here.
            _LOGGER.exception("Failed to process %s update from %s", kind, device.name)

    def _on_state(self, device: ManagedDevice) -> None:
        _LOGGER.info("%s is %s", device.slug or device.name, device.state.value)
        self.bus.publish({"type": "pending"})
        if device.slug is None:
            return
        self.store.add_event(self._records[device.slug].id, "connection", new=device.state.value)
        self.bus.publish({"type": "state", "device": device.slug, "state": device.state.value})

    def _on_telemetry(self, device: ManagedDevice) -> None:
        telemetry = device.telemetry
        if device.serial is None:
            serial = telemetry.get("serial_number")
            if isinstance(serial, str) and serial not in _NO_SERIAL:
                device.serial = serial
            elif device.address is not None:
                # Models with no serial in their telemetry are identified by address.
                device.serial = f"address:{device.address}"
            else:
                return
        if device.slug is None:
            self._register(device)
        assert device.slug is not None
        record = self._records[device.slug]
        ts = device.last_update or self._clock()

        samples: dict[str, float] = {}
        units: dict[str, str] = {}
        for key, value in telemetry.items():
            spec = metric_spec(device.model, key, value)
            if spec.kind == "gauge" and isinstance(value, int | float):
                samples[key] = float(value)
                units[key] = spec.unit
            elif spec.kind == "state" and key in record.snapshot and record.snapshot[key] != value:
                self.store.add_event(record.id, "state", key, record.snapshot[key], value, ts)

        self.store.write(record.id, ts, samples, telemetry, units)
        record.snapshot = dict(telemetry)
        record.last_update = int(ts)
        _LOGGER.debug("Telemetry from %s: %s", device.slug, telemetry)
        self.bus.publish(
            {
                "type": "telemetry",
                "device": device.slug,
                "ts": ts,
                "telemetry": dict(telemetry),
                "ports": ports(telemetry),
                "controls": control_values(device.model, telemetry),
            }
        )


def control_values(model: str, telemetry: Mapping[str, Value]) -> dict[str, str | None]:
    """Which option each setting is on, according to the device's own readings."""
    descriptor = descriptor_for(model)
    result: dict[str, str | None] = {}
    for control in descriptor.controls if descriptor else ():
        current = telemetry.get(control.state_key)
        result[control.name] = next(
            (option for option, value in control.options.items() if value == current), None
        )
    return result


def describe(view: DeviceView) -> dict[str, object]:
    """Describe a device's metrics and settings for clients."""
    descriptor = descriptor_for(view.model)
    metrics = []
    for key, value in view.telemetry.items():
        spec = metric_spec(view.model, key, value)
        metrics.append(
            {"key": key, "label": spec.label, "unit": spec.unit, "kind": spec.kind, "value": value}
        )
    selected = control_values(view.model, view.telemetry)
    controls = [
        {
            "name": control.name,
            "label": control.label,
            "options": list(control.options),
            "value": selected[control.name],
        }
        for control in (descriptor.controls if descriptor else ())
    ]
    return {"described": descriptor is not None, "metrics": metrics, "controls": controls}
