"""The web interface: static files served by the daemon, with no build step."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from ..api.security import TOKEN_COOKIE

STATIC = Path(__file__).parent / "static"

#: Scripts and styles come only from this server.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "frame-ancestors 'none'"
)


def mount_web(app: FastAPI) -> None:
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(
            STATIC / "index.html",
            headers={
                "Content-Security-Policy": CONTENT_SECURITY_POLICY,
                "Cache-Control": "no-cache",
            },
        )

    @app.get("/login", include_in_schema=False)
    def login(token: str = "") -> RedirectResponse:
        """Turn a token given in the address into a cookie, then open the interface.

        The security layer has already checked the token by the time this runs.
        """
        response = RedirectResponse("/", status_code=303)
        if token:
            response.set_cookie(TOKEN_COOKIE, token, httponly=True, samesite="strict")
        return response
