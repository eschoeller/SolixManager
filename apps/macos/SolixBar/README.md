# SolixBar

An optional macOS menu bar app for SolixManager. It shows the battery level
of a power station in the menu bar, with power in and out, time remaining and
a link to the dashboard in its menu.

SolixBar is a client of the SolixManager daemon. It does not use Bluetooth
itself, so the daemon must be running (`solixmanager service install`).

## Build and run

Requires macOS 14 or later and the Xcode command line tools.

```bash
cd apps/macos/SolixBar
swift build -c release
.build/release/SolixBar
```

To try it without hardware, start the daemon with simulated devices first:
`solixmanager run --mock 2`.

## Configuration

SolixBar talks to `http://127.0.0.1:8377`. To point it elsewhere, set
`SOLIXMANAGER_URL`, and `SOLIXMANAGER_TOKEN` if the daemon requires a token.

## Tests

```bash
swift test
```
