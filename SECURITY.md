# Security

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's
[private vulnerability reporting](https://github.com/eschoeller/SolixManager/security/advisories/new)
for this repository.

## Scope

SolixManager runs a local HTTP service that can read telemetry from, and send
settings to, a power station. Things worth reporting include:

- A way for a web page or another machine to reach the service when it is
  bound to localhost.
- A way to send device commands without the configured API token.
- Leaks of device serial numbers or addresses through logs or endpoints that
  are meant to be unauthenticated.

Weaknesses in the Bluetooth protocol itself belong to Anker or to
[SolixBLE](https://github.com/flip-dots/SolixBLE), not this project.

## Supported versions

Only the latest release receives fixes.
