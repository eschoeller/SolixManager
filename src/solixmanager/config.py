"""Configuration loading."""

from __future__ import annotations

import dataclasses
import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import platformdirs

from .network import ALL_INTERFACES, LOOPBACK_HOSTS

APP_NAME = "solixmanager"


class ConfigError(ValueError):
    """The configuration file is invalid."""


@dataclass
class ServerConfig:
    #: Address to listen on. Leave it alone and use ``network`` instead, unless
    #: the daemon must listen on one particular interface.
    host: str = "127.0.0.1"
    port: int = 8377
    #: Let other computers on the local network view this daemon.
    network: bool = False
    #: Let those other computers change device settings too.
    remote_control: bool = False
    #: Optional. When set, every request must carry it.
    token: str | None = None
    #: Announce the daemon on the network (mDNS) while network access is on.
    mdns: bool = True
    #: Also answer to this name: "solixmanager" makes it solixmanager.local.
    #: Use it on one computer only; two claiming the same name conflict.
    mdns_name: str | None = None
    #: Extra names this daemon is reached by, such as one a reverse proxy uses.
    allowed_hosts: list[str] = field(default_factory=list)

    @property
    def network_locked(self) -> bool:
        """The configuration file names an address itself, so ``network`` does not apply."""
        return self.host not in LOOPBACK_HOSTS

    @property
    def network_enabled(self) -> bool:
        return self.network or self.network_locked

    @property
    def bind_host(self) -> str:
        if self.network_locked or not self.network:
            return self.host
        return ALL_INTERFACES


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
    #: Where choices made in the interface are kept, beside the configuration file.
    settings_file: Path | None = field(default=None, repr=False)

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
    sections = {f.name: f for f in dataclasses.fields(Config) if f.name != "settings_file"}
    unknown = set(data) - set(sections)
    if unknown:
        raise ConfigError(f"Unknown section(s): {', '.join(sorted(unknown))}")
    config = Config()
    for name, value in data.items():
        if not isinstance(value, dict):
            raise ConfigError(f"[{name}] must be a table")
        setattr(config, name, _build(type(getattr(config, name)), value, name))
    alias = config.server.mdns_name
    if alias is not None and not re.fullmatch(
        r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?", alias
    ):
        raise ConfigError(
            "[server] mdns_name must be a single name of letters, digits and hyphens, "
            "without '.local'"
        )
    if not 0 < config.server.port < 65536:
        raise ConfigError("[server] port must be between 1 and 65535")
    return config


#: Settings that can be changed from the interface, by section.
SAVED_SETTINGS = {"server": ("network", "remote_control")}


def apply_saved_settings(config: Config) -> None:
    """Apply choices made in the interface; they take precedence over the file."""
    path = config.settings_file
    if path is None or not path.exists():
        return
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise ConfigError(f"{path}: {error}") from error
    for section, names in SAVED_SETTINGS.items():
        values = saved.get(section, {}) if isinstance(saved, dict) else {}
        for name in names:
            if isinstance(values.get(name), bool):
                setattr(getattr(config, section), name, values[name])


def save_settings(config: Config) -> None:
    """Remember choices made in the interface for the next start."""
    path = config.settings_file
    if path is None:
        return
    saved = {
        section: {name: getattr(getattr(config, section), name) for name in names}
        for section, names in SAVED_SETTINGS.items()
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(saved, indent=2) + "\n")
    os.replace(temporary, path)


def load_config(path: Path | None = None) -> Config:
    """Load the configuration; a missing default file means defaults."""
    explicit = path is not None
    path = path or default_config_path()
    if not path.exists():
        if explicit:
            raise ConfigError(f"Configuration file not found: {path}")
        config = Config()
    else:
        try:
            with path.open("rb") as handle:
                data = tomllib.load(handle)
        except tomllib.TOMLDecodeError as error:
            raise ConfigError(f"{path}: {error}") from error
        config = parse_config(data)
    config.settings_file = path.parent / "settings.json"
    apply_saved_settings(config)
    return config
