# Security

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's
[private vulnerability reporting](https://github.com/eschoeller/SolixManager/security/advisories/new)
for this repository.

## Scope

SolixManager runs a local HTTP service that can read telemetry from, and send
settings to, a power station. Things worth reporting include:

- A way for a web page or another machine to reach the service when network
  access is off.
- A way for another machine to change device settings, or the network
  settings, when it has not been allowed to.
- A way for a web page to reach the service through the user's browser
  (cross-site requests, DNS rebinding), whether network access is on or off.
- A way around the API token when one is configured.

Traffic is not encrypted, and with network access on anyone on the local
network can read telemetry. Both are by design: the service is for a trusted
local network and must not be exposed to the internet.
- Leaks of device serial numbers or addresses through logs or endpoints that
  are meant to be unauthenticated.

Weaknesses in the Bluetooth protocol itself belong to Anker or to
[SolixBLE](https://github.com/flip-dots/SolixBLE), not this project.

## Supported versions

Only the latest release receives fixes.
