# Python API

[Setup](../README.md#python) · [Examples](examples.md)

The base package uses the standard library. No MCP server is required. Open one `with Nav() as game:` context per local match. The context closes process handles; it does not retrieve the lure or return the player.

## Start a local match

Open the game manually with a saved player. Before opening `Nav`:

```python
from pp2.startup import start_match

print(start_match("meri", "spring", "morning", 15))
```

Skip this call for an existing round. See [supported settings](mcp-tools.md#start-a-match).

## Inspect

| Import from | Call | Result |
| --- | --- | --- |
| `pp2.nav` | `Nav.game_pid()` | Process ID or `None`. |
| `pp2.nav` | `game.pos()`, `game.target()` | World coordinates in **centimetres**. |
| `pp2.nav` | `game.conditions()` | Season, date, clock and weather. |
| `pp2.lakes` | `current_lake(game)` | Lake ID matched against installed map files. |
| `pp2.match` | `match_state(game)` | Remaining seconds, start, distance, return reserve and weigh-in status. |
| `pp2.equipment` | `equipment_state(game)` | Current selection plus rods, lures, baits and drills. |
| `pp2.equipment` | `resolve_tackle(proposal, equipment)` | Availability, compatibility issues and required changes. Does not equip anything. |
| `pp2.fishing` | `catch_totals(game)`, `catch_positions(game)` | Own bag totals or recorded catches with positions and depths. |
| `pp2.fishing` | `bite_state(game)` | At a hole: depth, active signal, strike score and hook status. |

## Control

Use only with an idle local player and no other controller. Check the [state requirements](mcp-tools.md) before each action.

| Import from | Call | Result |
| --- | --- | --- |
| `pp2.nav` | `game.walk_to_mem(x_m, y_m, verbose=False)` | Arrival boolean. Inputs are **metres**, unlike `game.pos()`. |
| `pp2.gear` | `change_drill(game, slot)` | Selected drill. Python uses slot 0 for 4″ and 1 for 6″. |
| `pp2.fishing` | `drill(game)` | New hole ID as an integer. |
| `pp2.gear` | `change_gear(game, hole_id, kind, number)` | Updated selection. Rod numbers start at 1; lure IDs and bait slots start at 0. |
| `pp2.fishing` | `fish_hole(game, attempts, min_score=80, bite_timeout_s=60, depth_cm=None, jig=False)` | Attempt outcomes, stop reason and catch delta. Uses the current hole. |
| `pp2.fishing` | `present_lure(game, hole_id, depth_cm=None, jig=False)` | Actual depth, target status and bite flag. Requires a lowered lure. |
| `pp2.fishing` | `lift_lure(game, hole_id)`, `follow_fight(game, hole_id)` | Retrieval or landing outcome. |
| `pp2.relocate` | `relocate(game, hole_id, x_m, y_m, drill_after=False)` | Position and updated hole ID. |
| `pp2.relocate` | `return_to_start(game, hole_id)` | Verified return-area status, not a tournament result. |

For manual control, `lower_lure(game)` returns depth in cm. `wait_bite(game, timeout_s=60, min_score=1)` waits without striking. `strike(game)` returns whether the fish hooked, not whether it landed. Capture `before = catch_totals(game)` before striking; `wait_catch(game, before)` confirms the bag change or raises `FishLost` on a confirmed loss.

For optional observations, wrap calls in `with pp2.telemetry.recording(sink):` after importing `pp2.telemetry`. The sink receives dictionaries. No file is written by default.
