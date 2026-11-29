# Changelog

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

### Added

- Project scaffold: package skeleton, licence, contribution and AI guidelines,
  continuous integration.
- Core daemon (`solixmanager run`): Bluetooth device manager built on SolixBLE,
  simulated devices (`--mock N`), SQLite store with one-minute and one-hour
  rollups and retention, TOML configuration and logging.
- Model descriptor for the C200 DC (units, labels, display settings).
- Local HTTP interface: REST API under `/api/v1`, live updates as Server-Sent
  Events at `/api/v1/stream`, and Prometheus metrics at `/metrics`.
- `solixmanager status`, `devices` and `set` commands, which talk to the
  running daemon.
- Web interface at `/`: live overview, history graphs with selectable period,
  device settings, event log and system page, with a device picker.
- `--backfill HOURS` gives new simulated devices history, for demos and
  development.
- MCP server for AI agents at `/mcp`, plus `solixmanager mcp` as a stdio bridge
  to the running daemon. Read-only unless `mcp.allow_control` is set.
- Runtime estimate (`/api/v1/devices/{id}/estimate` and the `estimate_runtime`
  tool): can this battery carry a given load for a given time.
- `solixmanager service install|uninstall|status`: run the daemon in the
  background at login, through launchd on macOS or systemd on Linux.
- SolixBar, an optional macOS menu bar app that follows the daemon's live
  stream (`apps/macos/SolixBar`).

### Fixed

- Runtime estimates use the model's nominal capacity (192 Wh for the C200 DC)
  rather than the device's own capacity reading, whose unit is not established.
