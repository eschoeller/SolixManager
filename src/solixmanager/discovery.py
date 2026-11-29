"""Announces the daemon on the local network (mDNS / DNS-SD, "Bonjour").

Only while network access is on. Other computers can then find it without
being told an address: it appears to service browsers as ``_solixmanager._tcp``
and, for web browsers that list local sites, ``_http._tcp``.

The daemon is announced under this computer's own name, which the operating
system already answers for. A fixed extra name (``mdns_name``) is opt-in,
because two computers claiming the same name would conflict.
"""

from __future__ import annotations

import logging
import socket
from typing import Any

from . import __version__
from .config import ServerConfig
from .network import primary_address

_LOGGER = logging.getLogger(__name__)

SERVICE_TYPES = ("_solixmanager._tcp.local.", "_http._tcp.local.")

#: Longest name DNS allows for one label.
MAX_LABEL_BYTES = 63


def announcements(server: ServerConfig, hostname: str, address: str) -> list[dict[str, Any]]:
    """What to announce: one entry per service type, as ServiceInfo arguments."""
    host = hostname.split(".")[0]
    name = (server.mdns_name or host).lower()
    # A service name may be 63 bytes at most; some computers have long names.
    label = f"SolixManager on {host}".encode()[:MAX_LABEL_BYTES].decode(errors="ignore").rstrip()
    return [
        {
            "type_": service_type,
            "name": f"{label}.{service_type}",
            "port": server.port,
            "addresses": [socket.inet_aton(address)],
            # With mdns_name set this also makes "<mdns_name>.local" resolve here.
            "server": f"{name}.local.",
            "properties": {"version": __version__, "path": "/", "api": "/api/v1", "mcp": "/mcp"},
        }
        for service_type in SERVICE_TYPES
    ]


class Advertiser:
    """Keeps the announcement up while it is started. Failing to announce is never fatal."""

    def __init__(self, server: ServerConfig) -> None:
        self._server = server
        self._zeroconf: Any = None
        self._infos: list[Any] = []

    async def start(self) -> bool:
        address = primary_address()
        if address is None:
            _LOGGER.info("No network address found; not announcing on the network")
            return False
        try:
            from zeroconf import ServiceInfo
            from zeroconf.asyncio import AsyncZeroconf

            # Only on the interface that faces the local network: not on VPNs or
            # container bridges, where it has no business and may not be allowed.
            self._zeroconf = AsyncZeroconf(interfaces=[address])
            self._infos = [
                ServiceInfo(**arguments)
                for arguments in announcements(self._server, socket.gethostname(), address)
            ]
            for info in self._infos:
                await self._zeroconf.async_register_service(info, allow_name_change=True)
        except Exception as error:
            _LOGGER.warning("Could not announce on the network (%s); continuing without", error)
            await self.stop()
            return False
        _LOGGER.info("Announcing on the network as %s", self._infos[0].server.rstrip("."))
        return True

    async def stop(self) -> None:
        zeroconf, self._zeroconf, self._infos = self._zeroconf, None, []
        if zeroconf is None:
            return
        try:
            await zeroconf.async_unregister_all_services()
            await zeroconf.async_close()
        except Exception:
            _LOGGER.debug("Withdrawing the network announcement failed", exc_info=True)
