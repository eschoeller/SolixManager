from __future__ import annotations

from pathlib import Path

import pytest

from solixmanager.config import Config, ConfigError, load_config, parse_config


def test_defaults_are_local_only() -> None:
    config = Config()
    assert config.server.host == "127.0.0.1"
    assert config.mcp.allow_control is False
    assert config.database_path.name == "telemetry.sqlite"


def test_missing_default_file_gives_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("solixmanager.config.default_config_path", lambda: tmp_path / "none.toml")
    assert load_config().server.port == 8377


def test_missing_explicit_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "none.toml")


def test_file_overrides_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[server]\nport = 9000\n[storage]\npath = "~/x.sqlite"\nraw_days = 2\n'
        '[devices]\nignore = ["Neighbour"]\n'
    )
    config = load_config(path)
    assert config.server.port == 9000
    assert config.storage.raw_days == 2
    assert config.database_path == Path("~/x.sqlite").expanduser()
    assert config.devices.ignore == ["Neighbour"]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"sever": {}}, "Unknown section"),
        ({"server": {"prot": 1}}, "Unknown setting"),
        ({"server": 5}, "must be a table"),
        ({"server": {"port": 0}}, "between 1 and 65535"),
        ({"server": {"host": "0.0.0.0"}}, "token is required"),
        ({"storage": {"path": 5}}, "path string"),
    ],
)
def test_invalid_configuration_is_rejected(data: dict[str, object], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_config(data)


def test_non_loopback_host_allowed_with_token() -> None:
    config = parse_config({"server": {"host": "0.0.0.0", "token": "secret"}})
    assert config.server.host == "0.0.0.0"


def test_invalid_toml_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("[server\n")
    with pytest.raises(ConfigError):
        load_config(path)
