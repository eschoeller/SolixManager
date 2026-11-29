# SolixManager Tray for macOS

An optional menu bar app for SolixManager. It shows the battery level of a
power station in the menu bar, with power in and out, time remaining and a
link to the dashboard in its menu.

SolixManager Tray is the name for the small companion apps that sit in the
menu bar or system tray and show what the daemon knows, so the dashboard
does not have to be open. This is the macOS one. It is a client of the
SolixManager daemon and does not use Bluetooth itself, so the daemon must be
running (`solixmanager service install`).

## Build and run

Requires macOS 14 or later and the Xcode command line tools.

```bash
cd apps/macos/SolixManagerTray
swift build -c release
.build/release/SolixManagerTray
```

To try it without hardware, start the daemon with simulated devices first:
`solixmanager run --mock 2`.

## Configuration

It talks to `http://127.0.0.1:8377`. To follow a daemon on another computer
that has network access switched on, set `SOLIXMANAGER_URL` (for example
`http://mycomputer.local:8377`), and `SOLIXMANAGER_TOKEN` if that daemon
requires a token.

## Tests

```bash
swift test
```
