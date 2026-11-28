# Agent and AI guidelines

This file serves two readers: people contributing with AI assistance, and AI
coding agents working in this repository.

## Policy for AI-assisted contributions

- AI-assisted contributions are welcome.
- Say so in the pull request description. A single line is enough.
- You are responsible for everything you submit. Read it, understand it, and
  run the checks yourself before opening the pull request.
- Do not submit output you have not run. "The agent said the tests pass" is
  not the same as running them.
- For hardware-facing changes, state whether they were tested on a real device
  (see [CONTRIBUTING.md](CONTRIBUTING.md)).

## Instructions for agents

### Commands

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy
.venv/bin/pytest
```

### Rules

- **Never send a write command to a real device unless the user asked for that
  specific change.** Reading telemetry is fine. Changing a setting is not.
- **Never commit a serial number, Bluetooth address or CoreBluetooth UUID.**
  This includes logs, fixtures and documentation.
- **Only the daemon opens Bluetooth.** The command line, MCP server and any
  other component go through the daemon's HTTP interface. A device accepts one
  connection at a time, so a second connection breaks the first.
- Develop against simulated devices. Mark tests that need hardware with
  `@pytest.mark.live`.
- Do not report hardware behaviour you have not observed. If a change is
  untested on a device, say so.

### Things that will surprise you

- A sleeping power station does not advertise at all. It cannot be woken over
  Bluetooth; someone has to press its button or connect a load.
- macOS identifies a device by a per-machine UUID, not a MAC address.
- On Linux, keep the scanner running until the connection has been negotiated,
  or BlueZ may forget the device mid-connect.
- The Anker phone app holds the only connection while it is open.
