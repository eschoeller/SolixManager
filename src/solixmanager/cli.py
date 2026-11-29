"""Command line entry point."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__
from .client import Client, DaemonError, DaemonUnavailable
from .config import Config, ConfigError, load_config, save_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="solixmanager",
        description="Local manager for Anker SOLIX power stations over Bluetooth.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", type=Path, help="configuration file to use")
    commands = parser.add_subparsers(dest="command")

    run = commands.add_parser("run", help="run the daemon in the foreground")
    run.add_argument("--mock", type=int, metavar="N", help="simulate N devices; no Bluetooth")
    run.add_argument(
        "--backfill",
        type=float,
        metavar="HOURS",
        help="give new simulated devices this much history",
    )
    run.add_argument("--no-bluetooth", action="store_true", help="do not use Bluetooth")
    run.add_argument("--database", type=Path, help="database file to use")
    run.add_argument("--log-level", help="DEBUG, INFO, WARNING or ERROR")
    run.add_argument("--port", type=int, help="port to listen on")

    commands.add_parser(
        "mcp", help="serve MCP on standard input and output, relaying to the running daemon"
    )
    service = commands.add_parser("service", help="run the daemon in the background at login")
    service.add_argument("action", choices=["install", "uninstall", "status"])
    commands.add_parser("status", help="show the state of the running daemon")
    commands.add_parser("devices", help="list devices known to the running daemon")
    network = commands.add_parser(
        "network", help="show or change whether other computers on the network can connect"
    )
    network.add_argument("action", nargs="?", choices=["status", "on", "off"], default="status")
    network.add_argument(
        "--allow-control",
        action=argparse.BooleanOptionalAction,
        help="let other computers change device settings too",
    )
    setting = commands.add_parser("set", help="change a device setting")
    setting.add_argument("device", help="device id, as shown by 'devices'")
    setting.add_argument("setting", help="setting name, e.g. display_mode")
    setting.add_argument("value", help="new value, e.g. HIGH")
    return parser


def apply_run_arguments(config: Config, args: argparse.Namespace) -> Config:
    if args.mock is not None:
        config.devices.mock = args.mock
        config.devices.bluetooth = False
    if args.backfill is not None:
        config.devices.mock_backfill_hours = args.backfill
    if args.no_bluetooth:
        config.devices.bluetooth = False
    if args.database is not None:
        config.storage.path = args.database
    if args.log_level is not None:
        config.logging.level = args.log_level
    if args.port is not None:
        config.server.port = args.port
    return config


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        config = load_config(args.config)
    except ConfigError as error:
        print(f"solixmanager: {error}", file=sys.stderr)
        return 2

    if args.command == "run":
        from .daemon import run
        from .log import setup_logging

        config = apply_run_arguments(config, args)
        setup_logging(config)
        asyncio.run(run(config))
        return 0

    if args.command == "service":
        from .autostart import Autostart, AutostartError

        try:
            autostart = Autostart(config.log_directory)
            if args.action == "install":
                print("\n".join(autostart.install(args.config)))
            elif args.action == "uninstall":
                print("\n".join(autostart.uninstall()))
            else:
                print(f"Background service: {autostart.status()}")
        except AutostartError as error:
            print(f"solixmanager: {error}", file=sys.stderr)
            return 1
        return 0

    client = Client(config)
    if args.command == "mcp":
        from .mcp_server import build_server
        from .service import RemoteService

        server = build_server(RemoteService(client), allow_control=config.mcp.allow_control)
        asyncio.run(server.run_stdio_async())
        return 0
    if args.command == "network":
        return network_command(config, client, args)
    try:
        if args.command == "status":
            print_status(client.get("/api/v1/status"))
        elif args.command == "devices":
            print_devices(client.get("/api/v1/devices"), client.pending())
        elif args.command == "set":
            path = f"/api/v1/devices/{args.device}/controls/{args.setting}"
            client.post(path, {"value": args.value})
            print(f"{args.device}: {args.setting} set to {args.value}")
    except DaemonError as error:
        print(f"solixmanager: {error}", file=sys.stderr)
        return 1
    return 0


def network_command(config: Config, client: Client, args: argparse.Namespace) -> int:
    enabled = {"on": True, "off": False}.get(args.action)
    changing = enabled is not None or args.allow_control is not None
    try:
        if changing:
            body = {"enabled": enabled, "remote_control": args.allow_control}
            state = client.post("/api/v1/system/network", body)
        else:
            state = client.get("/api/v1/system/network")
    except DaemonUnavailable:
        # Not running: record the choice for the next start.
        if enabled is not None:
            if config.server.network_locked:
                print(
                    "solixmanager: the configuration file sets the address to listen on, "
                    "so network access cannot be switched here.",
                    file=sys.stderr,
                )
                return 1
            config.server.network = enabled
        if args.allow_control is not None:
            config.server.remote_control = args.allow_control
        if changing:
            save_settings(config)
        print(
            "The daemon is not running"
            + ("; this applies when it next starts." if changing else ".")
        )
        state = {
            "enabled": config.server.network_enabled,
            "remote_control": config.server.remote_control,
            "token_required": bool(config.server.token),
            "addresses": [],
        }
    except DaemonError as error:
        print(f"solixmanager: {error}", file=sys.stderr)
        return 1
    print_network(state)
    return 0


def print_network(state: dict[str, Any]) -> None:
    if not state["enabled"]:
        print("Network access: off. Only this computer can connect.")
        return
    print("Network access: on. Other computers on the local network can view this daemon.")
    for address in state["addresses"]:
        print(f"  {address}")
    print(
        "Changing device settings from other computers: "
        + ("allowed." if state["remote_control"] else "not allowed.")
    )
    if state["token_required"]:
        print("A token is required; see [server] token in the configuration file.")
    print("Traffic is not encrypted. Use this on a network you trust, never the internet.")


def print_status(status: dict[str, Any]) -> None:
    hours, rest = divmod(int(status["uptime"]), 3600)
    print(f"SolixManager {status['version']}, up {hours}h {rest // 60}m")
    print(f"Bluetooth: {'on' if status['bluetooth'] else 'off'}")
    if status["simulated_devices"]:
        print(f"Simulated devices: {status['simulated_devices']}")
    print(f"Database: {status['database']}")
    for table, count in status["rows"].items():
        print(f"  {table}: {count:,}")


def pending_message(entry: dict[str, Any]) -> str:
    """Say in words what a found-but-unconnected power station is waiting for."""
    name = entry["name"]
    if entry["phase"] == "press_button":
        return (
            f"{name} is waiting for approval: press its Bluetooth (IoT) button once now. "
            "This is only needed the first time."
        )
    if entry["phase"] == "waiting_to_retry":
        return (
            f"{name} has not been approved yet. It will be asked again in "
            f"{entry['retry_in']} s; pressing its button also starts a new attempt."
        )
    return f"{name} was found and is connecting."


def print_devices(
    devices: list[dict[str, Any]], pending: list[dict[str, Any]] | None = None
) -> None:
    for entry in pending or []:
        print(pending_message(entry))
    if not devices:
        if not pending:
            print("No devices yet. A power station must be awake and in range to be found.")
        return
    print(f"{'ID':<14} {'MODEL':<10} {'STATE':<11} {'BATTERY':>7} {'IN':>6} {'OUT':>6}  NAME")
    for device in devices:
        telemetry = device["telemetry"]

        def cell(key: str, unit: str, telemetry: dict[str, Any] = telemetry) -> str:
            value = telemetry.get(key)
            return "-" if value is None else f"{value}{unit}"

        print(
            f"{device['id']:<14} {device['model']:<10} {device['state']:<11}"
            f" {cell('battery_percentage', '%'):>7} {cell('power_in', 'W'):>6}"
            f" {cell('power_out', 'W'):>6}  {device['name']}"
        )
