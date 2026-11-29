# SolixManager

A local manager for Anker SOLIX power stations. One background service holds
the Bluetooth connection to your devices, records their telemetry over time,
and makes it available to everything else on your machine.

> **Status: early development.** Nothing here is usable yet. See the
> [roadmap](#roadmap) for what is planned and in what order.

> **Unofficial.** This project is not affiliated with, endorsed by, or
> supported by Anker. "Anker" and "SOLIX" are trademarks of their owner.

## What it will do

- Keep a persistent Bluetooth connection to one or more power stations, with
  no cloud account and no internet connection.
- Store telemetry history locally (battery level, power in and out, solar
  input, per-port draw, temperature) with automatic downsampling.
- Serve a local web interface with graphs, device settings and a device
  picker.
- Expose a REST API, a Prometheus `/metrics` endpoint, and an MCP server so
  scripts, monitoring systems and AI agents can read the same data.
- Offer an optional macOS menu bar app.

Device communication is handled by
[SolixBLE](https://github.com/flip-dots/SolixBLE); SolixManager is the
application built on top of it. Any model SolixBLE supports can be read.
Settings and units need a per-model descriptor, starting with the C200 DC.

## Design

One Python daemon owns every Bluetooth connection, because a power station
accepts only one at a time. The web UI, menu bar app, MCP server and command
line are all clients of the daemon's local HTTP interface. See
[docs/architecture.md](docs/architecture.md).

## Roadmap

1. Project scaffold (this commit)
2. Core daemon: device manager, simulated devices, SQLite store
3. REST API, live event stream, Prometheus metrics
4. Web interface
5. MCP server
6. Background service installer and macOS menu bar app
7. First release on PyPI

Platforms: macOS and Linux. Windows is untested.

## Try it without hardware

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/solixmanager run --mock 2 --backfill 24
```

Then open <http://127.0.0.1:8377>. Two simulated power stations appear with a
day of history. Run the checks with `.venv/bin/pytest`.

See [CONTRIBUTING.md](CONTRIBUTING.md). Contributions made with AI assistance
are welcome under the rules in [AGENTS.md](AGENTS.md).

## License

[MIT](LICENSE)
