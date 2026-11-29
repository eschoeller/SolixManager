"""What this computer is called on the local network, and who is asking."""

from __future__ import annotations

import ipaddress
import socket
from functools import lru_cache

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

#: Address to listen on when other computers may connect.
ALL_INTERFACES = "0.0.0.0"


def is_ip_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def is_loopback_address(value: str) -> bool:
    """Whether a connection from this address comes from this same computer."""
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


@lru_cache(maxsize=1)
def own_names() -> frozenset[str]:
    """Names other computers may use for this one, lower-cased."""
    names: set[str] = set()
    for name in (socket.gethostname(), socket.getfqdn()):
        name = name.strip().lower().rstrip(".")
        if not name or name in LOOPBACK_HOSTS:
            continue
        names.add(name)
        short = name.split(".")[0]
        names.update({short, f"{short}.local"})
    return frozenset(names)


def primary_address() -> str | None:
    """This computer's address on the local network, if it has one.

    Asks the system which interface it would use to reach another network.
    Nothing is sent: a UDP socket only picks its route when connected.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # an address reserved for documentation
            address = str(probe.getsockname()[0])
    except OSError:
        return None
    return None if is_loopback_address(address) else address


def urls(port: int, alias: str | None = None) -> list[str]:
    """Addresses to give to another computer on the network."""
    hosts = [f"{alias.lower()}.local"] if alias else []
    hosts.append(f"{socket.gethostname().split('.')[0].lower()}.local")
    address = primary_address()
    if address:
        hosts.append(address)
    return [f"http://{host}:{port}" for host in hosts]
