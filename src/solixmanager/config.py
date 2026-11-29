"""Configuration loading."""

from __future__ import annotations

import dataclasses
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import platformdirs

APP_NAME = "solixmanager"


class ConfigError(ValueError):
    """The configuration file is invalid."""


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8377
    token: str | None = None


@dataclass
class StorageConfig:
    path: Path | None = None
    raw_days: float = 7
    minute_days: float = 90
    maintenance_interval: float = 60


@dataclass
class DevicesConfig:
    mock: int = 0
    mock_interval: float = 10
    mock_backfill_hours: float = 0
    bluetooth: bool = True
    ignore: list[str] = field(default_factory=list)
    #: Back-to-back attempts made while a power station waits for its button.
    confirm_attempts: int = 6
    #: Connect through the older handshake, which needs no button press, if
    #: nobody presses the button during those attempts.
    legacy_fallback: bool = False


@dataclass
class LoggingConfig:
    level: str = "INFO"
    ble_level: str = "CRITICAL"
    file: bool = True
    json: bool = False
    directory: Path | None = None


@dataclass
class McpConfig:
    allow_control: bool = False


@dataclass
class Config:
    server: ServerConfig = field(default_factory=ServerConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    devices: DevicesConfig = field(default_factory=DevicesConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    mcp: McpConfig = field(default_factory=McpConfig)

    @property
    def database_path(self) -> Path:
        return self.storage.path or default_data_dir() / "telemetry.sqlite"

    @property
    def log_directory(self) -> Path:
        return self.logging.directory or Path(platformdirs.user_log_dir(APP_NAME))


def default_config_path() -> Path:
    return Path(platformdirs.user_config_dir(APP_NAME)) / "config.toml"


def default_data_dir() -> Path:
    return Path(platformdirs.user_data_dir(APP_NAME))


def _build(cls: type[Any], data: dict[str, Any], section: str) -> Any:
    fields = {f.name: f for f in dataclasses.fields(cls)}
    unknown = set(data) - set(fields)
    if unknown:
        raise ConfigError(f"Unknown setting(s) in [{section}]: {', '.join(sorted(unknown))}")
    values: dict[str, Any] = {}
    for name, value in data.items():
        if "Path" in str(fields[name].type):
            if not isinstance(value, str):
                raise ConfigError(f"[{section}] {name} must be a path string")
            value = Path(value).expanduser()
        values[name] = value
    return cls(**values)


def parse_config(data: dict[str, Any]) -> Config:
    sections = {f.name: f for f in dataclasses.fields(Config)}
    unknown = set(data) - set(sections)
    if unknown:
        raise ConfigError(f"Unknown section(s): {', '.join(sorted(unknown))}")
    config = Config()
    for name, value in data.items():
        if not isinstance(value, dict):
            raise ConfigError(f"[{name}] must be a table")
        setattr(config, name, _build(type(getattr(config, name)), value, name))
    if not 0 < config.server.port < 65536:
        raise ConfigError("[server] port must be between 1 and 65535")
    if config.server.host not in ("127.0.0.1", "localhost", "::1") and not config.server.token:
        raise ConfigError("[server] token is required when host is not a loopback address")
    return config


def load_config(path: Path | None = None) -> Config:
    """Load the configuration; a missing default file means defaults."""
    explicit = path is not None
    path = path or default_config_path()
    if not path.exists():
        if explicit:
            raise ConfigError(f"Configuration file not found: {path}")
        return Config()
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path}: {error}") from error
    return parse_config(data)
