"""Derived figures shared by the API, the web interface and the MCP server."""

from __future__ import annotations

from typing import Any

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
