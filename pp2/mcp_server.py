"""Local stdio tools for Pro Pilkki 2 v2.0.7. Run one server per game."""
from contextlib import contextmanager
from threading import Lock
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

from pp2.equipment import equipment_state
from pp2.fishing import HOOK_OFFSETS, bite_state, catch_totals, drill, fish_hole, lift_lure, bait_state, present_lure
from pp2.gear import change_gear, change_drill
from pp2.fishing import follow_fight
from pp2.lakes import current_lake
from pp2.nav import Nav
from pp2 import startup
from pp2.relocate import relocate as move_from_hole, return_to_start
from pp2.match import match_state

mcp = FastMCP('Pro Pilkki 2')
_busy = Lock()


def _session(nav):
    return f'{nav.pid}:{nav.human}:{nav.read_ptr(nav.human + 0x52C)}'


@contextmanager
def _operation():
    if not _busy.acquire(blocking=False):
        raise RuntimeError('another game operation is running')
    try:
        yield
    finally:
        _busy.release()


@contextmanager
def _game(expected=None):
    with _operation():
        with Nav() as nav:
            session = _session(nav)
            if expected is not None:
                if expected != session or not nav.revalidate() or _session(nav) != session:
                    raise RuntimeError('session changed; call get_state again')
                if any(nav.read(nav.base + 0x3C84B8, 8)):
                    raise RuntimeError('local games only')
            yield nav
            if not nav.revalidate() or _session(nav) != session:
                raise RuntimeError('session changed; inspect before retrying')


@mcp.tool()
def start_match(lake: str, season: Literal['autumn', 'winter', 'spring'],
                period: Literal['morning', 'day', 'evening'],
                minutes: Literal[10, 15, 30, 60, 90, 120]) -> dict[str, Any]:
    """Start one local match from the main or play menu with the existing player.
    Use the .ves filename without extension. Wait for startup; never retry blindly.
    """
    with _operation():
        return startup.start_match(lake, season, period, minutes)


@mcp.tool()
def get_state() -> dict[str, Any]:
    """Read the current session, lake, conditions, position, tackle, hole and bag."""
    with _game() as nav:
        current = equipment_state(nav)['current']
        hole = nav.read_i32(nav.human + 0x4C0)
        state = dict(session=_session(nav), lake_id=current_lake(nav), conditions=nav.conditions(),
                     position_m=[v / 100 for v in nav.pos()], hole_id=hole,
                     clip=nav.read_i32(nav.anim_obj() + 0x1AC), inventory_choice=current,
                     match=match_state(nav), catch=catch_totals(nav), lan=any(nav.read(nav.base + 0x3C84B8, 8)))
        if hole != -1:
            state['fishing'] = bite_state(nav)
            f = nav.read_ptr(nav.base + 0x3C84A8)
            model = nav.read_ptr(f + 0x194)
            state['active_rod_model'] = nav.read_i32(model) if model else None
            state['water_cm'] = nav.read_i32(f + 0x420)
            if current['bait'] and current['bait']['group'] in HOOK_OFFSETS:
                group = current['bait']['group']
                state['active_' + group] = bait_state(nav, f, group)
        return state


def _standing(nav):
    anim = nav.anim_obj()
    if (nav.read_i32(nav.human + 0x4C0) != -1 or nav.read_i32(anim + 0x1AC) != 5
            or nav.read_i32(anim + 0x1B0) != -1 or nav.rod_active()):
        raise RuntimeError('requires an idle standing player without a hole')


@mcp.tool()
def walk_to(session: str, x_m: float, y_m: float) -> dict[str, Any]:
    """Walk directly to a world point from standstill. No obstacle avoidance or drilling."""
    with _game(session) as nav:
        _standing(nav)
        arrived = nav.walk_to_mem(x_m, y_m, timeout_s=120, verbose=False)
        return dict(arrived=arrived, position_m=[v / 100 for v in nav.pos()])


@mcp.tool()
def select_drill(session: str, diameter_inches: Literal[4, 6]) -> dict[str, Any]:
    """Change drill standing idle in the start area. Never retry an unconfirmed toggle."""
    if diameter_inches not in (4, 6):
        raise ValueError('expected 4 or 6 inches')
    with _game(session) as nav:
        return change_drill(nav, 0 if diameter_inches == 4 else 1)


@mcp.tool()
def drill_here(session: str, free_ice_confirmed: bool) -> dict[str, Any]:
    """Drill on confirmed clear ice. Reject existing holes near the actual drill tip."""
    if not free_ice_confirmed:
        raise ValueError('free ice not confirmed')
    with _game(session) as nav:
        _standing(nav)
        return dict(hole_id=drill(nav))


@mcp.tool()
def relocate(session: str, hole_id: int, x_m: float, y_m: float,
             drill_after: bool = False) -> dict[str, Any]:
    """Leave a hole with lure raised, walk straight to fresh ice and optionally drill.
    No route finding. Inspect state after a timeout; never repeat the command blindly.
    """
    with _game(session) as nav:
        return move_from_hole(nav, hole_id, x_m, y_m, drill_after=drill_after)


@mcp.tool()
def return_to_weigh_in(session: str, hole_id: int) -> dict[str, Any]:
    """Return directly from idle standing (-1) or a raised rig. Arrival is not final scoring."""
    with _game(session) as nav:
        return return_to_start(nav, hole_id)


@mcp.tool()
def equip(session: str, hole_id: int, kind: Literal['rod', 'lure', 'bait'], number: int) -> dict[str, Any]:
    """Change one seated item: rod 1..4, free lure ID 0..47 or bait slot 0..9.
    A lure change can consume bait.
    Check get_state after each operation. Never retry blindly.
    """
    with _game(session) as nav:
        return change_gear(nav, hole_id, kind, number)


@mcp.tool()
def present(session: str, hole_id: int, depth_cm: int | None = None, jig: bool = False) -> dict[str, Any]:
    """Adjust a lowered lure to within 20 cm of target and/or jig once. Stops for bites."""
    with _game(session) as nav:
        return present_lure(nav, hole_id, depth_cm=depth_cm, jig=jig)


@mcp.tool()
def follow_landing(session: str, hole_id: int, timeout_s: int = 120) -> dict[str, Any]:
    """Observe an ongoing native fight after a timeout. No second strike or forced pull."""
    if not 1 <= timeout_s <= 300:
        raise ValueError('expected timeout of 1..300 seconds')
    with _game(session) as nav:
        return follow_fight(nav, hole_id, timeout_s)


@mcp.tool()
def retrieve(session: str, hole_id: int) -> dict[str, Any]:
    """Lift after a bite timeout, only if the lure is settled and no bite is active."""
    with _game(session) as nav:
        return lift_lure(nav, hole_id)


@mcp.tool()
def fish(session: str, hole_id: int, attempts: int = 1, min_score: int = 80,
         bite_timeout_s: int = 60, depth_cm: int | None = None, jig: bool = False) -> dict[str, Any]:
    """Fish the current rig. May consume maggots, bloodworms, shrimp or paste. A bite timeout leaves the lure down; do not retry blindly."""
    if not (1 <= attempts <= 10 and 1 <= min_score <= 100 and 1 <= bite_timeout_s <= 120):
        raise ValueError('expected 1..10 attempts, score 1..100 and timeout 1..120 seconds')
    with _game(session) as nav:
        if hole_id == -1 or hole_id != nav.read_i32(nav.human + 0x4C0):
            raise RuntimeError('wrong hole')
        return fish_hole(nav, attempts, min_score=min_score, bite_timeout_s=bite_timeout_s,
                         depth_cm=depth_cm, jig=jig)


def main():
    mcp.run(transport='stdio')


if __name__ == '__main__':
    main()
