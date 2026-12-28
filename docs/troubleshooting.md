# Troubleshooting

[Setup](../README.md) · [Tool reference](mcp-tools.md)

| Symptom | What to check |
| --- | --- |
| Client cannot start the server | Install `python -m pip install ".[mcp]"` from the repository root. Set the client's command to the full path printed by `python -c "import sys; print(sys.executable)"`. |
| Server appears silent in a terminal | It uses stdio, not HTTP or an interactive prompt. Let the MCP client start it. |
| Game not running or player unavailable | Use the standard Windows `ProPilkki2.exe` v2.0.7. Load a local match and wait for the player to appear. |
| Unsupported game version or controls disabled | Check the [file version and compatibility requirements](#build-compatibility) and file access. |
| Lake cannot be identified | Check the installed `.ves` files in the game's `lakes` folder. Wait for loading to finish. |
| Session changed or wrong hole | Discard old IDs. Call `get_state` and verify the lake, position and hole. |
| Controller busy or operation running | Wait for the active command to finish. Do not run another server or bot against the same game. |
| Gear unavailable | Raise the lure, wait until idle, and check availability, bait stock and compatibility. A lure on another rod cannot be moved directly. |
| `return_due` | No new attempt fits the reserve. Check the clock, raise the lure when safe and return. The server does not return automatically. |
| `inspect_tackle` or `no_active_bait` | Check the active rig and hook. Do not keep casting with missing gear or depleted bait. |

## Build compatibility

Before the first write on each connection, the API checks the Windows file version of the running executable (2.0.7.0) and the game's start-time table in memory. Menu and match actions also check the relevant game objects and state. If verification fails, controls stay disabled. Read-only calls are not blocked, but results may be unreliable on other builds.

A matching version alone does not guarantee compatibility. Use the standard Windows executable. To check its version in PowerShell:

```powershell
(Get-Process ProPilkki2).MainModule.FileVersionInfo.FileVersion
```

## After a timeout

A client timeout does not prove the action stopped. Wait for the server to become available, then call `get_state`.

- **Fish hooked:** use `follow_landing`, not a second strike.
- **Active bite:** do not retrieve or change gear. Inspect the game.
- **Settled lure underwater:** use `present` or `retrieve`. Do not start another `fish` call yet.
- **Unclear state, changed session or unconfirmed motion:** stop automation and inspect the game before issuing another command.
