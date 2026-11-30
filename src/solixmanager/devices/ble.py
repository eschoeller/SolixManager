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

#: Longest a first connection, including key negotiation, may take.
CONNECT_TIMEOUT = 150

#: Registration status with which a power station asks for a button press.
STATUS_CONFIRM = 0x09

#: How often to check whether a power station is asking for its button.
CONFIRM_POLL_SECONDS = 0.25

#: Pause between attempts while the user is being asked to press the button.
CONFIRM_RETRY_SECONDS = 10

#: A power station silent for this long and then heard again was probably
#: woken by its button.
REAPPEARED_SECONDS = 30

#: Longest wait between attempts on a device that keeps refusing.
MAX_RETRY_SECONDS = 900

#: How often to look for telemetry packets that changed nothing.
POLL_SECONDS = 5

#: A connected power station reports every few seconds. After this long with
#: nothing new its readings are shown as stale. Bluetooth itself can take
#: minutes to notice that a device has gone out of range.
STALE_SECONDS = 30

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
        use_hint: bool = True,
    ) -> None:
        name = advertisement.local_name or ble_device.name or "Unknown"
        super().__init__(model=device_class.__name__, name=name)
        self.address = ble_device.address
        # SolixBLE reads a capability byte from the advertisement to choose how
        # to open the handshake. Some devices advertise a capability they do
        # not honour, so the caller can withhold the hint.
        self.used_hint = use_hint
        self._device = device_class(ble_device, advertisement if use_hint else None)
        self._device.add_callback(self._changed)
        self._connecting = True
        #: The power station asked for a button press during this attempt.
        self.awaited_confirmation = False
        self._published: datetime | None = None
        self._heard = time.monotonic()
        self._poller: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._set_state(DeviceState.CONNECTING)
        watcher = asyncio.create_task(self._watch_confirmation())
        try:
            connected = await asyncio.wait_for(self._device.connect(), CONNECT_TIMEOUT)
        except Exception:
            _LOGGER.exception("Connecting to %s failed", self.name)
            connected = False
        finally:
            watcher.cancel()
        if not connected:
            await self.stop()
            return
        self._connecting = False
        self._heard = time.monotonic()
        self._changed()
        self._poller = asyncio.create_task(self._poll())

    async def _watch_confirmation(self) -> None:
        """Notice when the power station asks for its button to be pressed.

        On the encrypted handshake a power station that does not know this
        client answers with a confirmation request and waits for a press.
        """
        while True:
            announcement = getattr(self._device, "announcement", None)
            if getattr(announcement, "registration_status", None) == STATUS_CONFIRM:
                self.confirmation_window = getattr(announcement, "confirmation_window", None)
                if not self.awaited_confirmation:
                    self.awaited_confirmation = True
                    _LOGGER.warning(
                        "%s is waiting for approval: press its Bluetooth (IoT) button once",
                        self.name,
                    )
                if self.state is DeviceState.CONNECTING:
                    self._set_state(DeviceState.AWAITING_CONFIRMATION)
            await asyncio.sleep(CONFIRM_POLL_SECONDS)

    async def stop(self) -> None:
        self._connecting = False
        if self._poller is not None:
            self._poller.cancel()
            self._poller = None
        try:
            await self._device.disconnect()
        except Exception:
            _LOGGER.exception("Disconnecting from %s failed", self.name)
        self._set_state(DeviceState.OFFLINE)

    def _changed(self) -> None:
        if not self._device.negotiated:
            # While the first connection is still being set up, SolixBLE may
            # report intermediate states; after that, no session means offline.
            if not self._connecting:
                self._set_state(DeviceState.OFFLINE)
            return
        if self.state is not DeviceState.STALE:
            self._set_state(DeviceState.CONNECTED)
        self._publish()

    def _publish(self) -> None:
        """Publish telemetry if a packet has arrived since the last one published."""
        received = self._device.last_update
        if not self._device.available or received is None or received == self._published:
            return
        self._published = received
        self._heard = time.monotonic()
        if self.state is DeviceState.STALE:
            _LOGGER.info("%s is reporting again", self.name)
            self._set_state(DeviceState.CONNECTED)
        self.telemetry = read_properties(self._device)
        self.last_update = received.timestamp()
        self._notify("telemetry")

    async def _poll(self) -> None:
        # SolixBLE only calls back when a value changes. A steady load sends
        # identical packets, which must still be recorded or the history would
        # show a gap and the energy would be undercounted.
        while True:
            await asyncio.sleep(POLL_SECONDS)
            try:
                if self._device.negotiated:
                    self._publish()
                # Judged whether or not the library still has a session: when a
                # power station switches off, the session goes first and the
                # library says nothing until its reconnection attempts fail.
                silent = time.monotonic() - self._heard
                if self.state is DeviceState.CONNECTED and silent > STALE_SECONDS:
                    _LOGGER.warning(
                        "%s has sent nothing for %d s; it may be off or out of range",
                        self.name,
                        silent,
                    )
                    self._set_state(DeviceState.STALE)
            except Exception:
                _LOGGER.exception("Reading telemetry from %s failed", self.name)

    async def control(self, name: str, option: str) -> None:
        spec = self.control_spec(name, option)
        try:
            if spec.methods:
                await getattr(self._device, spec.methods[option])()
            else:
                assert spec.method is not None and spec.enum is not None
                names = (spec.enum,) if isinstance(spec.enum, str) else spec.enum
                values = next(
                    (getattr(SolixBLE.states, n) for n in names if hasattr(SolixBLE.states, n)),
                    None,
                )
                if values is None or not hasattr(self._device, spec.method):
                    raise ControlError(
                        "the installed SolixBLE library is too old to change this setting"
                    )
                await getattr(self._device, spec.method)(values[option])
        except Exception as error:
            raise ControlError(f"Could not set {name} on {self.name}: {error}") from error


class BleSupervisor:
    """Scans continuously and connects to every power station it sees.

    A sleeping power station does not advertise, so a device that has gone
    offline is picked up again when its advertisements return. Each attempt
    uses a fresh device object, because the one SolixBLE keeps retrying with
    can be stale after a long absence.

    An attempt that fails holds the power station's only connection while
    it lasts, which locks out the phone app and other computers. Failed
    attempts therefore back off, and alternate between using and
    withholding the advertised protocol hint.
    """

    def __init__(
        self,
        manager: DeviceManager,
        ignore: list[str] | None = None,
        retry_after: float = 30,
        confirm_attempts: int = 6,
        legacy_fallback: bool = False,
    ) -> None:
        self._manager = manager
        self._ignore = set(ignore or [])
        self._retry_after = retry_after
        self._confirm_attempts = confirm_attempts
        self._legacy_fallback = legacy_fallback
        self._unconfirmed: dict[str, int] = {}
        self._heard: dict[str, float] = {}
        self._scanner: BleakScanner | None = None
        self._devices: dict[str, BleDevice] = {}
        self._attempted: dict[str, float] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._unsupported: set[str] = set()
        self._busy: set[str] = set()
        self._failures: dict[str, int] = {}
        self._good_hint: dict[str, bool] = {}

    def retry_delay(self, address: str) -> float:
        unconfirmed = self._unconfirmed.get(address, 0)
        if 0 < unconfirmed < self._confirm_attempts:
            # The user is being asked to press the button: keep a window open.
            return CONFIRM_RETRY_SECONDS
        steps = max(
            self._failures.get(address, 0),
            unconfirmed - self._confirm_attempts + 1 if unconfirmed else 0,
        )
        return float(min(self._retry_after * 2 ** min(steps, 10), MAX_RETRY_SECONDS))

    def pending(self) -> list[dict[str, Any]]:
        """Power stations that are found but not connected yet, and why."""
        now = time.monotonic()
        result: list[dict[str, Any]] = []
        for address, device in self._devices.items():
            unconfirmed = self._unconfirmed.get(address, 0)
            retry_in: int | None = None
            if device.state is DeviceState.AWAITING_CONFIRMATION:
                phase = "press_button"
            elif device.state is DeviceState.CONNECTING and (unconfirmed or device.slug is None):
                phase = "connecting"
            elif device.state is DeviceState.OFFLINE and unconfirmed:
                phase = "waiting_to_retry"
                elapsed = now - self._attempted.get(address, now)
                retry_in = max(0, round(self.retry_delay(address) - elapsed))
            else:
                continue
            result.append(
                {
                    "name": device.name,
                    "model": device.model,
                    "device": device.slug,
                    "phase": phase,
                    "retry_in": retry_in,
                    "confirmation_window": device.confirmation_window,
                    "attempts": unconfirmed,
                }
            )
        return result

    def retry_now(self) -> None:
        """Let the next advertisement start an attempt at once."""
        for address in self._unconfirmed:
            self._attempted.pop(address, None)

    def _use_hint(self, address: str) -> bool:
        preferred = self._good_hint.get(address, True)
        return preferred if self._failures.get(address, 0) % 2 == 0 else not preferred

    def _woken_by_button(self, address: str, now: float) -> bool:
        heard = self._heard.get(address)
        self._heard[address] = now
        return (
            bool(self._unconfirmed.get(address))
            and heard is not None
            and now - heard > REAPPEARED_SECONDS
        )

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
        woken = self._woken_by_button(address, now)
        if address in self._busy:
            return
        if current is not None and current.state is not DeviceState.OFFLINE:
            return
        if (
            not woken
            and address in self._attempted
            and now - self._attempted[address] < self.retry_delay(address)
        ):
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
        self._busy.add(address)
        task = asyncio.create_task(self._connect(ble_device, advertisement, device_class, current))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _note_unconfirmed(self, address: str, device: BleDevice) -> None:
        count = self._unconfirmed[address] = self._unconfirmed.get(address, 0) + 1
        if count == self._confirm_attempts and self._legacy_fallback:
            # Nobody pressed the button. The older handshake needs no approval.
            self._failures[address] = self._failures.get(address, 0) + 1
            _LOGGER.warning(
                "%s was not approved after %d attempts; trying the older handshake",
                device.name,
                count,
            )
            return
        _LOGGER.info(
            "%s still needs its button pressed (attempt %d); trying again in %d s",
            device.name,
            count,
            self.retry_delay(address),
        )

    async def _connect(
        self,
        ble_device: BLEDevice,
        advertisement: AdvertisementData,
        device_class: type[Any],
        previous: BleDevice | None,
    ) -> None:
        # The address stays reserved until this attempt has finished either
        # way, so a slow teardown cannot overlap with another attempt.
        address = ble_device.address
        try:
            if previous is not None:
                await self._manager.remove(previous)
            device = BleDevice(ble_device, advertisement, device_class, self._use_hint(address))
            self._devices[address] = device
            _LOGGER.info("Found %s (%s), connecting", device.name, device.model)
            await self._manager.add(device)
            if device.state is not DeviceState.OFFLINE:
                self._failures[address] = 0
                self._unconfirmed.pop(address, None)
                self._good_hint[address] = device.used_hint
            elif device.awaited_confirmation:
                self._note_unconfirmed(address, device)
            else:
                self._failures[address] = self._failures.get(address, 0) + 1
                _LOGGER.warning(
                    "Could not connect to %s (%d failed in a row); next attempt in %d s %s",
                    device.name,
                    self._failures[address],
                    self.retry_delay(address),
                    "with the advertised protocol hint"
                    if self._use_hint(address)
                    else "without the advertised protocol hint",
                )
        finally:
            self._attempted[address] = time.monotonic()
            self._busy.discard(address)
