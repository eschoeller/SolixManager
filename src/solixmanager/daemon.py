"""The long-running process that owns devices and storage."""

from __future__ import annotations

import asyncio
import contextlib
import logging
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
            device = MockDevice(
                index, interval=self.config.devices.mock_interval, clock=self._clock
            )
            await self.manager.add(device)
            view = self.manager.view(device.slug) if device.slug else None
            if self.config.devices.mock_backfill_hours > 0 and view and view.last_update is None:
                device.backfill(self.config.devices.mock_backfill_hours)
                self.store.maintain()
        if self.config.devices.bluetooth:
            # Imported here so simulated runs and tests need no Bluetooth stack.
            from .devices.ble import BleSupervisor

            self._supervisor = BleSupervisor(
                self.manager,
                ignore=self.config.devices.ignore,
                confirm_attempts=self.config.devices.confirm_attempts,
                legacy_fallback=self.config.devices.legacy_fallback,
            )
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

    def now(self) -> float:
        return self._clock()

    def pending(self) -> list[dict[str, Any]]:
        """Power stations found but not connected yet, such as ones awaiting approval."""
        return self._supervisor.pending() if self._supervisor is not None else []

    def retry_pending(self) -> None:
        if self._supervisor is not None:
            self._supervisor.retry_now()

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
    """Run the daemon and its HTTP interface until interrupted."""
    import uvicorn

    from .api import create_app

    daemon = Daemon(config)
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(daemon),
            host=config.server.host,
            port=config.server.port,
            log_config=None,
            access_log=False,
            # Live event streams never finish on their own.
            timeout_graceful_shutdown=3,
        )
    )
    _LOGGER.info("Listening on http://%s:%s", config.server.host, config.server.port)
    await server.serve()
