"""SQLite telemetry store with tiered rollups.

Three tiers hold numeric samples: raw, one-minute and one-hour. A maintenance
pass rolls completed buckets up and prunes each tier past its retention.
Queries stitch the tiers together so recent data that has not been rolled up
yet is still returned.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..models import Value

#: Samples further apart than this are a gap: a value is assumed to hold for
#: at most this long when integrating power into energy.
GAP_SECONDS = 60

DAY = 86400

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    serial TEXT NOT NULL UNIQUE,
    model TEXT NOT NULL,
    name TEXT NOT NULL,
    first_seen INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    last_update INTEGER,
    last_snapshot TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS device_addresses (
    device_id INTEGER NOT NULL REFERENCES devices(id),
    host TEXT NOT NULL,
    address TEXT NOT NULL,
    PRIMARY KEY (host, address)
);
CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,
    unit TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS samples_raw (
    device_id INTEGER NOT NULL,
    metric_id INTEGER NOT NULL,
    ts INTEGER NOT NULL,
    value REAL NOT NULL,
    PRIMARY KEY (device_id, metric_id, ts)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS rollup_1m (
    device_id INTEGER NOT NULL,
    metric_id INTEGER NOT NULL,
    bucket INTEGER NOT NULL,
    min REAL NOT NULL,
    max REAL NOT NULL,
    avg REAL NOT NULL,
    count INTEGER NOT NULL,
    integral REAL NOT NULL,
    PRIMARY KEY (device_id, metric_id, bucket)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS rollup_1h (
    device_id INTEGER NOT NULL,
    metric_id INTEGER NOT NULL,
    bucket INTEGER NOT NULL,
    min REAL NOT NULL,
    max REAL NOT NULL,
    avg REAL NOT NULL,
    count INTEGER NOT NULL,
    integral REAL NOT NULL,
    PRIMARY KEY (device_id, metric_id, bucket)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    device_id INTEGER,
    ts INTEGER NOT NULL,
    kind TEXT NOT NULL,
    key TEXT NOT NULL DEFAULT '',
    old TEXT,
    new TEXT
);
CREATE INDEX IF NOT EXISTS events_by_time ON events (ts);
"""


@dataclass
class DeviceRecord:
    id: int
    slug: str
    serial: str
    model: str
    name: str
    first_seen: int
    last_seen: int
    last_update: int | None = None
    snapshot: dict[str, Value] = field(default_factory=dict)


#: One history point: bucket start, average, minimum, maximum.
Point = tuple[int, float, float, float]


class Store:
    def __init__(
        self,
        path: Path | str,
        raw_days: float = 7,
        minute_days: float = 90,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True)
        self.raw_days = raw_days
        self.minute_days = minute_days
        self._clock = clock
        # One connection shared between the event loop and worker threads.
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(_SCHEMA)
        self._metric_ids: dict[str, int] = {
            row["key"]: row["id"] for row in self._db.execute("SELECT id, key FROM metrics")
        }

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- meta ---------------------------------------------------------------

    def _meta(self, key: str) -> int | None:
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return int(row["value"]) if row else None

    def _set_meta(self, key: str, value: int) -> None:
        self._db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    # -- devices ------------------------------------------------------------

    @staticmethod
    def _record(row: sqlite3.Row) -> DeviceRecord:
        return DeviceRecord(
            id=row["id"],
            slug=row["slug"],
            serial=row["serial"],
            model=row["model"],
            name=row["name"],
            first_seen=row["first_seen"],
            last_seen=row["last_seen"],
            last_update=row["last_update"],
            snapshot=json.loads(row["last_snapshot"]),
        )

    def upsert_device(self, serial: str, model: str, name: str) -> DeviceRecord:
        now = int(self._clock())
        with self._lock:
            row = self._db.execute("SELECT * FROM devices WHERE serial = ?", (serial,)).fetchone()
            if row is None:
                base = re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-") or "device"
                taken = {r["slug"] for r in self._db.execute("SELECT slug FROM devices")}
                slug, suffix = base, 1
                while slug in taken:
                    suffix += 1
                    slug = f"{base}-{suffix}"
                self._db.execute(
                    "INSERT INTO devices (slug, serial, model, name, first_seen, last_seen)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (slug, serial, model, name, now, now),
                )
            else:
                self._db.execute(
                    "UPDATE devices SET model = ?, name = ?, last_seen = ? WHERE id = ?",
                    (model, name, now, row["id"]),
                )
            row = self._db.execute("SELECT * FROM devices WHERE serial = ?", (serial,)).fetchone()
            return self._record(row)

    def devices(self) -> list[DeviceRecord]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM devices ORDER BY first_seen, id").fetchall()
        return [self._record(row) for row in rows]

    def device(self, slug: str) -> DeviceRecord | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM devices WHERE slug = ?", (slug,)).fetchone()
        return self._record(row) if row else None

    def set_address(self, device_id: int, host: str, address: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO device_addresses (device_id, host, address)"
                " VALUES (?, ?, ?)",
                (device_id, host, address),
            )

    def device_for_address(self, host: str, address: str) -> DeviceRecord | None:
        with self._lock:
            row = self._db.execute(
                "SELECT d.* FROM devices d JOIN device_addresses a ON a.device_id = d.id"
                " WHERE a.host = ? AND a.address = ?",
                (host, address),
            ).fetchone()
        return self._record(row) if row else None

    # -- writes -------------------------------------------------------------

    def _metric_id(self, key: str, unit: str = "") -> int:
        metric_id = self._metric_ids.get(key)
        if metric_id is None:
            cursor = self._db.execute("INSERT INTO metrics (key, unit) VALUES (?, ?)", (key, unit))
            assert cursor.lastrowid is not None
            metric_id = self._metric_ids[key] = cursor.lastrowid
        return metric_id

    def write(
        self,
        device_id: int,
        ts: float,
        samples: Mapping[str, float],
        snapshot: Mapping[str, Value],
        units: Mapping[str, str] | None = None,
    ) -> None:
        """Store one telemetry update: numeric samples plus the full snapshot."""
        when = int(ts)
        units = units or {}
        with self._lock:
            self._db.execute("BEGIN")
            self._db.executemany(
                "INSERT OR REPLACE INTO samples_raw (device_id, metric_id, ts, value)"
                " VALUES (?, ?, ?, ?)",
                [
                    (device_id, self._metric_id(key, units.get(key, "")), when, float(value))
                    for key, value in samples.items()
                ],
            )
            self._db.execute(
                "UPDATE devices SET last_update = ?, last_seen = ?, last_snapshot = ? WHERE id = ?",
                (when, when, json.dumps(snapshot), device_id),
            )
            self._db.execute("COMMIT")

    def add_event(
        self,
        device_id: int | None,
        kind: str,
        key: str = "",
        old: Value = None,
        new: Value = None,
        ts: float | None = None,
    ) -> None:
        def text(value: Value) -> str | None:
            return None if value is None else str(value)

        with self._lock:
            self._db.execute(
                "INSERT INTO events (device_id, ts, kind, key, old, new) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    device_id,
                    int(self._clock() if ts is None else ts),
                    kind,
                    key,
                    text(old),
                    text(new),
                ),
            )

    def events(
        self, device_id: int | None = None, limit: int = 100, before_id: int | None = None
    ) -> list[dict[str, Any]]:
        clauses, params = [], []
        if device_id is not None:
            clauses.append("e.device_id = ?")
            params.append(device_id)
        if before_id is not None:
            clauses.append("e.id < ?")
            params.append(before_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._db.execute(
                "SELECT e.id, e.ts, e.kind, e.key, e.old, e.new, d.slug AS device"
                f" FROM events e LEFT JOIN devices d ON d.id = e.device_id {where}"
                " ORDER BY e.id DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    # -- maintenance --------------------------------------------------------

    def maintain(self) -> None:
        """Roll completed buckets up and prune each tier past its retention."""
        now = int(self._clock())
        with self._lock:
            self._db.execute("BEGIN")
            minute_until = self._roll_minutes(now)
            hour_until = self._roll_hours(minute_until)
            if minute_until is not None:
                cutoff = min(int(now - self.raw_days * DAY), minute_until)
                self._db.execute("DELETE FROM samples_raw WHERE ts < ?", (cutoff,))
            if hour_until is not None:
                cutoff = min(int(now - self.minute_days * DAY), hour_until)
                self._db.execute("DELETE FROM rollup_1m WHERE bucket < ?", (cutoff,))
            self._db.execute(
                "DELETE FROM events WHERE ts < ?", (int(now - self.minute_days * DAY),)
            )
            self._db.execute("COMMIT")

    def _roll_minutes(self, now: int) -> int | None:
        until = self._meta("rollup_1m_until")
        if until is None:
            first = self._db.execute("SELECT MIN(ts) AS ts FROM samples_raw").fetchone()["ts"]
            if first is None:
                return None
            until = first // 60 * 60
        # Leave the newest samples alone so every rolled sample has a successor
        # to measure its duration against.
        target = (now - 2 * GAP_SECONDS) // 60 * 60
        if target > until:
            self._db.execute(
                "INSERT OR REPLACE INTO rollup_1m"
                " SELECT device_id, metric_id, ts / 60 * 60, MIN(value), MAX(value), AVG(value),"
                "        COUNT(*), SUM(value * MIN(dt, :gap)) / 3600.0"
                " FROM (SELECT device_id, metric_id, ts, value,"
                "              COALESCE(LEAD(ts) OVER (PARTITION BY device_id, metric_id"
                "                                      ORDER BY ts) - ts, :gap) AS dt"
                "       FROM samples_raw WHERE ts >= :start AND ts < :stop + 2 * :gap)"
                " WHERE ts < :stop GROUP BY 1, 2, 3",
                {"gap": GAP_SECONDS, "start": until, "stop": target},
            )
            until = target
        self._set_meta("rollup_1m_until", until)
        return until

    def _roll_hours(self, minute_until: int | None) -> int | None:
        if minute_until is None:
            return None
        until = self._meta("rollup_1h_until")
        if until is None:
            first = self._db.execute("SELECT MIN(bucket) AS b FROM rollup_1m").fetchone()["b"]
            if first is None:
                return None
            until = first // 3600 * 3600
        target = minute_until // 3600 * 3600
        if target > until:
            self._db.execute(
                "INSERT OR REPLACE INTO rollup_1h"
                " SELECT device_id, metric_id, bucket / 3600 * 3600, MIN(min), MAX(max),"
                "        SUM(avg * count) / SUM(count), SUM(count), SUM(integral)"
                " FROM rollup_1m WHERE bucket >= ? AND bucket < ? GROUP BY 1, 2, 3",
                (until, target),
            )
            until = target
        self._set_meta("rollup_1h_until", until)
        return until

    # -- queries ------------------------------------------------------------

    def _pick_tier(self, start: int, step: int, now: int) -> tuple[str, int]:
        raw_horizon = now - self.raw_days * DAY
        minute_horizon = now - self.minute_days * DAY
        if step < 60 and start >= raw_horizon:
            return "raw", max(1, step)
        if step < 3600 and start >= minute_horizon:
            return "1m", max(60, step // 60 * 60)
        return "1h", max(3600, step // 3600 * 3600)

    def _aggregate(
        self, device_id: int, metric_ids: Iterable[int], start: int, end: int, tier: str, step: int
    ) -> list[sqlite3.Row]:
        ids = ",".join(str(int(i)) for i in metric_ids)
        if not ids:
            return []
        minute_until = self._meta("rollup_1m_until") or 0
        hour_until = self._meta("rollup_1h_until") or 0
        if tier == "raw":
            minute_until = hour_until = 0
        elif tier == "1m":
            hour_until = 0
        rollup = (
            "SELECT metric_id, bucket / {step} * {step} AS b, min AS lo, max AS hi,"
            " avg * count AS total, count AS n FROM {table}"
            " WHERE device_id = {device} AND metric_id IN ({ids})"
            " AND bucket >= {lower} AND bucket < {upper}"
        )
        parts = [
            rollup.format(
                step=step,
                table="rollup_1h",
                device=device_id,
                ids=ids,
                lower=start,
                upper=min(end, hour_until),
            ),
            rollup.format(
                step=step,
                table="rollup_1m",
                device=device_id,
                ids=ids,
                lower=max(start, hour_until),
                upper=min(end, minute_until),
            ),
            f"SELECT metric_id, ts / {step} * {step} AS b, value AS lo, value AS hi,"
            f" value AS total, 1 AS n FROM samples_raw"
            f" WHERE device_id = {device_id} AND metric_id IN ({ids})"
            f" AND ts >= {max(start, minute_until)} AND ts < {end}",
        ]
        return self._db.execute(
            "SELECT metric_id, b, SUM(total) / SUM(n) AS avg, MIN(lo) AS lo, MAX(hi) AS hi"
            f" FROM ({' UNION ALL '.join(parts)}) GROUP BY metric_id, b ORDER BY b"
        ).fetchall()

    def history(
        self,
        device_id: int,
        keys: Iterable[str],
        start: float,
        end: float,
        step: int | None = None,
    ) -> dict[str, list[Point]]:
        """Return bucketed history per metric, from whichever tiers cover it."""
        begin, stop = int(start), int(end)
        wanted = list(keys)
        result: dict[str, list[Point]] = {key: [] for key in wanted}
        if stop <= begin:
            return result
        if step is None:
            step = max(1, (stop - begin) // 600)
        with self._lock:
            by_id = {self._metric_ids[key]: key for key in wanted if key in self._metric_ids}
            tier, step = self._pick_tier(begin, step, int(self._clock()))
            rows = self._aggregate(device_id, by_id, begin, stop, tier, step)
        for row in rows:
            result[by_id[row["metric_id"]]].append((row["b"], row["avg"], row["lo"], row["hi"]))
        return result

    def stats(
        self, device_id: int, key: str, start: float, end: float
    ) -> tuple[float, float, float] | None:
        """Return (average, minimum, maximum) of a metric over a period."""
        with self._lock:
            metric_id = self._metric_ids.get(key)
            if metric_id is None:
                return None
            rows = self._aggregate(device_id, [metric_id], int(start), int(end), "1h", 1 << 40)
        if not rows:
            return None
        return rows[0]["avg"], rows[0]["lo"], rows[0]["hi"]

    def integral(self, device_id: int, key: str, start: float, end: float) -> float:
        """Integrate a metric over time, in value-hours (watts give watt-hours)."""
        begin, stop = int(start), int(end)
        with self._lock:
            metric_id = self._metric_ids.get(key)
            if metric_id is None:
                return 0.0
            minute_until = self._meta("rollup_1m_until") or 0
            hour_until = self._meta("rollup_1h_until") or 0
            total = 0.0
            for table, lower, upper in (
                ("rollup_1h", begin, min(stop, hour_until)),
                ("rollup_1m", max(begin, hour_until), min(stop, minute_until)),
            ):
                row = self._db.execute(
                    f"SELECT COALESCE(SUM(integral), 0) AS total FROM {table}"
                    " WHERE device_id = ? AND metric_id = ? AND bucket >= ? AND bucket < ?",
                    (device_id, metric_id, lower, upper),
                ).fetchone()
                total += row["total"]
            row = self._db.execute(
                "SELECT COALESCE(SUM(value * MIN(dt, :gap)), 0) / 3600.0 AS total"
                " FROM (SELECT ts, value, COALESCE(LEAD(ts) OVER (ORDER BY ts) - ts, 0) AS dt"
                "       FROM samples_raw"
                "       WHERE device_id = :device AND metric_id = :metric AND ts >= :start)"
                " WHERE ts < :stop",
                {
                    "gap": GAP_SECONDS,
                    "device": device_id,
                    "metric": metric_id,
                    "start": max(begin, minute_until),
                    "stop": stop,
                },
            ).fetchone()
            return float(total + row["total"])

    def row_counts(self) -> dict[str, int]:
        with self._lock:
            return {
                table: self._db.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
                for table in ("devices", "samples_raw", "rollup_1m", "rollup_1h", "events")
            }
