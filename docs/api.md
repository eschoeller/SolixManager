# HTTP API

The daemon listens on `http://127.0.0.1:8377` by default. Interactive
documentation generated from the code is served at `/docs`.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/v1/status` | Daemon version, uptime, database size |
| GET | `/api/v1/devices` | Every known device with its latest telemetry |
| GET | `/api/v1/devices/{id}` | One device, with metric units and available settings |
| GET | `/api/v1/devices/{id}/history` | Bucketed history for one or more metrics |
| GET | `/api/v1/devices/{id}/summary` | Energy in and out and value ranges over a period |
| GET | `/api/v1/devices/{id}/estimate` | Time until empty or full; with `load_watts` and `hours`, whether a planned load can be carried |
| POST | `/api/v1/devices/{id}/controls/{name}` | Change a setting; body `{"value": "..."}` |
| GET | `/api/v1/pending` | Power stations found but not connected yet, such as ones waiting for their button to be pressed |
| POST | `/api/v1/pending/retry` | Ask a waiting power station again now |
| GET | `/api/v1/events` | Log of connection changes, state changes and commands |
| GET | `/api/v1/stream` | Live updates as Server-Sent Events |
| GET | `/metrics` | Prometheus exposition of current telemetry |

Each device carries a `ports` list describing its physical ports, in display
order: `id`, `kind` (`usb_c`, `usb_a`, `ac`, `dc` or `solar`), `label`,
`power` in watts, and `direction` (`input`, `output`, `idle`, or `active` when
power flows but the device does not say which way). The list is worked out
from the names of the device's readings, so it needs no table per model; a
device with no port readings has an empty list. Live `telemetry` events on the
stream carry the same list.

## Periods

`history` and `summary` take either `range` (for example `30m`, `6h`, `7d`)
ending now, or `start` and optionally `end` as Unix seconds or ISO 8601.
`history` also takes `metrics` (comma-separated keys) and either `step` (for
example `60s`) or `points` (roughly how many points to return). The daemon answers from the finest storage tier that
still covers the period.

```bash
curl 'localhost:8377/api/v1/devices/c200dc/history?metrics=power_in,power_out&range=6h'
```

Each point is `[time, average, minimum, maximum]`.

## Live stream

`/api/v1/stream` first sends one `device` event per known device, then
`telemetry` and `state` events as they happen.

## Prometheus

Numeric telemetry is exported as gauges named `solix_<metric>_<unit>` with
`device` and `model` labels, for example
`solix_power_out_watts{device="c200dc",model="C200DC"}`. Text states are
exported as `solix_device_state{key=...,value=...} 1`. Values are only
exported while a device is connected; `solix_device_connected` says which
are. Serial numbers are never exported.

## Access

By default only programs on the same computer can connect. Requests must be
addressed to this computer by one of its own names or addresses, and
cross-site browser requests are refused.

With network access switched on (see
[running.md](running.md#using-it-from-other-computers)), other computers on
the local network can read everything here. They cannot change device
settings (`POST .../controls/...` answers 403) unless that is allowed too, and
they can never change the network settings themselves.

| Method | Path | Returns |
|--------|------|---------|
| GET | `/api/v1/system/network` | Whether network access is on, what other computers may do, and the addresses to use |
| POST | `/api/v1/system/network` | Switch it; body `{"enabled": true, "remote_control": false}`, either field optional. Same computer only |

`/api/v1/status` includes this as `network`, and `client` says whether the
caller is another computer and whether it may change settings.

If `token` is set under `[server]`, every client must also send
`Authorization: Bearer <token>`.
