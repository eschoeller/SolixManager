"""Per-model descriptions of metrics and settings.

SolixBLE exposes telemetry as properties and settings as methods with no
metadata. A descriptor adds units, labels and the allowed values of settings.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

Value = float | int | str | bool | None


@dataclass(frozen=True)
class MetricSpec:
    key: str
    label: str
    unit: str = ""
    #: "gauge" is numeric and stored as history; "state" and "info" keep only
    #: the latest value, and a change of "state" is recorded as an event.
    kind: str = "gauge"


@dataclass(frozen=True)
class ControlSpec:
    name: str
    label: str
    #: Telemetry key that reflects this setting.
    state_key: str
    #: Option name to the telemetry value it produces.
    options: Mapping[str, Value]
    #: Option name to the SolixBLE method that applies it (no arguments).
    methods: Mapping[str, str] = field(default_factory=dict)
    #: SolixBLE method taking a member of ``enum``, named after the option.
    method: str | None = None
    #: Name of the SolixBLE type holding the options. Several names are tried
    #: in order, for a type that was renamed between library versions.
    enum: str | tuple[str, ...] | None = None


@dataclass(frozen=True)
class ModelDescriptor:
    model: str
    label: str
    metrics: tuple[MetricSpec, ...]
    controls: tuple[ControlSpec, ...] = ()
    #: Nominal battery capacity, for runtime estimates.
    capacity_wh: float | None = None

    def metric(self, key: str) -> MetricSpec | None:
        return next((m for m in self.metrics if m.key == key), None)

    def control(self, name: str) -> ControlSpec | None:
        return next((c for c in self.controls if c.name == name), None)


def _registry() -> dict[str, ModelDescriptor]:
    from .c200dc import C200DC

    return {d.model: d for d in (C200DC,)}


def descriptor_for(model: str) -> ModelDescriptor | None:
    return _registry().get(model)


def metric_spec(model: str, key: str, value: Value = None) -> MetricSpec:
    """Return the spec for a metric, inferring one for an undescribed model."""
    descriptor = descriptor_for(model)
    spec = descriptor.metric(key) if descriptor else None
    if spec is not None:
        return spec
    numeric = isinstance(value, int | float) and not isinstance(value, bool)
    return MetricSpec(key, key.replace("_", " ").capitalize(), kind="gauge" if numeric else "state")
