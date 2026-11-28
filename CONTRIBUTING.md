# Contributing

Thanks for your interest. The project is at an early stage, so the most useful
contributions right now are bug reports, telemetry from models other than the
C200 DC, and review of the design in [docs/architecture.md](docs/architecture.md).

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Python 3.11 or newer on macOS or Linux.

## Before you open a pull request

All three must pass; CI runs the same commands.

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy
.venv/bin/pytest
```

- Add or update tests for any behaviour you change.
- Keep a pull request to one topic.
- Add a line to `CHANGELOG.md` under "Unreleased" for anything a user would
  notice.

## Working without hardware

Development and CI run against simulated devices, so you do not need a power
station to contribute. Tests that need a real device carry the `live` marker
and are skipped by default; run them with `pytest -m live`.

## Hardware-facing changes

If your change affects what is sent to or read from a device, say in the pull
request which of these applies:

- **Tested on hardware:** name the model and firmware version.
- **Not tested on hardware:** say so. That is acceptable, but reviewers need
  to know.

## Privacy

Never commit a device serial number, Bluetooth address or CoreBluetooth UUID,
including in logs, test fixtures and screenshots. Replace them with obvious
placeholders.

## AI-assisted contributions

Welcome, under the rules in [AGENTS.md](AGENTS.md).

## Conduct

This project follows the [Code of Conduct](CODE_OF_CONDUCT.md).
