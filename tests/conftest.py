from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from solixmanager.events import EventBus
from solixmanager.store import Store


class FakeClock:
    """A clock tests move by hand. Starts on an hour boundary."""

    def __init__(self, now: float = 1_800_000_000 // 3600 * 3600) -> None:
        self.now = float(now)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store(tmp_path: Path, clock: FakeClock) -> Iterator[Store]:
    store = Store(tmp_path / "telemetry.sqlite", raw_days=1, minute_days=3, clock=clock)
    yield store
    store.close()


@pytest.fixture
def bus() -> EventBus:
    return EventBus()
