"""Registers the daemon to start at login: launchd on macOS, systemd on Linux."""

from __future__ import annotations

import os
import platform
import plistlib
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

LABEL = "io.github.eschoeller.solixmanager"
UNIT = "solixmanager.service"


class AutostartError(Exception):
    """The background service could not be changed."""


@dataclass
class Result:
    returncode: int
    output: str


Runner = Callable[[Sequence[str]], Result]


def run_command(command: Sequence[str]) -> Result:
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return Result(127, f"{command[0]}: command not found")
    return Result(done.returncode, (done.stdout + done.stderr).strip())


def daemon_command(config_path: Path | None) -> list[str]:
    """The command the service runs: this same Python, so the same installation."""
    command = [sys.executable, "-m", "solixmanager"]
    if config_path is not None:
        command += ["--config", str(config_path.resolve())]
    return [*command, "run"]


def launchd_plist(command: Sequence[str], log_directory: Path) -> bytes:
    return plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": list(command),
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},
            "ThrottleInterval": 10,
            "ProcessType": "Background",
            "StandardOutPath": str(log_directory / "service.out.log"),
            "StandardErrorPath": str(log_directory / "service.err.log"),
        }
    )


def systemd_quote(argument: str) -> str:
    """Quote one argument for ExecStart, where % and $ are expanded by systemd."""
    escaped = argument.replace("\\", "\\\\").replace('"', '\\"')
    escaped = escaped.replace("%", "%%").replace("$", "$$")
    return f'"{escaped}"'


def systemd_unit(command: Sequence[str]) -> str:
    return (
        "[Unit]\n"
        "Description=SolixManager: local manager for Anker SOLIX power stations\n"
        "After=bluetooth.target\n"
        "\n"
        "[Service]\n"
        f"ExecStart={' '.join(systemd_quote(part) for part in command)}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


class Autostart:
    def __init__(
        self,
        log_directory: Path,
        system: str | None = None,
        home: Path | None = None,
        runner: Runner = run_command,
        uid: int | None = None,
    ) -> None:
        self.system = system or platform.system()
        self.home = home or Path.home()
        # An explicit home directory is self-contained; only the real one follows XDG.
        self._config_home = None if home is not None else os.environ.get("XDG_CONFIG_HOME")
        self.log_directory = log_directory
        self._run = runner
        self._uid = os.getuid() if uid is None else uid
        if self.system not in ("Darwin", "Linux"):
            raise AutostartError(
                f"Background service setup is not supported on {self.system}. "
                "Run 'solixmanager run' from your own service manager instead."
            )

    @property
    def path(self) -> Path:
        if self.system == "Darwin":
            return self.home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        config_home = Path(self._config_home or self.home / ".config")
        return config_home / "systemd" / "user" / UNIT

    def _checked(self, command: Sequence[str]) -> Result:
        result = self._run(command)
        if result.returncode != 0:
            raise AutostartError(f"'{' '.join(command)}' failed: {result.output or 'no output'}")
        return result

    def install(self, config_path: Path | None = None) -> list[str]:
        command = daemon_command(config_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.log_directory.mkdir(parents=True, exist_ok=True)
        notes = [f"Wrote {self.path}"]
        if self.system == "Darwin":
            target = f"gui/{self._uid}"
            # Replace any copy already loaded, so reinstalling picks up changes.
            self._run(["launchctl", "bootout", f"{target}/{LABEL}"])
            self.path.write_bytes(launchd_plist(command, self.log_directory))
            self._checked(["launchctl", "bootstrap", target, str(self.path)])
            notes.append("SolixManager is running and will start again at each login.")
        else:
            self.path.write_text(systemd_unit(command))
            self._checked(["systemctl", "--user", "daemon-reload"])
            self._checked(["systemctl", "--user", "enable", UNIT])
            self._checked(["systemctl", "--user", "restart", UNIT])
            notes.append("SolixManager is running and will start again at each login.")
            notes.append(
                "To keep it running while you are logged out: loginctl enable-linger $USER"
            )
        return notes

    def uninstall(self) -> list[str]:
        if not self.path.exists():
            return ["The background service is not installed."]
        if self.system == "Darwin":
            self._run(["launchctl", "bootout", f"gui/{self._uid}/{LABEL}"])
        else:
            self._run(["systemctl", "--user", "disable", "--now", UNIT])
        self.path.unlink()
        if self.system == "Linux":
            self._run(["systemctl", "--user", "daemon-reload"])
        return [f"Stopped the background service and removed {self.path}"]

    def status(self) -> str:
        if not self.path.exists():
            return "not installed"
        if self.system == "Darwin":
            result = self._run(["launchctl", "print", f"gui/{self._uid}/{LABEL}"])
            if result.returncode != 0:
                return "installed, not loaded"
            return "running" if "state = running" in result.output else "installed, not running"
        result = self._run(["systemctl", "--user", "is-active", UNIT])
        return "running" if result.output.strip() == "active" else f"installed, {result.output}"
