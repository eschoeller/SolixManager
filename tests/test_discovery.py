"""Announcing the daemon on the local network."""

from __future__ import annotations

import socket
import sys
import types
from typing import Any, ClassVar

import pytest
from zeroconf import ServiceInfo

from solixmanager import discovery
from solixmanager.config import ConfigError, ServerConfig, parse_config
from solixmanager.discovery import Advertiser, announcements
from solixmanager.network import urls


def test_announced_under_this_computers_own_name() -> None:
    web, plain = announcements(ServerConfig(port=8377), "Thisbox.lan", "192.168.1.20")
    assert web["type_"] == "_solixmanager._tcp.local." and plain["type_"] == "_http._tcp.local."
    assert web["name"] == "SolixManager on Thisbox._solixmanager._tcp.local."
    assert web["server"] == "thisbox.local." and web["port"] == 8377
    assert web["addresses"] == [socket.inet_aton("192.168.1.20")]
    assert web["properties"]["mcp"] == "/mcp"


def test_a_long_computer_name_still_makes_a_valid_service_name() -> None:
    long_name = "build-host-" + "a1b2c3d4-" * 8 + "end"
    (first, _) = announcements(ServerConfig(), long_name, "192.168.1.20")
    label = first["name"].removesuffix("._solixmanager._tcp.local.")
    assert label.startswith("SolixManager on build-host-") and len(label.encode()) <= 63
    ServiceInfo(**first)  # the library accepts it


def test_a_fixed_name_is_opt_in() -> None:
    (first, _) = announcements(ServerConfig(mdns_name="SolixManager"), "thisbox", "192.168.1.20")
    assert first["server"] == "solixmanager.local."
    assert urls(8377, "SolixManager")[0] == "http://solixmanager.local:8377"
    assert ServerConfig().mdns_name is None and ServerConfig().mdns is True


@pytest.mark.parametrize("name", ["solix.local", "two words", "-dash", ""])
def test_fixed_name_must_be_a_plain_host_name(name: str) -> None:
    with pytest.raises(ConfigError, match="mdns_name"):
        parse_config({"server": {"mdns_name": name}})


class FakeZeroconf:
    registered: ClassVar[list[Any]] = []
    closed = 0
    fail = False
    interfaces: ClassVar[list[str]] = []

    def __init__(self, interfaces: list[str]) -> None:
        FakeZeroconf.interfaces = interfaces

    async def async_register_service(self, info: Any, allow_name_change: bool = False) -> None:
        if FakeZeroconf.fail:
            raise OSError("no multicast here")
        FakeZeroconf.registered.append(info)

    async def async_unregister_all_services(self) -> None:
        FakeZeroconf.registered.clear()

    async def async_close(self) -> None:
        FakeZeroconf.closed += 1


@pytest.fixture
def fake_zeroconf(monkeypatch: pytest.MonkeyPatch) -> type[FakeZeroconf]:
    FakeZeroconf.registered, FakeZeroconf.closed, FakeZeroconf.fail = [], 0, False
    module = types.ModuleType("zeroconf.asyncio")
    module.AsyncZeroconf = FakeZeroconf  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "zeroconf.asyncio", module)
    monkeypatch.setattr(discovery, "primary_address", lambda: "192.168.1.20")
    monkeypatch.setattr(discovery.socket, "gethostname", lambda: "thisbox")
    return FakeZeroconf


async def test_announcement_goes_up_and_comes_down(fake_zeroconf: type[FakeZeroconf]) -> None:
    advertiser = Advertiser(ServerConfig(port=9000))
    assert await advertiser.start() is True
    assert [info.type for info in fake_zeroconf.registered] == list(discovery.SERVICE_TYPES)
    assert all(info.port == 9000 for info in fake_zeroconf.registered)
    assert fake_zeroconf.interfaces == ["192.168.1.20"], "not on VPNs or other interfaces"
    await advertiser.stop()
    assert fake_zeroconf.registered == [] and fake_zeroconf.closed == 1
    await advertiser.stop()  # stopping twice is harmless


async def test_failing_to_announce_never_stops_the_daemon(
    fake_zeroconf: type[FakeZeroconf], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_zeroconf.fail = True
    advertiser = Advertiser(ServerConfig())
    assert await advertiser.start() is False
    assert fake_zeroconf.closed == 1, "the half-started announcer is cleaned up"

    monkeypatch.setattr(discovery, "primary_address", lambda: None)
    assert await Advertiser(ServerConfig()).start() is False
