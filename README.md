# Pro Pilkki 2 (PP2) — MCP Server & Python API

Control the **Pro Pilkki 2** ice fishing simulator on Windows from a Python script or an AI agent. Use the Python API directly or connect an agent through 12 [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) tools.

- **Start a match:** select a lake, season, period and duration.
- **Inspect a match:** read the lake, weather, time remaining, tackle and catch totals.
- **Move on the ice:** walk to coordinates, drill a hole, relocate and return to weigh-in.
- **Fish:** change gear, set lure depth, jig, detect bites and strike automatically.

**Local single-player only.** Controls require ProPilkki2.exe v2.0.7 and a [compatible memory layout](docs/troubleshooting.md#build-compatibility). The API reads and writes game memory. Use one controller at a time. Open the game manually, then call [start_match](docs/mcp-tools.md#start-a-match).

[MCP tools](docs/mcp-tools.md) · [Python API](docs/python-api.md) · [Examples](docs/examples.md) · [Troubleshooting](docs/troubleshooting.md) · [Agent instructions](AGENTS.md)

## Quick start

Use Python 3.10+ on Windows. Open PowerShell and clone the repository:

```powershell
git clone https://github.com/tr0ublekat/propilkki2-mcp.git
cd propilkki2-mcp
```

Choose **one** installation below. The MCP option includes the Python API.

## Python

Read the current lake and catch totals without sending game input. No MCP server or third-party runtime dependencies are required.

```powershell
python -m pip install .
```

```python
from pp2.nav import Nav
from pp2.lakes import current_lake
from pp2.fishing import catch_totals

with Nav() as game:
    print(current_lake(game), catch_totals(game))
```

## MCP

```powershell
python -m pip install ".[mcp]"
```

Add the stdio server to your MCP client. If the client uses a different Python environment, replace `python` with the full path to the interpreter used for installation:

```json
{
  "mcpServers": {
    "propilkki2": {
      "command": "python",
      "args": ["-m", "pp2.mcp_server"]
    }
  }
}
```

Try asking your agent: *“Use `get_state` to tell me the lake, time remaining and total catch weight. Don't move or fish.”*

For actions, pass the current `session` and, when required, `hole_id`. Recheck state after a timeout; never repeat a command blindly.

Tests: `python -m unittest discover -q`.

## License

This project's original code and documentation are distributed under the [MIT License](LICENSE).
This license grants no rights to Pro Pilkki 2 or its assets. The game's own terms apply separately, including its restrictions on commercial and public use.

## Disclaimer

This project is intended for educational and testing purposes only. Use it at your own risk. To the extent permitted by law, the author is not liable for any loss or damage arising from its use.
