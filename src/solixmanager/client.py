"""A small client for the daemon's HTTP interface, used by the command line."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .config import Config


class DaemonError(Exception):
    """The daemon refused a request; ``status`` is the HTTP status it gave."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class DaemonUnavailable(DaemonError):
    """The daemon could not be reached at all."""

    def __init__(self, message: str) -> None:
        super().__init__(503, message)


class Client:
    def __init__(self, config: Config, timeout: float = 5) -> None:
        host = config.server.host
        if host in ("0.0.0.0", "::"):
            host = "127.0.0.1"
        if ":" in host:
            host = f"[{host}]"
        self.base_url = f"http://{host}:{config.server.port}"
        self._token = config.server.token
        self._timeout = timeout

    def request(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base_url + path, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if self._token:
            request.add_header("Authorization", f"Bearer {self._token}")
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            try:
                detail = json.loads(error.read()).get("detail", error.reason)
            except (ValueError, AttributeError):
                detail = error.reason
            raise DaemonError(error.code, str(detail)) from error
        except (urllib.error.URLError, OSError) as error:
            raise DaemonUnavailable(
                f"Cannot reach the daemon at {self.base_url}. Is 'solixmanager run' running?"
            ) from error

    def pending(self) -> list[dict[str, Any]]:
        """Power stations waiting to connect; none if the daemon predates that list."""
        try:
            result: list[dict[str, Any]] = self.request("GET", "/api/v1/pending")
        except DaemonError as error:
            if error.status == 404:
                return []
            raise
        return result

    def get(self, path: str) -> Any:
        return self.request("GET", path)

    def post(self, path: str, body: Any) -> Any:
        return self.request("POST", path, body)
