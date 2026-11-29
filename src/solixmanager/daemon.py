"""The long-running process that owns devices and storage."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import time
from collections.abc import Callable
from typing import Any

from .config import Config
from .devices.manager import DeviceManager
from .devices.mock import MockDevice
from .events import EventBus
from .store import Store

_LOGGER = logging.getLogger(__name__)


class Daemon:
    def __init__(self, config: Config, clock: Callable[[], float] = time.time) -> None:
        self.config = config
        self.started_at = clock()
        self.bus = EventBus()
        self.store = Store(
            config.database_path,
            raw_days=config.storage.raw_days,
            minute_days=config.storage.minute_days,
            clock=clock,
        )
        self.manager = DeviceManager(self.store, self.bus, clock=clock)
        self._clock = clock
        self._supervisor: Any = None
        self._maintenance: asyncio.Task[None] | None = None

    async def start(self) -> None:
        _LOGGER.info("Storing telemetry in %s", self.config.database_path)
        for index in range(1, self.config.devices.mock + 1):
            await self.manager.add(
                MockDevice(index, interval=self.config.devices.mock_interval, clock=self._clock)
            )
        if self.config.devices.bluetooth:
            # Imported here so simulated runs and tests need no Bluetooth stack.
            from .devices.ble import BleSupervisor

            self._supervisor = BleSupervisor(self.manager, ignore=self.config.devices.ignore)
            try:
                await self._supervisor.start()
            except Exception:
                _LOGGER.exception("Bluetooth is unavailable; continuing without it")
                self._supervisor = None
        self._maintenance = asyncio.create_task(self._maintain())

    async def stop(self) -> None:
        if self._maintenance is not None:
            self._maintenance.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._maintenance
        if self._supervisor is not None:
            await self._supervisor.stop()
        await self.manager.stop()
        self.store.close()
        _LOGGER.info("Stopped")

    async def _maintain(self) -> None:
        while True:
            await asyncio.sleep(self.config.storage.maintenance_interval)
            try:
                await asyncio.to_thread(self.store.maintain)
            except Exception:
                _LOGGER.exception("Storage maintenance failed")

    def status(self) -> dict[str, Any]:
        return {
            "uptime": self._clock() - self.started_at,
            "bluetooth": self._supervisor is not None,
            "simulated_devices": self.config.devices.mock,
            "pending_devices": self.manager.pending,
            "database": str(self.config.database_path),
            "rows": self.store.row_counts(),
        }


async def run(config: Config) -> None:
    """Run the daemon until interrupted."""
    daemon = Daemon(config)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stop.set)
    await daemon.start()
    try:
        await stop.wait()
    finally:
        await daemon.stop()
