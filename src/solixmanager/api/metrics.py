"""Prometheus exposition of current telemetry."""

from __future__ import annotations

from collections.abc import Iterator

from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector

from ..devices import DeviceManager, DeviceState
from ..models import metric_spec

_UNIT_SUFFIX = {"W": "watts", "Wh": "watt_hours", "°C": "celsius", "%": "percent", "h": "hours"}
_LABELS = ["device", "model"]


def metric_name(key: str, unit: str) -> str:
    """Name a metric the Prometheus way, with its unit as a suffix."""
    name = key.removesuffix("_percentage") if unit == "%" else key
    suffix = _UNIT_SUFFIX.get(unit)
    return f"solix_{name}_{suffix}" if suffix else f"solix_{name}"


class TelemetryCollector(Collector):
    def __init__(self, manager: DeviceManager) -> None:
        self._manager = manager

    def collect(self) -> Iterator[Metric]:
        views = self._manager.views()
        connected = GaugeMetricFamily(
            "solix_device_connected", "1 if the device is connected", labels=_LABELS
        )
        updated = GaugeMetricFamily(
            "solix_device_last_update_timestamp_seconds",
            "Unix time of the last telemetry update",
            labels=_LABELS,
        )
        state = GaugeMetricFamily(
            "solix_device_state",
            "Current value of a non-numeric telemetry field",
            labels=[*_LABELS, "key", "value"],
        )
        gauges: dict[str, GaugeMetricFamily] = {}
        for view in views:
            labels = [view.slug, view.model]
            is_connected = view.state is DeviceState.CONNECTED
            connected.add_metric(labels, 1 if is_connected else 0)
            if view.last_update is not None:
                updated.add_metric(labels, view.last_update)
            if not is_connected:
                # Values from before a disconnect would look current to a scraper.
                continue
            for key, value in view.telemetry.items():
                spec = metric_spec(view.model, key, value)
                if spec.kind == "info" or value is None:
                    continue
                if isinstance(value, str):
                    state.add_metric([*labels, key, value], 1)
                    continue
                name = metric_name(key, spec.unit)
                if name not in gauges:
                    help_text = f"{spec.label} ({spec.unit})" if spec.unit else spec.label
                    gauges[name] = GaugeMetricFamily(name, help_text, labels=_LABELS)
                gauges[name].add_metric(labels, float(value))
        yield connected
        yield updated
        yield state
        yield from gauges.values()


def make_registry(manager: DeviceManager) -> CollectorRegistry:
    registry = CollectorRegistry()
    registry.register(TelemetryCollector(manager))
    return registry


def render(registry: CollectorRegistry) -> bytes:
    return generate_latest(registry)
