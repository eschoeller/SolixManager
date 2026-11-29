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


def test_failed_write_does_not_wedge_the_store(store: Store, clock: FakeClock) -> None:
    device = store.upsert_device("A", "C200DC", "One")

    class Unserialisable:
        pass

    with pytest.raises(TypeError):
        store.write(device.id, clock(), {"brand_new": 1.0}, {"bad": Unserialisable()})  # type: ignore[dict-item]
    # The failed update left nothing behind, and later writes still work.
    store.write(device.id, clock(), {"brand_new": 2.0}, {"brand_new": 2.0})
    store.maintain()
    points = store.history(device.id, ["brand_new"], clock() - 10, clock() + 10)["brand_new"]
    assert [point[1] for point in points] == [2.0]


def test_non_finite_values_are_dropped(store: Store, clock: FakeClock) -> None:
    device = store.upsert_device("A", "C200DC", "One")
    store.write(
        device.id,
        clock(),
        {"power": float("nan"), "level": float("inf"), "ok": 5.0},
        {"power": float("nan"), "ok": 5.0},
    )
    history = store.history(device.id, ["power", "level", "ok"], clock() - 10, clock() + 10)
    assert history["power"] == [] and history["level"] == [] and len(history["ok"]) == 1
    reloaded = store.device(device.slug)
    assert reloaded is not None and reloaded.snapshot == {"power": None, "ok": 5.0}


def test_partial_periods_are_integrated_in_proportion(store: Store, clock: FakeClock) -> None:
    start = clock()
    device_id = fill(store, clock, 3 * HOUR)
    quarter = (start + 1800, start + 2700)
    first = (start, start + 900)
    assert store.integral(device_id, "power", *quarter) == pytest.approx(25, abs=0.1)
    assert store.integral(device_id, "power", *first) == pytest.approx(25, abs=0.1)
    store.maintain()  # the same questions after rollup
    assert store.integral(device_id, "power", *quarter) == pytest.approx(25, abs=0.1)
    assert store.integral(device_id, "power", *first) == pytest.approx(25, abs=0.1)


def test_partial_periods_once_only_hourly_data_remains(store: Store, clock: FakeClock) -> None:
    start = clock()
    device_id = fill(store, clock, 5 * DAY, every=300)
    store.maintain()
    # Five days back only hourly buckets remain; a quarter of an hour of a
    # constant 100 W, sampled every five minutes with a one-minute hold, is a
    # quarter of that hour's 20 Wh.
    assert store.integral(device_id, "power", start + 1800, start + 2700) == pytest.approx(
        5, abs=0.1
    )
    whole = store.integral(device_id, "power", start, clock())
    assert whole == pytest.approx(5 * 24 * 20, rel=0.01)


def test_held_value_is_split_across_minutes(store: Store, clock: FakeClock) -> None:
    device = store.upsert_device("A", "C200DC", "One")
    start = clock()
    store.write(device.id, start + 59, {"power": 3600}, {})
    store.write(device.id, start + 61, {"power": 0}, {})
    clock.advance(600)
    assert store.integral(device.id, "power", start, start + 60) == pytest.approx(1)
    assert store.integral(device.id, "power", start + 60, start + 120) == pytest.approx(1)
    store.maintain()
    assert store.integral(device.id, "power", start, start + 120) == pytest.approx(2)
    points = dict(
        (point[0], point[1])
        for point in store.history(device.id, ["power"], start, start + 120, step=60)["power"]
    )
    assert points == {int(start): 3600, int(start) + 60: 0}


def test_energy_is_the_same_before_and_after_rollup_and_pruning(
    store: Store, clock: FakeClock
) -> None:
    start = clock()
    device = store.upsert_device("A", "C200DC", "One")
    value = 10.0
    for step in range(0, 2 * DAY, 20):
        value = (value * 7 + 3) % 90
        store.write(device.id, start + step, {"power": value}, {})
    clock.advance(2 * DAY)
    before = store.integral(device.id, "power", start, clock())
    store.maintain()
    assert store.row_counts()["samples_raw"] < 2 * DAY / 20, "old raw samples were pruned"
    assert store.integral(device.id, "power", start, clock()) == pytest.approx(before, rel=1e-6)
