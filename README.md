# Pro Pilkki 2 MCP

Python API and optional [MCP](https://modelcontextprotocol.io/) server for **Pro Pilkki 2 v2.0.7** on Windows. Inspect a match, move, drill, change tackle and fish.

Local single-player only. The API reads and writes game memory. Use one controller at a time. Start a local match first.

[MCP tools](docs/mcp-tools.md) · [Python API](docs/python-api.md) · [Examples](docs/examples.md) · [Troubleshooting](docs/troubleshooting.md) · [Agent instructions](AGENTS.md)

Use Python 3.10+ and run the install commands from the repository root.

## Python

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

Add this stdio server to your MCP client, using the same Python environment:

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

Call `get_state` first. Pass its `session` and, when required, `hole_id` to subsequent tools. Recheck state after a timeout; never repeat a command blindly.

Tests: `python -m unittest discover -q`.
