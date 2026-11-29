from __future__ import annotations

import asyncio
from pathlib import Path

from solixmanager.config import Config
from solixmanager.daemon import Daemon
from solixmanager.devices import DeviceState
from solixmanager.events import EventBus


def mock_config(tmp_path: Path, devices: int = 2) -> Config:
    config = Config()
    config.storage.path = tmp_path / "telemetry.sqlite"
    config.storage.maintenance_interval = 0.05
    config.devices.mock = devices
    config.devices.mock_interval = 0.05
    config.devices.bluetooth = False
    return config


async def test_daemon_runs_simulated_devices(tmp_path: Path) -> None:
    daemon = Daemon(mock_config(tmp_path))
    await daemon.start()
    await asyncio.sleep(0.4)
    views = daemon.manager.views()
    status = daemon.status()
    await daemon.stop()

    assert [view.slug for view in views] == ["c200dc", "c200dc-2"]
    assert all(view.state is DeviceState.CONNECTED for view in views)
    assert status["bluetooth"] is False
    assert status["rows"]["samples_raw"] > 0


async def test_history_persists_across_restarts(tmp_path: Path) -> None:
    first = Daemon(mock_config(tmp_path, devices=1))
    await first.start()
    await asyncio.sleep(0.2)
    await first.stop()

    second = Daemon(mock_config(tmp_path, devices=0))
    views = second.manager.views()
    rows = second.status()["rows"]["samples_raw"]
    second.store.close()
    assert len(views) == 1 and views[0].state is DeviceState.OFFLINE
    assert rows > 0


def test_slow_subscriber_drops_oldest_event() -> None:
    bus = EventBus(queue_size=2)
    with bus.subscribe() as queue:
        for number in range(3):
            bus.publish({"n": number})
        assert [queue.get_nowait()["n"], queue.get_nowait()["n"]] == [1, 2]
    bus.publish({"n": 99})  # no subscribers: nothing happens


async def test_backfill_gives_new_simulated_devices_history(tmp_path: Path) -> None:
    config = mock_config(tmp_path, devices=1)
    config.devices.mock_interval = 10
    config.devices.mock_backfill_hours = 2
    daemon = Daemon(config)
    await daemon.start()
    record = daemon.manager.record("c200dc")
    assert record is not None
    points = daemon.store.history(
        record.id, ["battery_percentage"], daemon.now() - 7200, daemon.now()
    )
    rows = daemon.status()["rows"]
    await daemon.stop()
    assert len(points["battery_percentage"]) > 100
    assert rows["rollup_1m"] > 100, "backfilled history is rolled up straight away"

    again = Daemon(config)
    await again.start()
    assert again.status()["rows"]["samples_raw"] <= rows["samples_raw"] + 5, "no second backfill"
    await again.stop()
