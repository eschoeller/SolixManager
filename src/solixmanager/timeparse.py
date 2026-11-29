"""Parsing of time ranges given by clients."""

from __future__ import annotations

import re
from datetime import datetime

_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_SPAN = re.compile(r"^(\d+(?:\.\d+)?)([smhdw])$")


def parse_span(text: str) -> float:
    """Parse a duration such as ``90s``, ``15m``, ``6h``, ``7d`` or ``2w`` into seconds."""
    match = _SPAN.match(text.strip().lower())
    if match is None:
        raise ValueError(f"'{text}' is not a duration; use a number and s, m, h, d or w (e.g. 6h)")
    seconds = float(match.group(1)) * _UNITS[match.group(2)]
    if seconds <= 0:
        raise ValueError("A duration must be greater than zero")
    return seconds


def parse_time(text: str) -> float:
    """Parse a Unix timestamp or an ISO 8601 date-time into Unix seconds."""
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        raise ValueError(f"'{text}' is not a Unix timestamp or ISO 8601 date-time") from None


def resolve_period(
    now: float, span: str | None, start: str | None, end: str | None, default_span: str = "6h"
) -> tuple[float, float]:
    """Turn the ``range``, ``start`` and ``end`` parameters into a period."""
    stop = parse_time(end) if end else now
    if start:
        if span:
            raise ValueError("Give either 'range' or 'start', not both")
        begin = parse_time(start)
    else:
        begin = stop - parse_span(span or default_span)
    if begin >= stop:
        raise ValueError("The start of the period must be before its end")
    return begin, stop
