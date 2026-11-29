# Architecture

This describes the intended design. Sections are marked as they are built.

## One daemon, many clients

```
            Anker SOLIX devices (BLE)
                      |
   +------------------v-------------------+
   | solixmanager daemon (one process)    |
   |  DeviceManager -> SQLite store       |
   |  HTTP on 127.0.0.1:8377              |
   +--+--------+---------+--------+-------+
      |        |         |        |
   Web UI   REST+SSE   /metrics  /mcp
```

A power station accepts one Bluetooth connection at a time. The daemon is
therefore the only process that opens Bluetooth. The command line, the MCP
server and the menu bar app all talk to the daemon over local HTTP.

## Device layer

- A `DeviceManager` runs one long-lived Bluetooth scanner and one SolixBLE
  device object per known device.
- SolixBLE handles encryption, reconnection and keep-alive. The manager
  handles first discovery and finding a device again after it has been asleep.
- A device is identified by its serial number. Bluetooth addresses are stored
  per host, because macOS assigns per-machine UUIDs and Linux uses MAC
  addresses.
- A simulated device produces realistic telemetry so that development, tests
  and CI need no hardware.

## Capability descriptors

SolixBLE exposes telemetry as Python properties and settings as methods, with
no metadata about units or allowed values. SolixManager adds a small
descriptor per model that lists each metric's unit and kind and each setting's
allowed values. A model without a descriptor still works read-only, using the
properties found by introspection.

## Storage

SQLite in WAL mode: one writer, a few readers, one sample per device roughly
every ten seconds. No separate database server to run.

| Tier       | Default retention |
|------------|-------------------|
| Raw        | 7 days            |
| 1 minute   | 90 days           |
| 1 hour     | Forever           |

Rollups keep minimum, maximum, average and sample count, plus energy
integrated from power. Users who already run a time-series system can scrape
`/metrics` instead of, or as well as, using the local store.

## Interfaces

- **REST** under `/api/v1`: devices, current status, history, settings.
- **Server-Sent Events** at `/api/v1/stream` for live updates.
- **Prometheus** at `/metrics`.
- **MCP** at `/mcp`, with a stdio bridge command. Tools that change device
  settings are disabled unless enabled in the configuration.
- **Web UI** at `/`: static HTML, CSS and plain JavaScript using the REST API
  and the live stream. No build step; the one third-party library (uPlot,
  for charts) is vendored.

## Security

- The daemon binds to `127.0.0.1` by default. Network access is a switch
  (`[server] network`, the System page, or `solixmanager network on`) that
  makes it listen on every interface; the HTTP server is restarted in place
  and devices stay connected.
- A request is answered only if it is addressed to one of this computer's own
  names or to a numeric address, and a browser request only if it comes from
  the daemon's own pages. That keeps a web page open in a browser from
  reaching the daemon, with network access on or off.
- Every request is marked as local or remote by the address it came from.
  Remote callers can read but not change device settings unless
  `remote_control` is on, and can never change network settings. The check
  sits in the service layer, so it covers the REST API and MCP alike.
- While network access is on, the daemon announces `_solixmanager._tcp` and
  `_http._tcp` by mDNS on the interface that faces the local network.
- There is no encryption and, by default, no password. A token is optional.
  The design assumes a trusted local network.
