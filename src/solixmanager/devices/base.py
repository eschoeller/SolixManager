"""The interface every device backend implements."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from enum import StrEnum

from ..models import ControlSpec, Value, descriptor_for


class DeviceState(StrEnum):
    OFFLINE = "offline"
    CONNECTING = "connecting"
    #: The power station wants its button pressed to approve this computer.
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    #: Still connected as far as Bluetooth knows, but readings have stopped
    #: arriving: usually the power station has gone out of range.
    STALE = "stale"
    CONNECTED = "connected"


class ControlError(Exception):
    """A setting could not be applied."""


Listener = Callable[["ManagedDevice", str], None]


class ManagedDevice(ABC):
    """One power station, real or simulated.

    The listener is called with ``"telemetry"`` after ``telemetry`` has been
    replaced and with ``"state"`` after ``state`` has changed.
    """

    def __init__(self, model: str, name: str) -> None:
        self.model = model
        self.name = name
        self.slug: str | None = None
        self.serial: str | None = None
        self.address: str | None = None
        self.state = DeviceState.OFFLINE
        self.telemetry: dict[str, Value] = {}
        self.last_update: float | None = None
        #: Seconds the power station allows for a button press, when it asks for one.
        self.confirmation_window: int | None = None
        self._listener: Listener | None = None

    def set_listener(self, listener: Listener | None) -> None:
        self._listener = listener

    def _notify(self, kind: str) -> None:
        if self._listener is not None:
            self._listener(self, kind)

    def _set_state(self, state: DeviceState) -> None:
        if state != self.state:
            self.state = state
            self._notify("state")

    def control_spec(self, name: str, option: str) -> ControlSpec:
        descriptor = descriptor_for(self.model)
        spec = descriptor.control(name) if descriptor else None
        if spec is None:
            raise ControlError(f"{self.model} has no setting named '{name}'")
        if option not in spec.options:
            allowed = ", ".join(spec.options)
            raise ControlError(f"'{option}' is not valid for {name}; choose one of: {allowed}")
        return spec

    @abstractmethod
    async def start(self) -> None:
        """Begin connecting. Must not raise for an unreachable device."""

    @abstractmethod
    async def stop(self) -> None:
        """Disconnect and release resources."""

    @abstractmethod
    async def control(self, name: str, option: str) -> None:
        """Apply a setting. Raises ControlError."""
