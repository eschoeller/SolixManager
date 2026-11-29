"""Keeps the local interface local.

A page open in the user's browser can send requests to localhost. Checking
the Host and Origin headers stops such a page from reading telemetry or
changing device settings (DNS rebinding and cross-site requests). When the
daemon is bound beyond loopback, a token is required instead.
"""

from __future__ import annotations

import hmac
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlsplit

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})
TOKEN_COOKIE = "solixmanager_token"


def _hostname(value: str) -> str:
    """Strip the port from a Host header value."""
    if value.startswith("["):
        return value.split("]")[0] + "]"
    return value.rsplit(":", 1)[0] if ":" in value else value


class LocalOnlyMiddleware:
    def __init__(self, app: ASGIApp, token: str | None = None) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1"): value.decode("latin-1") for key, value in scope["headers"]
        }
        problem = self._check(scope, headers)
        if problem is not None:
            status, message = problem
            await JSONResponse({"detail": message}, status_code=status)(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _check(self, scope: Scope, headers: dict[str, str]) -> tuple[int, str] | None:
        host = _hostname(headers.get("host", ""))
        origin = headers.get("origin")
        if origin is not None and origin != "null":
            origin_host = urlsplit(origin).hostname or ""
            if origin_host not in LOOPBACK_HOSTS and origin_host != host.strip("[]"):
                return 403, "Cross-site requests are not allowed"
        elif origin == "null":
            return 403, "Cross-site requests are not allowed"
        if self.token is None:
            if host not in LOOPBACK_HOSTS:
                return 403, "This service only answers requests addressed to localhost"
            return None
        if not self._has_token(scope, headers):
            return 401, "A valid API token is required"
        return None

    def _has_token(self, scope: Scope, headers: dict[str, str]) -> bool:
        assert self.token is not None
        candidates = []
        authorization = headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            candidates.append(authorization[7:].strip())
        cookie = SimpleCookie(headers.get("cookie", ""))
        if TOKEN_COOKIE in cookie:
            candidates.append(cookie[TOKEN_COOKIE].value)
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        candidates.extend(query.get("token", []))
        expected = self.token.encode()
        return any(hmac.compare_digest(candidate.encode(), expected) for candidate in candidates)
