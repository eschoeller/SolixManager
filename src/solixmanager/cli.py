"""Command line entry point."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .config import Config, ConfigError, load_config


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
    run.add_argument("--no-bluetooth", action="store_true", help="do not use Bluetooth")
    run.add_argument("--database", type=Path, help="database file to use")
    run.add_argument("--log-level", help="DEBUG, INFO, WARNING or ERROR")
    return parser


def apply_run_arguments(config: Config, args: argparse.Namespace) -> Config:
    if args.mock is not None:
        config.devices.mock = args.mock
        config.devices.bluetooth = False
    if args.no_bluetooth:
        config.devices.bluetooth = False
    if args.database is not None:
        config.storage.path = args.database
    if args.log_level is not None:
        config.logging.level = args.log_level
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
