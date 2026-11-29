"""MCP server: lets AI agents read telemetry and, if allowed, change settings."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Annotated, Any, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from starlette.routing import BaseRoute

from . import __version__
from .config import Config
from .service import Service, ServiceError

INSTRUCTIONS = """\
SolixManager reads Anker SOLIX power stations over Bluetooth and keeps their \
telemetry history. Start with list_devices to get device ids. get_status shows \
every current reading with its unit and key; use those keys with query_history. \
Power is in watts, energy in watt-hours, battery level in percent. A device \
whose state is not "connected" only has its last known reading."""

Device = Annotated[str, Field(description="Device id from list_devices, e.g. 'c200dc'")]
Period = Annotated[
    str, Field(description="How far back to look, ending now: e.g. '30m', '6h', '7d', '4w'")
]


_T = TypeVar("_T")


async def _relay(call: Awaitable[_T]) -> _T:
    """Pass a refused request on to the agent with its explanation intact."""
    try:
        return await call
    except ServiceError as error:
        raise ToolError(error.message) from error


class _StrictServer(MCPServer):
    """Refuses arguments a tool does not have.

    Left alone, a misspelt argument is dropped and the tool answers with its
    default, such as a different period from the one the agent asked about.
    """

    async def call_tool(
        self, name: str, arguments: dict[str, Any], *args: Any, **kwargs: Any
    ) -> Any:
        for tool in await self.list_tools():
            if tool.name == name:
                known = sorted(tool.input_schema.get("properties", {}))
                unknown = sorted(set(arguments) - set(known))
                if unknown:
                    raise ToolError(
                        f"{name} has no argument {', '.join(repr(key) for key in unknown)}. "
                        f"Its arguments are: {', '.join(known) or 'none'}."
                    )
        return await super().call_tool(name, arguments, *args, **kwargs)


def build_server(service: Service, allow_control: bool = False) -> MCPServer:
    server = _StrictServer(name="solixmanager", instructions=INSTRUCTIONS, version=__version__)

    @server.tool()
    async def list_devices() -> dict[str, Any]:
        """List every known power station with its connection state and latest readings.

        "pending" lists power stations that were found but are not connected yet. One
        whose phase is "press_button" needs a person to press its Bluetooth (IoT)
        button once to approve this computer; tell the user that.
        """
        return {
            "devices": await _relay(service.devices()),
            "pending": await _relay(service.pending()),
        }

    @server.tool()
    async def get_status(device: Device) -> dict[str, Any]:
        """Get one power station's current readings, each with its key, label and unit,
        plus the settings that can be changed and their current values."""
        return await _relay(service.device(device))

    @server.tool()
    async def query_history(
        device: Device,
        metrics: Annotated[
            list[str],
            Field(description="Metric keys from get_status, e.g. ['power_out', 'power_in']"),
        ],
        period: Period = "6h",
        points: Annotated[
            int, Field(ge=1, le=1000, description="Roughly how many points to return per metric")
        ] = 60,
    ) -> dict[str, Any]:
        """Get the history of one or more numeric metrics over a period.

        Each point is [unix time, average, minimum, maximum] for its time bucket.
        Buckets with no data (device asleep or out of range) are absent.
        """
        return await _relay(service.history(device, metrics, span=period, points=points))

    @server.tool()
    async def get_summary(device: Device, period: Period = "24h") -> dict[str, Any]:
        """Summarise a period: energy in, out and from solar in watt-hours, and the
        average, minimum and maximum of battery level, power and temperature."""
        return await _relay(service.summary(device, span=period))

    @server.tool()
    async def estimate_runtime(
        device: Device,
        load_watts: Annotated[
            float | None,
            Field(ge=0, description="Planned load in watts; omit to use the recent actual load"),
        ] = None,
        hours: Annotated[
            float | None,
            Field(
                gt=0, description="How long the load must run; omit to just get time until empty"
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Estimate how long the battery will last, optionally under a planned load.

        Use this to decide whether a job can run on battery: give its expected
        draw as load_watts and its duration as hours, and read can_sustain and
        ending_battery_percentage. Read the returned assumptions before relying on it.
        """
        return await _relay(service.estimate(device, load_watts, hours))

    @server.tool()
    async def list_events(
        device: Annotated[str | None, Field(description="Limit to one device id")] = None,
        limit: Annotated[int, Field(ge=1, le=500)] = 50,
    ) -> dict[str, Any]:
        """List recent events, newest first: connections and disconnections, state
        changes such as charging starting or a port being used, and settings changed."""
        return {"events": await _relay(service.events(device, limit))}

    if allow_control:

        @server.tool()
        async def change_setting(
            device: Device,
            setting: Annotated[str, Field(description="Setting name from get_status controls")],
            value: Annotated[str, Field(description="One of that setting's listed options")],
        ) -> dict[str, Any]:
            """Change a setting on a power station. This acts on the real device.

            Only use it when the user has asked for this specific change.
            """
            return await _relay(service.control(device, setting, value))

    return server


def http_routes(server: MCPServer, config: Config) -> list[BaseRoute]:
    """Routes that serve the MCP endpoint at /mcp inside the daemon's own app."""
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        # The daemon's own middleware already enforces local-only access or a token.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return list(app.routes)
