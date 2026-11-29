"""The daemon's HTTP interface."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .. import __version__, insights
from ..daemon import Daemon
from ..devices import ControlError, DeviceView
from ..devices.manager import describe
from ..store import DeviceRecord
from .metrics import make_registry, render
from .security import LocalOnlyMiddleware
from .timeparse import parse_span, resolve_period

KEEPALIVE_SECONDS = 15


class ControlRequest(BaseModel):
    value: str


def device_json(view: DeviceView, detail: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": view.slug,
        "model": view.model,
        "name": view.name,
        "state": view.state.value,
        "last_update": view.last_update,
        "telemetry": view.telemetry,
    }
    if detail:
        data["serial"] = view.serial
        data.update(describe(view))
    return data


def sse(event: dict[str, Any]) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"


async def event_stream(
    daemon: Daemon, keepalive: float = KEEPALIVE_SECONDS
) -> AsyncGenerator[str, None]:
    """Yield the current state of every device, then live updates as they happen."""
    with daemon.bus.subscribe() as queue:
        for view in daemon.manager.views():
            yield sse({"type": "device", "device": view.slug, **device_json(view)})
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), keepalive)
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            yield sse(event)


def create_app(daemon: Daemon, manage_daemon: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if manage_daemon:
            await daemon.start()
        try:
            yield
        finally:
            if manage_daemon:
                await daemon.stop()

    app = FastAPI(
        title="SolixManager",
        version=__version__,
        description="Local interface to Anker SOLIX power stations.",
        lifespan=lifespan,
    )
    app.add_middleware(LocalOnlyMiddleware, token=daemon.config.server.token)
    app.state.daemon = daemon
    registry = make_registry(daemon.manager)
    manager, store = daemon.manager, daemon.store

    def view_or_404(device: str) -> DeviceView:
        view = manager.view(device)
        if view is None:
            raise HTTPException(404, f"No device with id '{device}'")
        return view

    def record_or_404(device: str) -> DeviceRecord:
        record = manager.record(device)
        if record is None:
            raise HTTPException(404, f"No device with id '{device}'")
        return record

    def period(span: str | None, start: str | None, end: str | None) -> tuple[float, float]:
        try:
            return resolve_period(daemon.now(), span, start, end)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/status")
    def status() -> dict[str, Any]:
        return {"version": __version__, **daemon.status()}

    @app.get("/api/v1/devices")
    def devices() -> list[dict[str, Any]]:
        return [device_json(view) for view in manager.views()]

    @app.get("/api/v1/devices/{device}")
    def device_detail(device: str) -> dict[str, Any]:
        return device_json(view_or_404(device), detail=True)

    @app.get("/api/v1/devices/{device}/history")
    async def history(
        device: str,
        metrics: Annotated[str, Query(description="Comma-separated metric keys")],
        span: Annotated[str | None, Query(alias="range", description="e.g. 6h, 7d")] = None,
        start: Annotated[str | None, Query(description="Unix seconds or ISO 8601")] = None,
        end: Annotated[str | None, Query(description="Unix seconds or ISO 8601")] = None,
        step: Annotated[str | None, Query(description="Bucket size, e.g. 60s or 5m")] = None,
    ) -> dict[str, Any]:
        record = record_or_404(device)
        begin, stop = period(span, start, end)
        try:
            step_seconds = int(parse_span(step)) if step else None
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        keys = [key.strip() for key in metrics.split(",") if key.strip()]
        if not keys:
            raise HTTPException(400, "Name at least one metric")
        series = await asyncio.to_thread(store.history, record.id, keys, begin, stop, step_seconds)
        return {
            "device": device,
            "start": begin,
            "end": stop,
            "columns": ["time", "average", "minimum", "maximum"],
            "series": series,
        }

    @app.get("/api/v1/devices/{device}/summary")
    async def summary(
        device: str,
        span: Annotated[str | None, Query(alias="range")] = None,
        start: str | None = None,
        end: str | None = None,
    ) -> dict[str, Any]:
        record = record_or_404(device)
        begin, stop = period(span or (None if start else "24h"), start, end)
        return await asyncio.to_thread(insights.summary, store, record, begin, stop)

    @app.post("/api/v1/devices/{device}/controls/{name}")
    async def control(device: str, name: str, request: ControlRequest) -> dict[str, Any]:
        view_or_404(device)
        try:
            await manager.control(device, name, request.value)
        except ControlError as error:
            message = str(error)
            raise HTTPException(409 if "not connected" in message else 400, message) from error
        return {"device": device, "control": name, "value": request.value}

    @app.get("/api/v1/events")
    def events(
        device: str | None = None,
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        before: int | None = None,
    ) -> list[dict[str, Any]]:
        device_id = record_or_404(device).id if device else None
        return store.events(device_id=device_id, limit=limit, before_id=before)

    @app.get("/api/v1/stream")
    def stream() -> StreamingResponse:
        return StreamingResponse(
            event_stream(daemon),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(render(registry), media_type="text/plain; version=0.0.4; charset=utf-8")

    from ..web import mount_web

    mount_web(app)
    return app
