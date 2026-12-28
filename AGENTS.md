# Pro Pilkki 2 agent instructions

- Use only a local single-player match. One controller at a time. Do not interrupt manual input or another operation.
- Only on request, use `start_match` in an already running game with a saved player. Never replace a running match or retry a failed menu transition blindly.
- In a match, start with `get_state`. Verify the lake, session, position, clock and hole. Stop if `lan` is true. Never infer free ice from `hole_id == -1`.
- Use world metres for walking, centimetres for depth, seconds for deadlines. Check both the route and the time needed to return.
- Standing idle: select a drill at the start, walk, then drill only on confirmed clear ice. Seated with lure raised: equip or fish. Recheck state after each action.
- Let `fish` handle the strike. A bite timeout leaves the lure down. Never retrieve through a bite. Use `follow_landing` only for an ongoing fight.
- Do not replay timed-out commands. Inspect state first. Stop on uncertain input, gear or session state.
- Return before the reserve runs out. Report arrival separately from final scoring.

See [tool arguments](docs/mcp-tools.md) and [recovery steps](docs/troubleshooting.md). For code changes, run `python -m unittest discover -q`. Do not use a live match for tests without approval.
