"""Leave one local PP2 hole and move to fresh ice using the native deferred walk."""
import math
import time

from pp2.fishing import _check_ice, _hole_guard, drill
from pp2.lakes import nearby_holes
from pp2.match import match_state


def relocate(nav, hole_id: int, x_m: float, y_m: float, *, drill_after=False):
    """Use a raised rig only. Never clear hole IDs or reservation flags from Python."""
    return _move(nav, hole_id, x_m, y_m, drill_after=drill_after, returning=False)


def return_to_start(nav, hole_id):
    """Go to the verified spawn point, without claiming the match is scored."""
    h = nav.human
    status = match_state(nav)
    if nav.human != h or nav.read_i32(h + 0x4C0) != hole_id or status['remaining_s'] <= 0:
        raise RuntimeError('wrong hole or expired match')
    if not status['start_verified'] or any(nav.read(nav.base + 0x3C84B8, 8)):
        raise RuntimeError('requires a verified local start area')
    x, y = (v / 100 for v in status['start_cm'])
    if hole_id != -1:
        _move(nav, hole_id, x, y, drill_after=False, returning=True)
    else:
        if (nav.rod_active() or nav.read_i32(nav.anim_obj() + 0x1AC) != 5 or
                nav.read_i32(nav.anim_obj() + 0x1B0) != -1):
            raise RuntimeError('requires idle player')
        if status['in_weigh_in_area']:
            return status
        c = nav.read_ptr(nav.base + 0x3BC7B8)
        if (not c or nav.read_i32(c) != -1 or any(nav.read(c + 4, 1)) or any(nav.read(c + 0x20, 7))):
            raise RuntimeError('COM controller is busy')
        if not nav.walk_to_mem(x, y, timeout_s=status['remaining_s'], verbose=False):
            raise TimeoutError('return walk not confirmed')
    result = match_state(nav)
    if (result['remaining_s'] <= 0 or nav.human != h or result['start_cm'] != status['start_cm'] or
            not result['in_weigh_in_area'] or nav.read_i32(h + 0x4C0) != -1):
        raise RuntimeError('return area not confirmed; inspect state')
    return result


def _move(nav, hole_id, x_m, y_m, *, drill_after, returning):
    if not all(math.isfinite(v) for v in (x_m, y_m)):
        raise ValueError('target must be finite')
    if not nav.revalidate():
        raise RuntimeError('player unavailable')
    human, animator = nav.human, nav.anim_obj()
    p, i = nav.read_ptr, nav.read_i32
    holder = p(human + 0x528)
    fishing = p(nav.base + 0x3C84A8)
    guard = _hole_guard(nav, human, fishing, hole_id)
    origin = nav.pos()
    goal = int(x_m * 100), int(y_m * 100)
    mode = nav.base + 0x3C6904
    current = human + 0x4C0

    def check_session():
        if (not nav.revalidate() or nav.human != human or nav.anim_obj() != animator or
                p(human + 0x528) != holder or any(nav.read(nav.base + 0x3C84B8, 8))):
            raise RuntimeError('local session changed during relocation')

    def check_ready():
        guard()
        check_session()
        c = p(nav.base + 0x3BC7B8)
        if (not c or i(c) != -1 or any(nav.read(c + 4, 1)) or any(nav.read(c + 0x20, 7)) or
                any(nav.read(nav.base + 0x3BCD54, 2))):
            raise RuntimeError('COM controller is busy')
        state = i(fishing + 0x3B8)
        if (state not in (1, 30) or i(fishing + 0x3C0) != state or i(fishing + 0x414) or
                p(fishing + 0x184) or i(human + 0x438) or i(human + 0x4D4) or i(human + 0x63C)):
            raise RuntimeError('retrieve the lure and wait for idle before relocation')

    def wait_for(predicate, action):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            check_session()
            if predicate():
                return
            time.sleep(0.03)
        raise TimeoutError(f'{action} not confirmed; inspect before retrying')

    check_ready()
    clip = animator + 0x1AC
    queue = animator + 0x1B0
    if i(clip) not in (24, 40) or i(queue) != -1:
        raise RuntimeError('requires an idle seated player')
    if nearby_holes(nav, holder, *origin).get(hole_id) is not True:
        raise RuntimeError('current hole reservation not confirmed')
    # Include arrival tolerance and the 75 cm drill tip; check again at the actual tip.
    timeout = 120
    if returning:
        status = match_state(nav)
        if not status['start_verified'] or [x_m, y_m] != [v / 100 for v in status['start_cm']]:
            raise RuntimeError('start changed before departure')
        if status['remaining_s'] <= 0:
            raise RuntimeError('match expired')
        timeout = status['remaining_s']
    else:
        _check_ice(nav, human, *goal, clearance_cm=650)
    check_ready()
    if i(mode) != i(mode + 4) or i(mode + 8) != 1 or i(mode) not in (20, 21):
        raise RuntimeError('not in active fishing or map mode')
    if i(mode) == 21:
        nav._write(mode, 20)
        wait_for(lambda: i(mode) == i(mode + 4) == 20 and i(mode + 8) == 1, 'map mode')
    check_ready()
    if i(clip) == 24 and i(queue) == -1:
        nav._write(queue, 39)  # FUN_00477220: stow before the deferred stand-up.
        wait_for(lambda: i(clip) == 40 and i(queue) == -1, 'stowing')
    # FUN_0047f740 consumes request 2, queues stand-up, then calls FUN_00476c00 on idle.
    for offset, value in ((0x4D8, goal[0]), (0x4DC, goal[1]), (0x4E0, 0), (0x4D4, 2)):
        check_ready()
        if i(clip) != 40 or i(queue) != -1 or nav.pos() != origin or i(mode) != 20:
            raise RuntimeError('player changed before departure')
        nav._write(human + offset, value)
    wait_for(lambda: i(current) == -1 and i(human + 0x4D4) == 0, 'departure')
    try:
        if nav.target() != goal or nearby_holes(nav, holder, *origin).get(hole_id) is not False:
            raise RuntimeError('target or release of old reservation not confirmed')
    except (RuntimeError, KeyboardInterrupt):
        check_session()
        nav.stop_walk()
        raise
    check_session()
    if not nav.walk_to_mem(x_m, y_m, timeout_s=timeout, verbose=False):
        raise TimeoutError('arrival not confirmed; no drilling requested')
    check_session()
    position = nav.pos()
    if i(current) != -1 or math.dist(position, goal) > 300:
        raise RuntimeError('unexpected final position or hole; no drilling requested')
    new_hole = -1
    if drill_after:
        new_hole = drill(nav)
        wait_for(lambda: i(mode) == i(mode + 4) == 21 and i(mode + 8) == 1, 'fishing mode')
        check_session()
        if i(current) != new_hole:
            raise RuntimeError('active hole changed after drilling')
        if new_hole == hole_id or not nearby_holes(nav, holder, *position).get(new_hole):
            raise RuntimeError('new hole reservation not confirmed')
    return dict(previous_hole_id=hole_id, hole_id=new_hole, position_m=[v / 100 for v in position])
