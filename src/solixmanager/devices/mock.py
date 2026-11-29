"""A simulated C200 DC for development, tests and demos."""

from __future__ import annotations

import asyncio
import contextlib
import math
import random
import time
from collections.abc import Callable

from ..models import Value
from .base import DeviceState, ManagedDevice

CAPACITY_WH = 230


class MockDevice(ManagedDevice):
    def __init__(
        self,
        index: int = 1,
        interval: float = 10,
        clock: Callable[[], float] = time.time,
        seed: int | None = None,
    ) -> None:
        super().__init__(model="C200DC", name=f"Simulated C200 DC {index}")
        self.serial = f"MOCK{index:012d}"
        self.address = f"mock-{index}"
        self._interval = interval
        self._clock = clock
        self._random = random.Random(index if seed is None else seed)
        self._task: asyncio.Task[None] | None = None
        self._energy_wh = CAPACITY_WH * self._random.uniform(0.55, 0.95)
        self._ticks = 0
        self._last_tick: float | None = None
        self._settings: dict[str, Value] = {
            "is_display_on": True,
            "display_mode": "MEDIUM",
            "display_timeout": 30,
        }

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._set_state(DeviceState.OFFLINE)

    async def control(self, name: str, option: str) -> None:
        spec = self.control_spec(name, option)
        self._settings[spec.state_key] = spec.options[option]
        self.telemetry = {**self.telemetry, **self._settings}
        self.last_update = self._clock()
        self._notify("telemetry")

    async def _run(self) -> None:
        self._set_state(DeviceState.CONNECTING)
        await asyncio.sleep(min(self._interval, 0.5))
        self._set_state(DeviceState.CONNECTED)
        while True:
            self.tick()
            await asyncio.sleep(self._interval)

    def backfill(self, hours: float) -> None:
        """Publish simulated history ending now, as if the device had been running."""
        clock, now = self._clock, self._clock()
        moment = now - hours * 3600
        self._clock = lambda: moment
        try:
            while moment < now:
                self.tick()
                moment += self._interval
        finally:
            self._clock = clock
        self._last_tick = now

    def tick(self) -> None:
        """Advance the simulation to now and publish a telemetry snapshot."""
        now = self._clock()
        elapsed = self._interval if self._last_tick is None else now - self._last_tick
        self._last_tick = now
        self._ticks += 1
        rng = self._random

        # Sun from about 7:00 to 17:00 local time, and loads that come and go
        # every quarter of an hour or so.
        local = time.localtime(now)
        hour = local.tm_hour + local.tm_min / 60
        solar = max(0.0, math.sin((hour - 7) / 10 * math.pi)) * 60 * rng.uniform(0.85, 1.0)
        change = min(1.0, elapsed / 900)
        c1 = self._port("usb_c1")
        if self._ticks == 1 or rng.random() < change:
            c1 = rng.choice([0, 0, 0, 0, 18, 30, 45])
        a1 = self._port("usb_a1")
        if self._ticks == 1 or rng.random() < change:
            a1 = rng.choice([0, 0, 5, 10])
        power_out = c1 + a1
        power_in = round(solar)

        self._energy_wh += (power_in - power_out) * elapsed / 3600
        self._energy_wh = min(CAPACITY_WH, max(0.0, self._energy_wh))
        percent = round(100 * self._energy_wh / CAPACITY_WH)
        net = power_in - power_out
        if net > 0:
            hours = (CAPACITY_WH - self._energy_wh) / net
            status = "CHARGING"
        elif net < 0:
            hours = self._energy_wh / -net
            status = "DISCHARGING"
        else:
            hours, status = 0.0, "IDLE"

        self.telemetry = {
            "battery_percentage": percent,
            "battery_health": 100,
            "battery_capacity": CAPACITY_WH,
            "temperature": round(22 + 2 * math.sin(now / 900) + power_out / 40),
            "power_in": power_in,
            "power_out": power_out,
            "solar_power_in": power_in,
            "usb_c1_power": c1,
            "usb_c2_power": 0,
            "usb_c3_power": 0,
            "usb_a1_power": a1,
            "usb_a2_power": 0,
            "time_remaining": round(hours, 1),
            "charging_status": status,
            "usb_port_c1": "OUTPUT" if c1 else "NOT_CONNECTED",
            "usb_port_c2": "NOT_CONNECTED",
            "usb_port_c3": "NOT_CONNECTED",
            "usb_port_a1": "OUTPUT" if a1 else "NOT_CONNECTED",
            "usb_port_a2": "NOT_CONNECTED",
            "solar_port": "INPUT" if power_in else "NOT_CONNECTED",
            "device_overload": "NONE",
            "device_timeout": 30,
            "temperature_unit": "CELSIUS",
            "serial_number": self.serial,
            "software_version": "0.0.0-mock",
            **self._settings,
        }
        self.last_update = now
        self._notify("telemetry")

    def _port(self, key: str) -> int:
        value = self.telemetry.get(f"{key}_power", 0)
        return value if isinstance(value, int) else 0
