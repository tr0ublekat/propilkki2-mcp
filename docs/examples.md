# Examples

[Python API](python-api.md) · [MCP tools](mcp-tools.md)

## Inspect a local match without moving

```python
from pp2.nav import Nav
from pp2.lakes import current_lake
from pp2.match import match_state
from pp2.equipment import equipment_state

with Nav() as game:
    print(current_lake(game), game.conditions())
    print("Position (m):", [cm / 100 for cm in game.pos()])
    print(match_state(game))
    print(equipment_state(game)["current"])
```

## Fish once from a seated position

This example controls the game and may consume bait. Start at an idle hole with the lure raised. It does not walk back.

```python
from pp2.nav import Nav
from pp2.fishing import bite_state, fish_hole, lift_lure

with Nav() as game:
    hole = bite_state(game)["hole_id"]
    result = fish_hole(game, 1, bite_timeout_s=45, jig=True)
    print(result["stop"], result["added_weight_g"])
    if result["stop"] == "bite_timeout":
        state = bite_state(game)
        if (state["hole_id"] == hole and state["state"] == 2
                and state["depth_cm"] > 0 and not state["bite_active"]):
            print(lift_lure(game, hole))
        else:
            print("Inspect the rod before continuing:", state)
```

## MCP: one trip

Send each row separately. Replace `S` and the example hole ID `123` with fresh values. Coordinates, gear and depths are illustrative, not verified for your map. Stop if any precondition fails.

| Tool | Example arguments | Check before continuing |
| --- | --- | --- |
| `get_state` | `{}` | Local match, idle player, no hole, enough time. |
| `walk_to` | `{"session":"S","x_m":120,"y_m":180}` | Choose a clear route first. Confirm arrival and free ice in the game. |
| `drill_here` | `{"session":"S","free_ice_confirmed":true}` | Save the returned hole ID. Wait for the seated idle state. |
| `equip` | `{"session":"S","hole_id":123,"kind":"rod","number":2}` | Optional. Recheck the selected rod and lure with `get_state`. |
| `fish` | `{"session":"S","hole_id":123,"attempts":1,"jig":true,"bite_timeout_s":45}` | Inspect `stop` and refresh state. |

Only after a bite timeout, if the lure is settled and no bite is active:

- To change depth without recasting, call `present` with `{"session":"S","hole_id":123,"depth_cm":150}` if the water is at least 155 cm deep.
- To lift instead, call `retrieve` with `{"session":"S","hole_id":123}`.

Once the rod is idle and raised, call `return_to_weigh_in` with the current session and hole ID. Verify the result in-game.
