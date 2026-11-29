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
