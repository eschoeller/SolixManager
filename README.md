# SolixManager

A local manager for Anker SOLIX power stations. One background service holds
the Bluetooth connection to your power stations, records their telemetry over
time, and makes it available to everything else on your machine: a web
dashboard, a REST API, Prometheus, AI agents, and a macOS menu bar app.

No cloud account and no internet connection are involved.

> **Unofficial.** This project is not affiliated with, endorsed by, or
> supported by Anker. "Anker" and "SOLIX" are trademarks of their owner.

> **Status: pre-release.** Everything below works with simulated devices, and
> the automated tests run on macOS and Linux. Testing against real hardware is
> in progress; see [Supported devices](#supported-devices).

## What it does

- Keeps a persistent Bluetooth connection to one or more power stations and
  reconnects when one comes back from sleep.
- Stores history locally in SQLite: every reading for a week, one-minute
  averages for 90 days, one-hour averages indefinitely.
- Serves a web dashboard with live readings, history graphs, device settings
  and an event log.
- Exposes a [REST API](docs/api.md) with a live event stream, and Prometheus
  metrics at `/metrics`.
- Runs an [MCP server](docs/mcp.md) so AI agents can read the battery, look
  at history, and judge whether a planned job can run on battery power.
- Includes SolixManager Tray, an optional [menu bar app for macOS](apps/macos/SolixManagerTray).

## Try it without hardware

```bash
git clone https://github.com/eschoeller/SolixManager.git
cd SolixManager
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/solixmanager run --mock 2 --backfill 24
```

Open <http://127.0.0.1:8377>. Two simulated power stations appear with a day
of history.

## Use it with a power station

```bash
solixmanager run                 # in the foreground, or
solixmanager service install     # in the background, starting at login
```

Wake the power station (press its button) and close the Anker phone app. The
daemon connects as soon as it sees the power station, and it appears in the
dashboard. See [docs/running.md](docs/running.md) for configuration and for
what to know about sleep and the single-connection limit.

Other commands:

```bash
solixmanager devices                           # what the daemon knows
solixmanager status
solixmanager set c200dc display_mode HIGH      # change a setting
solixmanager mcp                               # MCP over standard input/output
```

## Supported devices

Device communication is handled by
[SolixBLE](https://github.com/flip-dots/SolixBLE). Any model SolixBLE can
read shows up with its readings and history. Units, labels and settings need
a small per-model description in SolixManager:

| Model | Readings | Settings |
|-------|----------|----------|
| C200 DC (A1727) | Yes, with units | Display on/off, brightness, timeout |
| Other SolixBLE models | Yes, unlabelled | Not yet |

The C200 DC needs a SolixBLE release that includes its device class
([SolixBLE#99](https://github.com/flip-dots/SolixBLE/pull/99)). Until that is
released, install SolixBLE from that branch:

```bash
pip install --force-reinstall --no-deps "git+https://github.com/eschoeller/SolixBLE@add-c200dc"
```

To add settings for another model, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Design

One Python daemon owns every Bluetooth connection, because a power station
accepts only one at a time. The dashboard, menu bar app, MCP server and
command line are all clients of the daemon's HTTP interface. It answers only
this computer by default, and can be opened to the local network, view-only,
with one switch. See
[docs/architecture.md](docs/architecture.md).

Platforms: macOS and Linux. Windows is untested.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Contributions made with AI assistance
are welcome under the rules in [AGENTS.md](AGENTS.md).

## License

[MIT](LICENSE). The bundled [uPlot](https://github.com/leeoniya/uPlot)
charting library is also MIT licensed.
