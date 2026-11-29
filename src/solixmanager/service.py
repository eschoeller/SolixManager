"""The operations every interface offers, in one place.

The REST API and the in-daemon MCP endpoint use :class:`LocalService`. The
stdio MCP bridge runs in a separate process, which must not open Bluetooth,
so it uses :class:`RemoteService` to ask the daemon over HTTP.
"""

from __future__ import annotations

import asyncio
import math
from typing import Any, Protocol
from urllib.parse import quote, urlencode

from . import __version__, insights
from .client import Client, DaemonError
from .daemon import Daemon
from .devices import ControlError, DeviceView
from .devices.manager import describe
from .ports import ports
from .store import DeviceRecord
from .timeparse import parse_span, resolve_period

MAX_POINTS = 5000
MAX_EVENTS = 1000


class ServiceError(Exception):
    """A request could not be carried out; ``status`` is the matching HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def device_json(view: DeviceView, detail: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": view.slug,
        "model": view.model,
        "name": view.name,
        "state": view.state.value,
        "last_update": view.last_update,
        "telemetry": view.telemetry,
        "ports": ports(view.telemetry),
    }
    if detail:
        data["serial"] = view.serial
        data.update(describe(view))
    return data


class Service(Protocol):
    async def status(self) -> dict[str, Any]: ...
    async def devices(self) -> list[dict[str, Any]]: ...
    async def device(self, device: str) -> dict[str, Any]: ...
    async def history(
        self,
        device: str,
        metrics: list[str],
        span: str | None = None,
        start: str | None = None,
        end: str | None = None,
        step: str | None = None,
        points: int | None = None,
    ) -> dict[str, Any]: ...
    async def summary(
        self, device: str, span: str | None = None, start: str | None = None, end: str | None = None
    ) -> dict[str, Any]: ...
    async def estimate(
        self, device: str, load_watts: float | None = None, hours: float | None = None
    ) -> dict[str, Any]: ...
    async def events(
        self, device: str | None = None, limit: int = 100, before: int | None = None
    ) -> list[dict[str, Any]]: ...
    async def control(self, device: str, name: str, value: str) -> dict[str, Any]: ...
    async def pending(self) -> list[dict[str, Any]]: ...
    async def retry_pending(self) -> dict[str, Any]: ...


class LocalService:
    def __init__(self, daemon: Daemon) -> None:
        self._daemon = daemon
        self._manager = daemon.manager
        self._store = daemon.store

    def _view(self, device: str) -> DeviceView:
        view = self._manager.view(device)
        if view is None:
            raise ServiceError(404, f"No device with id '{device}'")
        return view

    def _record(self, device: str) -> DeviceRecord:
        record = self._manager.record(device)
        if record is None:
            raise ServiceError(404, f"No device with id '{device}'")
        return record

    def _period(
        self, span: str | None, start: str | None, end: str | None, default: str
    ) -> tuple[float, float]:
        try:
            return resolve_period(self._daemon.now(), span, start, end, default)
        except ValueError as error:
            raise ServiceError(400, str(error)) from error

    async def status(self) -> dict[str, Any]:
        return {"version": __version__, **self._daemon.status()}

    async def devices(self) -> list[dict[str, Any]]:
        return [device_json(view) for view in self._manager.views()]

    async def device(self, device: str) -> dict[str, Any]:
        return device_json(self._view(device), detail=True)

    async def history(
        self,
        device: str,
        metrics: list[str],
        span: str | None = None,
        start: str | None = None,
        end: str | None = None,
        step: str | None = None,
        points: int | None = None,
    ) -> dict[str, Any]:
        record = self._record(device)
        begin, stop = self._period(span, start, end, "6h")
        keys = [key.strip() for key in metrics if key.strip()]
        if not keys:
            raise ServiceError(400, "Name at least one metric")
        if points is not None and not 1 <= points <= MAX_POINTS:
            raise ServiceError(400, f"points must be between 1 and {MAX_POINTS}")
        step_seconds: int | None = None
        try:
            if step:
                step_seconds = int(parse_span(step))
            elif points:
                step_seconds = max(1, int((stop - begin) // points))
        except ValueError as error:
            raise ServiceError(400, str(error)) from error
        series = await asyncio.to_thread(
            self._store.history, record.id, keys, begin, stop, step_seconds
        )
        return {
            "device": device,
            "start": begin,
            "end": stop,
            "columns": ["time", "average", "minimum", "maximum"],
            "series": series,
        }

    async def summary(
        self, device: str, span: str | None = None, start: str | None = None, end: str | None = None
    ) -> dict[str, Any]:
        record = self._record(device)
        begin, stop = self._period(span, start, end, "24h")
        return await asyncio.to_thread(insights.summary, self._store, record, begin, stop)

    async def estimate(
        self, device: str, load_watts: float | None = None, hours: float | None = None
    ) -> dict[str, Any]:
        view, record = self._view(device), self._record(device)
        if load_watts is not None and not (math.isfinite(load_watts) and load_watts >= 0):
            raise ServiceError(400, "load_watts must be a number that is not negative")
        if hours is not None and not (math.isfinite(hours) and hours > 0):
            raise ServiceError(400, "hours must be a number greater than zero")
        return await asyncio.to_thread(
            insights.estimate, self._store, record, view, self._daemon.now(), load_watts, hours
        )

    async def events(
        self, device: str | None = None, limit: int = 100, before: int | None = None
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= MAX_EVENTS:
            raise ServiceError(400, f"limit must be between 1 and {MAX_EVENTS}")
        device_id = self._record(device).id if device else None
        return self._store.events(device_id=device_id, limit=limit, before_id=before)

    async def control(self, device: str, name: str, value: str) -> dict[str, Any]:
        self._view(device)
        try:
            await self._manager.control(device, name, value)
        except ControlError as error:
            message = str(error)
            raise ServiceError(409 if "not connected" in message else 400, message) from error
        return {"device": device, "control": name, "value": value}

    async def pending(self) -> list[dict[str, Any]]:
        return self._daemon.pending()

    async def retry_pending(self) -> dict[str, Any]:
        self._daemon.retry_pending()
        return {"retrying": True}


class RemoteService:
    """The same operations, carried out by a running daemon over HTTP."""

    def __init__(self, client: Client) -> None:
        self._client = client

    async def _call(self, method: str, path: str, body: Any = None, **query: Any) -> Any:
        params = {key: value for key, value in query.items() if value is not None}
        if params:
            path = f"{path}?{urlencode(params)}"
        try:
            return await asyncio.to_thread(self._client.request, method, path, body)
        except DaemonError as error:
            raise ServiceError(error.status, str(error)) from error

    async def status(self) -> dict[str, Any]:
        result: dict[str, Any] = await self._call("GET", "/api/v1/status")
        return result

    async def devices(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = await self._call("GET", "/api/v1/devices")
        return result

    async def device(self, device: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._call("GET", f"/api/v1/devices/{quote(device)}")
        return result

    async def history(
        self,
        device: str,
        metrics: list[str],
        span: str | None = None,
        start: str | None = None,
        end: str | None = None,
        step: str | None = None,
        points: int | None = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = await self._call(
            "GET",
            f"/api/v1/devices/{quote(device)}/history",
            metrics=",".join(metrics),
            range=span,
            start=start,
            end=end,
            step=step,
            points=points,
        )
        return result

    async def summary(
        self, device: str, span: str | None = None, start: str | None = None, end: str | None = None
    ) -> dict[str, Any]:
        result: dict[str, Any] = await self._call(
            "GET", f"/api/v1/devices/{quote(device)}/summary", range=span, start=start, end=end
        )
        return result

    async def estimate(
        self, device: str, load_watts: float | None = None, hours: float | None = None
    ) -> dict[str, Any]:
        result: dict[str, Any] = await self._call(
            "GET", f"/api/v1/devices/{quote(device)}/estimate", load_watts=load_watts, hours=hours
        )
        return result

    async def events(
        self, device: str | None = None, limit: int = 100, before: int | None = None
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = await self._call(
            "GET", "/api/v1/events", device=device, limit=limit, before=before
        )
        return result

    async def control(self, device: str, name: str, value: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._call(
            "POST", f"/api/v1/devices/{quote(device)}/controls/{quote(name)}", {"value": value}
        )
        return result

    async def pending(self) -> list[dict[str, Any]]:
        try:
            return await asyncio.to_thread(self._client.pending)
        except DaemonError as error:
            raise ServiceError(error.status, str(error)) from error

    async def retry_pending(self) -> dict[str, Any]:
        result: dict[str, Any] = await self._call("POST", "/api/v1/pending/retry", {})
        return result
