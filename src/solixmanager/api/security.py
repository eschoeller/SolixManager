"""Decides which requests the daemon answers.

Three things are checked, none of which needs a password:

* **The name the request was addressed to.** A page open in the user's
  browser can send requests to this daemon. Answering only to this computer's
  own names and addresses stops such a page from reaching it under a name of
  its own (DNS rebinding).
* **Where a browser request came from.** A page from another site may not
  call the daemon (cross-site requests).
* **Whether the caller is this computer.** Other computers are answered only
  when network access is on, and are marked as remote so that the service can
  refuse to change device settings for them.

A token is an optional extra on top, for a network that is not fully trusted.
Traffic is not encrypted either way: this is for a local network, never the
internet.
"""

from __future__ import annotations

import hmac
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlsplit

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from ..config import ServerConfig
from ..network import LOOPBACK_HOSTS, is_ip_address, is_loopback_address, own_names
from ..service import REMOTE_CLIENT

TOKEN_COOKIE = "solixmanager_token"


def _hostname(value: str) -> str:
    """The host part of a Host header value: no port, no brackets, lower case."""
    if value.startswith("["):
        return value[1:].split("]")[0].lower()
    return (value.rsplit(":", 1)[0] if ":" in value else value).lower()


class AccessMiddleware:
    def __init__(self, app: ASGIApp, server: ServerConfig) -> None:
        self.app = app
        self.server = server

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1"): value.decode("latin-1") for key, value in scope["headers"]
        }
        client = scope.get("client")
        remote = client is None or not is_loopback_address(client[0])
        problem = self._check(scope, headers, remote)
        if problem is not None:
            status, message = problem
            await JSONResponse({"detail": message}, status_code=status)(scope, receive, send)
            return
        marker = REMOTE_CLIENT.set(remote)
        try:
            await self.app(scope, receive, send)
        finally:
            REMOTE_CLIENT.reset(marker)

    def _addressed_to_us(self, host: str) -> bool:
        if host in LOOPBACK_HOSTS:
            return True
        if not self.server.network_enabled:
            return False
        # A numeric address cannot be pointed somewhere else by a hostile DNS
        # server, which is the attack this check exists for.
        allowed = {name.lower() for name in self.server.allowed_hosts}
        if self.server.mdns_name:
            allowed.add(f"{self.server.mdns_name.lower()}.local")
        return is_ip_address(host) or host in own_names() or host in allowed

    def _check(self, scope: Scope, headers: dict[str, str], remote: bool) -> tuple[int, str] | None:
        if remote and not self.server.network_enabled:
            return 403, "Access from other computers is turned off"
        host = _hostname(headers.get("host", ""))
        if not self._addressed_to_us(host):
            if not self.server.network_enabled:
                return 403, "This service only answers requests addressed to localhost"
            return 403, (
                f"This service does not answer to the name '{host}'. "
                "Add it to allowed_hosts under [server] if it should."
            )
        origin = headers.get("origin")
        if origin == "null":
            return 403, "Cross-site requests are not allowed"
        if origin is not None:
            origin_host = (urlsplit(origin).hostname or "").lower()
            if origin_host not in LOOPBACK_HOSTS and origin_host != host:
                return 403, "Cross-site requests are not allowed"
        if self.server.token and not self._has_token(scope, headers):
            return 401, "A valid API token is required"
        return None

    def _has_token(self, scope: Scope, headers: dict[str, str]) -> bool:
        assert self.server.token is not None
        candidates = []
        authorization = headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            candidates.append(authorization[7:].strip())
        cookie = SimpleCookie(headers.get("cookie", ""))
        if TOKEN_COOKIE in cookie:
            candidates.append(cookie[TOKEN_COOKIE].value)
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        candidates.extend(query.get("token", []))
        expected = self.server.token.encode()
        return any(hmac.compare_digest(candidate.encode(), expected) for candidate in candidates)
