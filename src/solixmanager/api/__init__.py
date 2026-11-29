"""The daemon's HTTP interface."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Annotated, Any

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from .. import __version__
from ..daemon import Daemon
from ..service import LocalService, ServiceError, device_json
from .metrics import make_registry, render
from .security import AccessMiddleware

KEEPALIVE_SECONDS = 15


class ControlRequest(BaseModel):
    value: str


class NetworkRequest(BaseModel):
    enabled: bool | None = None
    remote_control: bool | None = None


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
    from ..mcp_server import build_server, http_routes

    service = LocalService(daemon)
    mcp_server = build_server(service, allow_control=daemon.config.mcp.allow_control)
    mcp_routes = http_routes(mcp_server, daemon.config)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(mcp_server.session_manager.run())
            if manage_daemon:
                await daemon.start()
                stack.push_async_callback(daemon.stop)
            yield

    app = FastAPI(
        title="SolixManager",
        version=__version__,
        description="Local interface to Anker SOLIX power stations.",
        lifespan=lifespan,
    )
    app.add_middleware(AccessMiddleware, server=daemon.config.server)
    app.state.daemon = daemon
    app.state.mcp_server = mcp_server
    registry = make_registry(daemon.manager)

    @app.exception_handler(ServiceError)
    async def service_error(request: Request, error: ServiceError) -> JSONResponse:
        return JSONResponse({"detail": error.message}, status_code=error.status)

    @app.get("/api/v1/status")
    async def status() -> dict[str, Any]:
        return await service.status()

    @app.get("/api/v1/devices")
    async def devices() -> list[dict[str, Any]]:
        return await service.devices()

    @app.get("/api/v1/devices/{device}")
    async def device_detail(device: str) -> dict[str, Any]:
        return await service.device(device)

    @app.get("/api/v1/devices/{device}/history")
    async def history(
        device: str,
        metrics: Annotated[str, Query(description="Comma-separated metric keys")],
        span: Annotated[str | None, Query(alias="range", description="e.g. 6h, 7d")] = None,
        start: Annotated[str | None, Query(description="Unix seconds or ISO 8601")] = None,
        end: Annotated[str | None, Query(description="Unix seconds or ISO 8601")] = None,
        step: Annotated[str | None, Query(description="Bucket size, e.g. 60s or 5m")] = None,
        points: Annotated[int | None, Query(description="Aim for this many points")] = None,
    ) -> dict[str, Any]:
        return await service.history(device, metrics.split(","), span, start, end, step, points)

    @app.get("/api/v1/devices/{device}/summary")
    async def summary(
        device: str,
        span: Annotated[str | None, Query(alias="range")] = None,
        start: str | None = None,
        end: str | None = None,
    ) -> dict[str, Any]:
        return await service.summary(device, span, start, end)

    @app.get("/api/v1/devices/{device}/estimate")
    async def estimate(
        device: str,
        load_watts: Annotated[float | None, Query(description="Planned load")] = None,
        hours: Annotated[float | None, Query(description="How long it must last")] = None,
    ) -> dict[str, Any]:
        return await service.estimate(device, load_watts, hours)

    @app.post("/api/v1/devices/{device}/controls/{name}")
    async def control(device: str, name: str, request: ControlRequest) -> dict[str, Any]:
        return await service.control(device, name, request.value)

    @app.get("/api/v1/system/network")
    async def network() -> dict[str, Any]:
        """Whether other computers on the network may view and control this daemon."""
        return await service.network()

    @app.post("/api/v1/system/network")
    async def set_network(body: NetworkRequest) -> dict[str, Any]:
        """Switch network access. Only accepted from the computer the daemon runs on."""
        return await service.set_network(body.enabled, body.remote_control)

    @app.get("/api/v1/pending")
    async def pending() -> list[dict[str, Any]]:
        """Power stations found but not connected yet, such as ones awaiting approval."""
        return await service.pending()

    @app.post("/api/v1/pending/retry")
    async def retry_pending() -> dict[str, Any]:
        return await service.retry_pending()

    @app.get("/api/v1/events")
    async def events(
        device: str | None = None,
        limit: int = 100,
        before: int | None = None,
    ) -> list[dict[str, Any]]:
        return await service.events(device, limit, before)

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

    app.router.routes.extend(mcp_routes)

    from ..web import mount_web

    mount_web(app)
    return app
