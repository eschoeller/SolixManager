"""Derived figures shared by the API, the web interface and the MCP server."""

from __future__ import annotations

import math
from typing import Any

from .devices import DeviceState, DeviceView
from .models import descriptor_for
from .store import DeviceRecord, Store


def _stats(
    store: Store, device_id: int, key: str, start: float, end: float
) -> dict[str, float] | None:
    stats = store.stats(device_id, key, start, end)
    if stats is None:
        return None
    average, low, high = stats
    return {"average": round(average, 2), "minimum": low, "maximum": high}


def summary(store: Store, record: DeviceRecord, start: float, end: float) -> dict[str, Any]:
    """Summarise a device over a period: energy moved and the ranges it stayed in."""

    def energy(key: str) -> float:
        return round(store.integral(record.id, key, start, end), 2)

    energy_in, energy_out = energy("power_in"), energy("power_out")
    return {
        "device": record.slug,
        "start": start,
        "end": end,
        "energy_in_wh": energy_in,
        "energy_out_wh": energy_out,
        "energy_net_wh": round(energy_in - energy_out, 2),
        "solar_energy_wh": energy("solar_power_in"),
        "battery_percentage": _stats(store, record.id, "battery_percentage", start, end),
        "power_in_w": _stats(store, record.id, "power_in", start, end),
        "power_out_w": _stats(store, record.id, "power_out", start, end),
        "temperature": _stats(store, record.id, "temperature", start, end),
    }


#: Recent power is averaged over this long to smooth out momentary changes.
RECENT_SECONDS = 900


def _number(value: object) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def estimate(
    store: Store,
    record: DeviceRecord,
    view: DeviceView,
    now: float,
    load_watts: float | None = None,
    hours: float | None = None,
) -> dict[str, Any]:
    """Estimate how long the battery lasts, optionally under a planned load.

    With ``load_watts`` the planned load replaces the recent output. With
    ``hours`` the result also says whether that load can be carried that long.
    """
    telemetry = view.telemetry
    percent = _number(telemetry.get("battery_percentage"))
    descriptor = descriptor_for(view.model)
    capacity = descriptor.capacity_wh if descriptor else None
    result: dict[str, Any] = {
        "device": record.slug,
        "connected": view.state is DeviceState.CONNECTED,
        "reading_age_seconds": None if view.last_update is None else round(now - view.last_update),
    }
    if percent is None or not 0 <= percent <= 100:
        return {
            **result,
            "available": False,
            "reason": "This device is not reporting a usable battery level.",
        }
    if capacity is None:
        return {
            **result,
            "available": False,
            "battery_percentage": percent,
            "reason": f"SolixManager does not know the battery capacity of the {view.model}.",
        }

    def recent(key: str) -> float:
        stats = store.stats(record.id, key, now - RECENT_SECONDS, now)
        if stats is not None:
            return stats[0]
        return _number(telemetry.get(key)) or 0.0

    stored = capacity * percent / 100
    power_in, recent_out = recent("power_in"), recent("power_out")
    load = recent_out if load_watts is None else load_watts
    net = power_in - load
    result.update(
        {
            "available": True,
            "battery_percentage": percent,
            "battery_capacity_wh": capacity,
            "stored_energy_wh": round(stored, 1),
            "recent_power_in_w": round(power_in, 1),
            "recent_power_out_w": round(recent_out, 1),
            "assumed_load_w": round(load, 1),
            "net_power_w": round(net, 1),
            "hours_until_empty": round(stored / -net, 2) if net < 0 else None,
            "hours_until_full": round((capacity - stored) / net, 2) if net > 0 else None,
            "assumptions": (
                "Uses the model's nominal capacity; a worn battery holds less. Input stays "
                "at its average of the last 15 minutes, the load is constant, and conversion "
                "losses are ignored, so real runtime will be somewhat shorter."
            ),
        }
    )
    if hours is not None:
        ending = min(capacity, stored + net * hours)
        result.update(
            {
                "planned_hours": hours,
                "energy_needed_wh": round(load * hours, 1),
                "can_sustain": ending >= 0,
                "ending_battery_percentage": round(max(0.0, ending) / capacity * 100, 1),
            }
        )
    if not result["connected"]:
        result["warning"] = "The device is not connected; this uses its last known reading."
    return result
