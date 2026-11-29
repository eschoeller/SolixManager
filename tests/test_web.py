from __future__ import annotations

import re
from pathlib import Path

import httpx

from solixmanager.api import create_app
from solixmanager.config import Config
from solixmanager.daemon import Daemon
from solixmanager.web import STATIC

from .conftest import FakeClock


def make_daemon(tmp_path: Path, clock: FakeClock, token: str | None = None) -> Daemon:
    config = Config()
    config.storage.path = tmp_path / "telemetry.sqlite"
    config.devices.bluetooth = False
    if token:
        config.server.host = "0.0.0.0"
        config.server.token = token
    return Daemon(config, clock=clock)


async def test_interface_and_its_assets_are_served(tmp_path: Path, clock: FakeClock) -> None:
    daemon = make_daemon(tmp_path, clock)
    transport = httpx.ASGITransport(app=create_app(daemon, manage_daemon=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8377") as client:
        page = await client.get("/")
        assert page.status_code == 200
        assert "default-src 'self'" in page.headers["content-security-policy"]
        assets = re.findall(r'(?:src|href)="(/static/[^"]+)"', page.text)
        assert len(assets) == 5
        for asset in assets:
            response = await client.get(asset)
            assert response.status_code == 200, asset
            # Or a browser keeps the old interface after an upgrade.
            assert response.headers["cache-control"] == "no-cache", asset
    daemon.store.close()


def test_page_loads_nothing_from_other_sites() -> None:
    for name in ("index.html", "app.js", "app.css"):
        text = (STATIC / name).read_text()
        assert "http://" not in text and "https://" not in text, name


def test_script_never_builds_html_from_data() -> None:
    script = (STATIC / "app.js").read_text()
    assert "innerHTML" not in script and "insertAdjacentHTML" not in script


async def test_login_turns_token_into_cookie(tmp_path: Path, clock: FakeClock) -> None:
    daemon = make_daemon(tmp_path, clock, token="s3cret")
    transport = httpx.ASGITransport(app=create_app(daemon, manage_daemon=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://10.0.0.5:8377") as client:
        assert (await client.get("/")).status_code == 401
        assert (await client.get("/login?token=wrong")).status_code == 401
        login = await client.get("/login?token=s3cret")
        assert login.status_code == 303 and login.headers["location"] == "/"
        assert "HttpOnly" in login.headers["set-cookie"]
        assert (await client.get("/")).status_code == 200, "the cookie now grants access"
    daemon.store.close()
