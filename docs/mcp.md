# MCP server

SolixManager exposes its telemetry to AI agents through the
[Model Context Protocol](https://modelcontextprotocol.io). An agent can check
the battery, look at history, and judge whether a planned job can run on
battery power.

## Connecting

The running daemon serves MCP over HTTP:

```
http://127.0.0.1:8377/mcp
```

For example, with Claude Code:

```bash
claude mcp add --transport http solixmanager http://127.0.0.1:8377/mcp
```

For clients that only launch a command and talk over standard input and
output, use the bridge. It relays to the running daemon and never opens
Bluetooth itself:

```json
{ "mcpServers": { "solixmanager": { "command": "solixmanager", "args": ["mcp"] } } }
```

## Tools

| Tool | What it does |
|------|--------------|
| `list_devices` | Every known power station with its state and latest readings |
| `get_status` | One device's readings with keys, labels and units, plus its settings |
| `query_history` | History of chosen metrics over a period, as averaged points |
| `get_summary` | Energy in, out and from solar, and value ranges, over a period |
| `estimate_runtime` | Time until empty or full; with a planned load and duration, whether it can be carried |
| `list_events` | Recent connections, state changes and setting changes |
| `change_setting` | Change a device setting. Only present when enabled (see below) |

## Letting agents change settings

Agents are read-only by default. To add the `change_setting` tool, set this
in the configuration file and restart the daemon:

```toml
[mcp]
allow_control = true
```

The stdio bridge reads the same setting from the configuration of the
machine it runs on.

An agent on another computer, connecting over the network, is still refused
unless changes from other computers are allowed as well; see
[running.md](running.md#using-it-from-other-computers).
