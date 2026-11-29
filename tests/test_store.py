from __future__ import annotations

import pytest

from solixmanager.store import Store

from .conftest import FakeClock

HOUR = 3600
DAY = 86400


def fill(store: Store, clock: FakeClock, seconds: int, value: float = 100, every: int = 10) -> int:
    """Write a constant ``power`` sample every ``every`` seconds; return the device id."""
    device = store.upsert_device("SERIAL1", "C200DC", "Test")
    for _ in range(seconds // every):
        store.write(device.id, clock(), {"power": value}, {"power": value}, {"power": "W"})
        clock.advance(every)
    return device.id


def test_slugs_are_unique_and_stable(store: Store) -> None:
    first = store.upsert_device("A", "C200DC", "One")
    second = store.upsert_device("B", "C200DC", "Two")
    again = store.upsert_device("A", "C200DC", "Renamed")
    assert (first.slug, second.slug) == ("c200dc", "c200dc-2")
    assert again.slug == first.slug and again.name == "Renamed"


def test_address_lookup_is_per_host(store: Store) -> None:
    device = store.upsert_device("A", "C200DC", "One")
    store.set_address(device.id, "linux-box", "AA:BB")
    found = store.device_for_address("linux-box", "AA:BB")
    assert found is not None and found.slug == device.slug
    assert store.device_for_address("macbook", "AA:BB") is None


def test_snapshot_survives_reopen(store: Store, clock: FakeClock) -> None:
    device = store.upsert_device("A", "C200DC", "One")
    store.write(device.id, clock(), {"power": 5}, {"power": 5, "status": "IDLE"})
    reloaded = store.device(device.slug)
    assert reloaded is not None
    assert reloaded.snapshot == {"power": 5, "status": "IDLE"}
    assert reloaded.last_update == int(clock())


def test_raw_history_returns_recent_samples(store: Store, clock: FakeClock) -> None:
    start = clock()
    device_id = fill(store, clock, 300)
    points = store.history(device_id, ["power"], start, clock(), step=10)["power"]
    assert len(points) == 30
    assert points[0] == (int(start), 100.0, 100.0, 100.0)


def test_unknown_metric_gives_empty_history(store: Store, clock: FakeClock) -> None:
    device_id = fill(store, clock, 60)
    assert store.history(device_id, ["nope"], 0, clock()) == {"nope": []}


def test_minute_rollup_matches_raw(store: Store, clock: FakeClock) -> None:
    start = clock()
    device_id = fill(store, clock, 600)
    store.maintain()
    counts = store.row_counts()
    # The newest two minutes are left for the next pass.
    assert counts["rollup_1m"] == 8
    points = store.history(device_id, ["power"], start, clock(), step=60)["power"]
    assert len(points) == 10, "rolled-up minutes and the raw tail are stitched together"
    assert all(point[1] == 100 for point in points)


def test_energy_is_integrated_from_power(store: Store, clock: FakeClock) -> None:
    start = clock()
    device_id = fill(store, clock, 2 * HOUR)
    store.maintain()
    # 100 W for two hours is 200 Wh, whichever tiers the data sits in.
    assert store.integral(device_id, "power", start, clock()) == pytest.approx(200, abs=0.5)
    assert store.row_counts()["rollup_1h"] == 1


def test_gaps_do_not_count_as_energy(store: Store, clock: FakeClock) -> None:
    start = clock()
    device_id = fill(store, clock, HOUR)
    clock.advance(HOUR)  # device asleep
    fill(store, clock, HOUR)
    store.maintain()
    assert store.integral(device_id, "power", start, clock()) == pytest.approx(200, abs=2)


def test_stats_span_all_tiers(store: Store, clock: FakeClock) -> None:
    start = clock()
    device_id = fill(store, clock, HOUR, value=50)
    fill(store, clock, HOUR, value=150)
    store.maintain()
    stats = store.stats(device_id, "power", start, clock())
    assert stats is not None
    average, low, high = stats
    assert (low, high) == (50, 150)
    assert average == pytest.approx(100, abs=1)


def test_retention_prunes_each_tier(store: Store, clock: FakeClock) -> None:
    start = clock()
    device_id = fill(store, clock, 5 * DAY, every=300)
    store.maintain()
    counts = store.row_counts()
    # Raw is kept one day and minutes three days in this fixture; hours forever.
    assert counts["samples_raw"] == pytest.approx(DAY / 300, abs=2)
    assert counts["rollup_1m"] == pytest.approx(3 * DAY / 300, abs=2)
    assert counts["rollup_1h"] == pytest.approx(5 * 24, abs=1)
    # The whole period is still answerable from the hourly tier.
    points = store.history(device_id, ["power"], start, clock(), step=HOUR)["power"]
    assert len(points) == 5 * 24


def test_old_range_falls_back_to_coarser_tier(store: Store, clock: FakeClock) -> None:
    start = clock()
    device_id = fill(store, clock, 5 * DAY, every=300)
    store.maintain()
    # Asking for fine steps over a period whose raw data is gone still answers.
    points = store.history(device_id, ["power"], start, start + HOUR, step=10)["power"]
    assert len(points) == 1


def test_maintain_is_idempotent(store: Store, clock: FakeClock) -> None:
    fill(store, clock, 600)
    store.maintain()
    before = store.row_counts()
    store.maintain()
    assert store.row_counts() == before


def test_maintain_on_empty_store(store: Store) -> None:
    store.maintain()
    assert store.row_counts()["rollup_1m"] == 0


def test_events_newest_first_and_filtered(store: Store, clock: FakeClock) -> None:
    one = store.upsert_device("A", "C200DC", "One")
    two = store.upsert_device("B", "C200DC", "Two")
    store.add_event(one.id, "state", "charging_status", "IDLE", "CHARGING")
    store.add_event(two.id, "connection", new="connected")
    events = store.events()
    assert [e["device"] for e in events] == [two.slug, one.slug]
    only = store.events(device_id=one.id)
    assert len(only) == 1 and only[0]["new"] == "CHARGING"
    assert store.events(before_id=events[0]["id"])[0]["id"] == events[1]["id"]
