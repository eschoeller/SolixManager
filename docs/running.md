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

## Using it from other computers

Out of the box only the computer running SolixManager can connect to it. To
open the dashboard, API, Prometheus metrics and MCP endpoint to other
computers on your local network, use any one of:

- the System page of the dashboard, under "Network access";
- `solixmanager network on` (and `solixmanager network off`);
- `network = true` under `[server]` in the configuration file.

The first two take effect at once, without disconnecting devices, and are
remembered. `solixmanager network` shows the current state and the addresses
to use, such as `http://mycomputer.local:8377`.

Other computers can look but not touch: they cannot change device settings.
To allow that, choose "View and change settings" on the System page or run
`solixmanager network on --allow-control`. Only the computer running
SolixManager can change these choices.

While network access is on, the daemon announces itself on the network
(mDNS, also called Bonjour), so tools that browse for local services can find
it as "SolixManager on mycomputer". The address is this computer's own name,
`mycomputer.local`. For a fixed, easy name, set `mdns_name = "solixmanager"`
under `[server]`; the daemon then also answers to `solixmanager.local`. Do
that on one computer only, since two cannot share a name. Resolving `.local`
names is built into macOS, Windows and most Linux desktops; where it is not,
use the numeric address. Set `mdns = false` to stay quiet.

What to expect, and what not to:

- No password is needed. Anyone on the network can see battery level and
  power readings, as with most home monitoring tools.
- Nothing is encrypted. Use it on a network you trust. Do not forward its
  port from your router or otherwise expose it to the internet; for access
  from elsewhere use a VPN.
- If you put it behind a reverse proxy under another name, list that name in
  `allowed_hosts`, or the daemon will refuse requests addressed to it. Note
  that requests arriving through a proxy on the same computer count as local.
- A `token` can be set under `[server]` if you want a password anyway.
  Browsers then sign in once at `/login?token=...`.

Point other tools at the address shown:

```yaml
# Prometheus
scrape_configs:
  - job_name: solixmanager
    static_configs:
      - targets: ["mycomputer.local:8377"]
```

```sh
# An MCP client on another computer
claude mcp add --transport http solixmanager http://mycomputer.local:8377/mcp
```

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
port = 8377
network = false        # true lets other computers on the local network view it
remote_control = false # true lets them change device settings too
# token = "..."        # optional: every client must then send it
# mdns = true          # announce it on the network while network access is on
# mdns_name = "solixmanager"  # also answer to solixmanager.local (one computer only)
# allowed_hosts = []   # extra names it is reached by, e.g. behind a reverse proxy
# host = "192.168.1.20"  # listen on one address only, instead of 'network'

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
