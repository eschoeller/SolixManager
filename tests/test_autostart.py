from __future__ import annotations

import plistlib
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from solixmanager.autostart import (
    LABEL,
    UNIT,
    Autostart,
    AutostartError,
    Result,
    daemon_command,
    launchd_plist,
    systemd_quote,
    systemd_unit,
)


class FakeRunner:
    def __init__(self, failing: str | None = None, output: str = "") -> None:
        self.commands: list[list[str]] = []
        self._failing = failing
        self._output = output

    def __call__(self, command: Sequence[str]) -> Result:
        self.commands.append(list(command))
        if self._failing and self._failing in command:
            return Result(1, "permission denied")
        return Result(0, self._output)


def test_daemon_command_uses_this_python(tmp_path: Path) -> None:
    assert daemon_command(None) == [sys.executable, "-m", "solixmanager", "run"]
    config = tmp_path / "my config.toml"
    command = daemon_command(config)
    assert command[3:5] == ["--config", str(config.resolve())] and command[-1] == "run"


def test_launchd_plist_restarts_after_a_crash_only(tmp_path: Path) -> None:
    plist = plistlib.loads(
        launchd_plist(["/usr/bin/python3", "-m", "solixmanager", "run"], tmp_path)
    )
    assert plist["Label"] == LABEL
    assert plist["ProgramArguments"][-1] == "run"
    assert plist["RunAtLoad"] is True
    assert plist["KeepAlive"] == {"SuccessfulExit": False}
    assert plist["StandardErrorPath"].startswith(str(tmp_path))


def test_systemd_unit_quotes_awkward_paths() -> None:
    unit = systemd_unit(["/opt/my env/bin/python", "-m", "solixmanager", "run"])
    assert 'ExecStart="/opt/my env/bin/python" "-m" "solixmanager" "run"\n' in unit
    assert "Restart=on-failure" in unit and "WantedBy=default.target" in unit


def test_systemd_unit_neutralises_expansion() -> None:
    unit = systemd_unit(["python", "--config", "/home/me/${NAME}/50%/x.toml"])
    assert '"/home/me/$${NAME}/50%%/x.toml"' in unit
    assert systemd_quote('a"b') == '"a\\"b"'
    assert systemd_quote("a\\b") == '"a\\\\b"'


def test_install_and_uninstall_on_macos(tmp_path: Path) -> None:
    runner = FakeRunner()
    autostart = Autostart(tmp_path / "logs", system="Darwin", home=tmp_path, runner=runner, uid=501)
    notes = autostart.install()
    plist_path = tmp_path / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    assert plist_path.exists() and str(plist_path) in notes[0]
    assert runner.commands == [
        ["launchctl", "bootout", f"gui/501/{LABEL}"],
        ["launchctl", "bootstrap", "gui/501", str(plist_path)],
    ]
    assert (tmp_path / "logs").is_dir()

    autostart.uninstall()
    assert not plist_path.exists()
    assert runner.commands[-1] == ["launchctl", "bootout", f"gui/501/{LABEL}"]
    assert autostart.uninstall() == ["The background service is not installed."]


def test_install_and_uninstall_on_linux(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "elsewhere"))  # must be ignored
    runner = FakeRunner()
    autostart = Autostart(tmp_path / "logs", system="Linux", home=tmp_path, runner=runner)
    notes = autostart.install(tmp_path / "config.toml")
    unit_path = tmp_path / ".config" / "systemd" / "user" / UNIT
    assert "--config" in unit_path.read_text()
    assert [command[2] for command in runner.commands] == ["daemon-reload", "enable", "restart"]
    assert any("enable-linger" in note for note in notes)

    autostart.uninstall()
    assert not unit_path.exists()
    assert ["systemctl", "--user", "disable", "--now", UNIT] in runner.commands


def test_failed_command_is_reported(tmp_path: Path) -> None:
    autostart = Autostart(
        tmp_path / "logs", system="Linux", home=tmp_path, runner=FakeRunner(failing="enable")
    )
    with pytest.raises(AutostartError, match="permission denied"):
        autostart.install()


def test_status(tmp_path: Path) -> None:
    linux = Autostart(tmp_path, system="Linux", home=tmp_path, runner=FakeRunner(output="active"))
    assert linux.status() == "not installed"
    linux.install()
    assert linux.status() == "running"

    mac = Autostart(
        tmp_path, system="Darwin", home=tmp_path, runner=FakeRunner(output="state = running"), uid=1
    )
    mac.install()
    assert mac.status() == "running"


def test_other_platforms_are_refused(tmp_path: Path) -> None:
    with pytest.raises(AutostartError, match="not supported on Windows"):
        Autostart(tmp_path, system="Windows", home=tmp_path)
