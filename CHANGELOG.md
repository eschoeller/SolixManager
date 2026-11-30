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
- SolixManager Tray, an optional macOS menu bar app that follows the
  daemon's live stream (`apps/macos/SolixManagerTray`).

### Changed

- The C200 DC's settings now include when it switches itself off when idle
  (30 minutes to 24 hours, or never) and the temperature unit shown in the
  Anker app. Both need a SolixBLE version that has those commands.
- While network access is on, the daemon announces itself on the network by
  mDNS, so it can be found without knowing its address. `mdns_name` adds a
  fixed name such as `solixmanager.local`; `mdns = false` turns it off.
- The history page has a period picker in place of the fixed buttons: quick
  ranges from 15 minutes to 90 days, any "last so-long" such as `45m` or
  `10d`, or an exact from and to. Dragging across a graph zooms into that
  stretch at finer detail, and "Zoom out" goes back.
- Network access is now a switch, off by default. Turn it on from the System
  page, with `solixmanager network on`, or with `[server] network = true`,
  and other computers on the local network can use the dashboard, API,
  metrics and MCP endpoint. It applies at once without disconnecting devices.
- Other computers are view-only: they cannot change device settings unless
  that is allowed as well, and can never change the network settings.
- A token is no longer required to listen on the network; it is optional.
  The daemon instead answers only to its own names and addresses, which is
  what keeps web pages in a browser from reaching it.
- History graphs can be laid out one, two or three to a row; the choice is
  remembered, and a narrow window falls back to fewer columns.
- History graphs show a box beside the pointer with the time and every
  line's value there, and the time marker is shared across all graphs. Under
  each graph a compact table gives every line's last value, then its
  minimum, average and maximum for the period; clicking a row hides or shows its line.
- Battery health is no longer a tile on the overview; it stays in the list of
  all readings and has its own history graph.
- The overview shows a grid of the device's ports, each with an icon, its
  wattage and whether it is an input (green) or output (blue). The ports are
  worked out from the names of the device's readings, so every model the
  library supports gets a grid; the API returns them as `ports`.
- Long remaining times read as "3 days 1 h".
- Battery health has its own history graph, at the bottom of the page, so it
  no longer shares a scale with the battery level.
- A power station that asks for its button to be pressed before trusting this
  computer is now reported as "waiting for approval" in the dashboard, the
  command line, the menu bar app, the API (`/api/v1/pending`) and to AI
  agents, with instructions. It is asked again promptly while the user is
  likely to be there, then less often. The older handshake that needs no
  approval is only used when `devices.legacy_fallback` is set.

### Fixed

- Battery graphs use a fixed scale of 0 to 110% instead of one chosen from
  the data, which could run to 150%.
- A power station that stops reporting, for example because it was carried
  out of range, is shown as "No recent readings" after 30 seconds. Before, it
  stayed "connected" with old numbers for about two minutes, until Bluetooth
  itself gave up. This also covers a power station that switches itself off.
- The box beside the pointer on a graph keeps one width as the pointer
  moves, instead of resizing with the number of digits.
- The time-remaining tile no longer flips between one line and two as the
  minutes change; values never wrap, and units are set small.
- The dashboard's script and styles are checked for changes on each load, so
  a browser no longer keeps showing the old interface after an upgrade.
- The settings page shows a change as soon as the device accepts it and then
  follows the device's readings. Before, it could keep showing the old choice
  until something else was clicked, because the device reports a new setting
  a few seconds after taking it.
- MCP tools now refuse an argument they do not have, naming the valid ones.
  Before, a misspelt argument was dropped and the tool answered with its
  default, for example a 24-hour summary when one hour was asked for.
- `solixmanager mcp` and `solixmanager devices` work against a daemon from
  before approval prompts were added, instead of failing with "Not Found".
- Runtime estimates use the model's nominal capacity (192 Wh for the C200 DC)
  rather than the device's own capacity reading, whose unit is not established.
- A failed write no longer leaves the store unable to accept later writes, and
  readings that are not finite numbers are dropped instead of failing the update.
- Telemetry packets that change nothing are still recorded, so a steady load
  no longer looks like a gap and its energy is no longer undercounted.
- Energy totals are correct for periods that start or end inside a stored
  bucket, and a held reading is split across the minutes it spans.
- A device whose link drops during connection setup no longer stays shown as
  connecting, connection attempts to one device no longer overlap, and a
  connection attempt that never finishes is abandoned.
- Web interface: a setting can no longer be sent to a device other than the
  one shown after switching quickly; state is refreshed whenever the live
  stream reconnects; changing the period quickly no longer duplicates charts.
- systemd unit paths containing `%` or `$` are escaped.
- Non-finite numbers and out-of-range limits are refused consistently by the
  API and MCP tools; a non-ASCII token is refused instead of causing an error.
- A power station that advertises a handshake capability it does not honour
  (seen on the C200 DC) is retried without that hint, and the mode that worked
  is remembered. Failed connection attempts now back off, up to 15 minutes,
  instead of holding the power station's only connection every 30 seconds.
