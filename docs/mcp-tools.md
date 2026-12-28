# MCP tools

[Setup](../README.md#mcp) · [Examples](examples.md) · [Troubleshooting](troubleshooting.md)

## Start a match

Open the standard Windows game manually. Skip this step if already in a match. No session is required.

`start_match` with `{"lake":"meri","season":"spring","period":"morning","minutes":15}` waits for the main or play menu and uses the saved player and first start area. Leave input idle during startup. It returns the session, lake, conditions, duration and remaining time after verifying the running match.

Use the installed `.ves` filename without extension from the single-game catalog (46 entries in the tested installation). Seasons: `autumn`, `winter`, `spring`. Periods: `morning`, `day`, `evening`. Minutes: 10, 15, 30, 60, 90 or 120. If startup fails, inspect the game before another request. No tool ends a match.

In a match, call `get_state` with `{}` first. All in-match controls require the **session** string from that response. The tables list the **remaining** arguments. Values after `=` are defaults.

## Read the game

`get_state` returns the current player and match, not a fishing plan.

| Field | Meaning |
| --- | --- |
| `session`, `lake_id`, `lan` | Round context. Do not send controls if `lan` is true. |
| `position_m`, `hole_id`, `clip` | World position [X, Y] in metres, current hole (−1 means none), animation ID. |
| `conditions`, `match` | Date, game time, weather, remaining seconds and return estimate. |
| `inventory_choice`, `catch` | Selected equipment and recorded catch totals by species. |
| `fishing`, `water_cm`, `active_rod_model` | At a hole only. Compare lure depth (`fishing.depth_cm`) with water depth. |
| `active_maggot`, `active_bloodworm`, `active_shrimp`, `active_paste` | When applicable, the selected bait's condition on the hook, not the stock count. |

Read state again after an action. Never reuse IDs from another match, even if a session string repeats.

## Move and drill

Coordinates are absolute world metres, not pixels. X increases rightwards, Y downwards. Walks are straight lines without obstacle avoidance.

| Tool | Arguments besides session | Conditions and result |
| --- | --- | --- |
| `walk_to` | `x_m`, `y_m` | Start standing idle. Check `arrived` and `position_m`. Does not drill. |
| `select_drill` | `diameter_inches`: 4 or 6 | Stand idle in the start area with at least 65 seconds left. Returns the selected drill. |
| `drill_here` | `free_ice_confirmed`: true | Only after confirming clear ice. Returns the new `hole_id`. |
| `relocate` | `hole_id`, `x_m`, `y_m`, `drill_after=false` | Start seated with the lure raised. Returns previous and current hole IDs and position. Without drilling, the new ID is −1. |
| `return_to_weigh_in` | `hole_id` | Use −1 when standing idle, otherwise raise the lure first. Returns match status. Arrival does not prove final scoring. |

## Fish

These tools also require the current **hole_id**.

| Tool | Further arguments | Behaviour |
| --- | --- | --- |
| `equip` | `kind`, `number` | Seated, lure raised. Change one rod (1–4), free lure (0–47) or bait slot (0–9). Returns current gear. Changing a lure can consume bait. |
| `fish` | `attempts=1`, `min_score=80`, `bite_timeout_s=60`, `depth_cm=null`, `jig=false` | Start raised. Lower, optionally jig repeatedly, wait, strike and observe landing. Does not relocate or return home. |
| `present` | `depth_cm=null`, `jig=false` | Lure already down. Set a depth, request one jig, or both. Stops for a bite. Check `reached` and actual `depth_cm`. |
| `retrieve` | None | Raise a settled lure with no active bite. Check `outcome`: a fish may hook during retrieval. |
| `follow_landing` | `timeout_s=120` (1–300) | Observe an existing fight. Does not strike again or force the fish up. |

For `equip`, use the literal kind `rod`, `lure` or `bait`. For `fish`, use 1–10 attempts, a score of 1–100 (not a percentage) and a bite timeout of 1–120 seconds. Depth targets are in centimetres, from 50 to `water_cm - 5`, with a ±20 cm tolerance.

`fish` reports `stop`, `attempts`, `added_count`, `added_weight_g` and `elapsed_s`. A bite timeout **leaves the lure down**. Read state before doing anything else. The timeout limits waiting for a bite, not the entire operation.
