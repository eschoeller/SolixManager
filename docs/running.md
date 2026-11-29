# Running SolixManager

## In the foreground

```bash
solixmanager run
```

Open <http://127.0.0.1:8377>. Stop it with Ctrl-C.

## In the background

```bash
solixmanager service install
```

This registers the daemon to start at login and starts it now. It uses a
launchd agent on macOS and a systemd user unit on Linux, and it runs the same
Python installation the command was run from.

```bash
solixmanager service status
solixmanager service uninstall
```

On Linux a user service stops when you log out. To keep it running, enable
lingering once: `loginctl enable-linger $USER`.

To use a configuration file other than the default, pass it when installing:
`solixmanager --config /path/to/config.toml service install`.

## Approving this computer

The first time SolixManager connects to a power station, the power station
may ask you to confirm that you trust this computer. SolixManager then shows
"waiting for approval" in the dashboard, in `solixmanager devices`, in the
menu bar app, and to AI agents.

Press the Bluetooth (IoT) button on the power station once while that
message is showing. The connection completes a few seconds later, and the
power station remembers this computer from then on.

If nobody presses the button, SolixManager keeps asking for about ten minutes
and then asks less and less often, up to every 15 minutes, so that it does
not keep the power station's only connection busy. To start a new attempt
at once, press the power station's button, or use "Try again now" in the
dashboard.

Some firmware also accepts an older handshake that needs no approval. To let
SolixManager fall back to it when the button is not pressed, set
`legacy_fallback = true` under `[devices]`. It is off by default: the button
is the power station's own way of asking for consent.

## Things to know about power stations

- A power station accepts one Bluetooth connection. While SolixManager is
  connected, the Anker phone app cannot connect, and the other way round.
- A sleeping power station cannot be reached. Press its button, or leave
  something plugged in, to wake it. Once connected, SolixManager keeps it
  awake.
- Run the daemon on one computer per power station. Two daemons in range will
  compete for the connection.

## Configuration

The configuration file is optional. Its default location is
`~/Library/Application Support/solixmanager/config.toml` on macOS and
`~/.config/solixmanager/config.toml` on Linux.

```toml
[server]
host = "127.0.0.1"     # a token is required for anything else
port = 8377
# token = "..."

[storage]
raw_days = 7           # every reading
minute_days = 90       # one-minute averages; one-hour averages are kept forever
# path = "/somewhere/telemetry.sqlite"

[devices]
bluetooth = true
ignore = []            # advertised names of power stations to leave alone
confirm_attempts = 6   # back-to-back attempts while waiting for the button
legacy_fallback = false  # use the older no-approval handshake if not approved
mock = 0               # simulated devices, for trying things out

[logging]
level = "INFO"
file = true
json = false

[mcp]
allow_control = false  # let AI agents change device settings
```
