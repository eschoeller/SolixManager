"""Work out a device's physical ports from the names of its readings.

SolixBLE describes a device only through its properties; it has no list of
ports. Its naming is consistent across models, though (``usb_c2_power``,
``usb_port_c2``, ``ac_power_out``, ``solar_pv_1_power_in``), so the ports can
be read off the telemetry of any model it supports, without a table per model.
A device with none of these readings simply has no ports to show.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class _Rule:
    pattern: re.Pattern[str]
    kind: str
    label: str
    #: Reading that says whether the port is in use, if the model has one.
    status: str | None = None
    #: Way the power flows when the name alone settles it.
    direction: str | None = None


#: In display order. ``{n}`` is the port number captured from the name.
_RULES = (
    _Rule(re.compile(r"usb_c(\d+)_power"), "usb_c", "USB-C {n}", status="usb_port_c{n}"),
    _Rule(re.compile(r"usb_a(\d+)_power"), "usb_a", "USB-A {n}", status="usb_port_a{n}"),
    _Rule(re.compile(r"ac_power_out"), "ac", "AC out", status="ac_output", direction="output"),
    _Rule(re.compile(r"ac_power_in"), "ac", "AC in", direction="input"),
    _Rule(re.compile(r"dc_(\d+)_power_out"), "dc", "DC {n}", direction="output"),
    _Rule(re.compile(r"dc_power_out"), "dc", "DC out", status="dc_output", direction="output"),
    _Rule(re.compile(r"solar_pv_(\d+)_power_in"), "solar", "Solar {n}", direction="input"),
    _Rule(
        re.compile(r"solar_power_in"), "solar", "Solar in", status="solar_port", direction="input"
    ),
)

_STATUS = {"INPUT": "input", "OUTPUT": "output", "NOT_CONNECTED": "idle"}


def _direction(rule: _Rule, power: float | None, status: Any) -> str:
    """One of input, output, idle, or active when power flows an unknown way."""
    known = _STATUS.get(status) if isinstance(status, str) else None
    if known == "idle" or (known is None and not power):
        return "idle"
    return rule.direction or known or "active"


def ports(telemetry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The device's ports, in display order, each with its power and direction."""
    found: list[tuple[int, int, dict[str, Any]]] = []
    for key, value in telemetry.items():
        for order, rule in enumerate(_RULES):
            match = rule.pattern.fullmatch(key)
            if match is None:
                continue
            number = int(match.group(1)) if match.groups() else 0
            status_key = rule.status.format(n=number) if rule.status else None
            if status_key not in telemetry:
                status_key = None
            power = float(value) if isinstance(value, int | float) else None
            found.append(
                (
                    order,
                    number,
                    {
                        "id": key.removesuffix("_power"),
                        "kind": rule.kind,
                        "label": rule.label.format(n=number),
                        "power": power,
                        "direction": _direction(
                            rule, power, telemetry.get(status_key) if status_key else None
                        ),
                        "power_key": key,
                        "status_key": status_key,
                    },
                )
            )
            break
    result = [port for _, _, port in sorted(found, key=lambda item: item[:2])]
    if any(port["id"].startswith("solar_pv_") for port in result):
        # The total would repeat what the separate inputs already show.
        result = [port for port in result if port["id"] != "solar_power_in"]
    return result
