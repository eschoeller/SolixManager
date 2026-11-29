"""Real devices over Bluetooth, through SolixBLE.

This is the only module that imports SolixBLE or bleak, and only the daemon
uses it: a power station accepts a single connection.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import time
from datetime import datetime
from enum import Enum
from typing import Any

import SolixBLE
import SolixBLE.states
from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from SolixBLE import Generic, SolixBLEDevice
from SolixBLE.advertisement import ANKER_COMPANY_ID
from SolixBLE.const import UUID_IDENTIFIERS
from SolixBLE.factory import device_class_from_advertisement

from ..models import Value
from .base import ControlError, DeviceState, ManagedDevice
from .manager import DeviceManager

_LOGGER = logging.getLogger(__name__)

_BASE_PROPERTIES = {
    name for name, member in inspect.getmembers(SolixBLEDevice) if isinstance(member, property)
}

#: The Anker company ID is the Bluetooth test ID, so the name must agree too.
_NAME = re.compile(r"anker|solix|^A[0-9A-Z]{4}_[0-9A-F]{4}$", re.IGNORECASE)


def is_solix(name: str, advertisement: AdvertisementData) -> bool:
    if any(uuid in advertisement.service_uuids for uuid in UUID_IDENTIFIERS):
        return True
    return ANKER_COMPANY_ID in advertisement.manufacturer_data and bool(_NAME.search(name))


def normalise(value: Any) -> Value:
    if isinstance(value, Enum):
        return value.name
    if isinstance(value, bool | int | float | str) or value is None:
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def read_properties(device: Any) -> dict[str, Value]:
    """Read every model-specific telemetry property, skipping any that fail."""
    result: dict[str, Value] = {}
    for name, member in inspect.getmembers(type(device)):
        if not isinstance(member, property) or name in _BASE_PROPERTIES or name.startswith("_"):
            continue
        try:
            result[name] = normalise(member.fget(device))  # type: ignore[misc]
        except Exception as error:
            _LOGGER.debug("Could not read %s: %r", name, error)
    return result


class BleDevice(ManagedDevice):
    def __init__(
        self,
        ble_device: BLEDevice,
        advertisement: AdvertisementData,
        device_class: type[Any],
    ) -> None:
        name = advertisement.local_name or ble_device.name or "Unknown"
        super().__init__(model=device_class.__name__, name=name)
        self.address = ble_device.address
        self._device = device_class(ble_device, advertisement)
        self._device.add_callback(self._changed)

    async def start(self) -> None:
        self._set_state(DeviceState.CONNECTING)
        try:
            connected = await self._device.connect()
        except Exception:
            _LOGGER.exception("Connecting to %s failed", self.name)
            connected = False
        if not connected:
            await self.stop()
            return
        self._changed()

    async def stop(self) -> None:
        try:
            await self._device.disconnect()
        except Exception:
            _LOGGER.exception("Disconnecting from %s failed", self.name)
        self._set_state(DeviceState.OFFLINE)

    def _changed(self) -> None:
        if not self._device.negotiated:
            if self.state is DeviceState.CONNECTED:
                self._set_state(DeviceState.OFFLINE)
            return
        self._set_state(DeviceState.CONNECTED)
        if self._device.available:
            self.telemetry = read_properties(self._device)
            self.last_update = time.time()
            self._notify("telemetry")

    async def control(self, name: str, option: str) -> None:
        spec = self.control_spec(name, option)
        try:
            if spec.methods:
                await getattr(self._device, spec.methods[option])()
            else:
                assert spec.method is not None and spec.enum is not None
                member = getattr(SolixBLE.states, spec.enum)[option]
                await getattr(self._device, spec.method)(member)
        except Exception as error:
            raise ControlError(f"Could not set {name} on {self.name}: {error}") from error


class BleSupervisor:
    """Scans continuously and connects to every power station it sees.

    A sleeping power station does not advertise, so a device that has gone
    offline is picked up again when its advertisements return. Each attempt
    uses a fresh device object, because the one SolixBLE keeps retrying with
    can be stale after a long absence.
    """

    def __init__(
        self,
        manager: DeviceManager,
        ignore: list[str] | None = None,
        retry_after: float = 30,
    ) -> None:
        self._manager = manager
        self._ignore = set(ignore or [])
        self._retry_after = retry_after
        self._scanner: BleakScanner | None = None
        self._devices: dict[str, BleDevice] = {}
        self._attempted: dict[str, float] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._unsupported: set[str] = set()

    async def start(self) -> None:
        self._scanner = BleakScanner(detection_callback=self._detected)
        await self._scanner.start()
        _LOGGER.info("Scanning for power stations")

    async def stop(self) -> None:
        if self._scanner is not None:
            await self._scanner.stop()
            self._scanner = None
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _detected(self, ble_device: BLEDevice, advertisement: AdvertisementData) -> None:
        name = advertisement.local_name or ble_device.name or ""
        if name in self._ignore or not is_solix(name, advertisement):
            return
        address = ble_device.address
        current = self._devices.get(address)
        now = time.monotonic()
        if current is not None and current.state is not DeviceState.OFFLINE:
            return
        if now - self._attempted.get(address, -self._retry_after) < self._retry_after:
            return
        device_class = device_class_from_advertisement(advertisement, name) or None
        if device_class is None:
            if address not in self._unsupported:
                self._unsupported.add(address)
                _LOGGER.warning("%s uses a Bluetooth transport SolixBLE cannot speak yet", name)
            return
        if device_class is Generic:
            _LOGGER.info("%s has no dedicated SolixBLE class; reading it as Generic", name)
        self._attempted[address] = now
        task = asyncio.create_task(self._connect(ble_device, advertisement, device_class, current))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _connect(
        self,
        ble_device: BLEDevice,
        advertisement: AdvertisementData,
        device_class: type[Any],
        previous: BleDevice | None,
    ) -> None:
        if previous is not None:
            await self._manager.remove(previous)
        device = BleDevice(ble_device, advertisement, device_class)
        self._devices[ble_device.address] = device
        _LOGGER.info("Found %s (%s), connecting", device.name, device.model)
        await self._manager.add(device)
