from __future__ import annotations

from pathlib import Path

import pytest

from solixmanager import __version__
from solixmanager.cli import apply_run_arguments, build_parser, main
from solixmanager.config import Config


def test_version_flag_prints_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_no_arguments_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "usage: solixmanager" in capsys.readouterr().out


def test_mock_flag_disables_bluetooth(tmp_path: Path) -> None:
    args = build_parser().parse_args(
        ["run", "--mock", "2", "--database", str(tmp_path / "db.sqlite"), "--log-level", "DEBUG"]
    )
    config = apply_run_arguments(Config(), args)
    assert config.devices.mock == 2
    assert config.devices.bluetooth is False
    assert config.database_path == tmp_path / "db.sqlite"
    assert config.logging.level == "DEBUG"


def test_bad_config_file_exits_with_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--config", str(tmp_path / "missing.toml"), "run"]) == 2
    assert "not found" in capsys.readouterr().err
