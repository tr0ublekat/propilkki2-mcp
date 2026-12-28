#!/usr/bin/env python3
"""Memory-only drilling, lure control, bite detection and catch confirmation (PP2 v2.0.7)."""
import math
import struct
import time
from pp2 import telemetry
from pp2.nav import Nav
from pp2.lakes import nearby_holes
from pp2.match import match_state
from pp2.equipment import equipment_state


class FishLost(RuntimeError):
    """Native landing ended without an accounted fish."""
    reason = None
    oversized_at_hole = False


def _check_ice(nav, human, tipx, tipy, clearance_cm=300):
    holder = nav.read_ptr(human + 0x528)
    terrain = nav.read_ptr(holder + 0x15168); grid = nav.read_ptr(terrain)
    width, height = nav.read_i32(grid + 0x504), nav.read_i32(grid + 0x508)
    gx, gy = tipx // 600, tipy // 600
    if not (0 <= gx < width - 1 and 0 <= gy < height - 1):
        raise RuntimeError("drill point outside map")
    pixels = nav.read_ptr(grid + 0x500)
    table = struct.unpack("<17I", nav.read(holder + 0x1EFD8, 68))
    corners = [nav.read(pixels + (gy + dy) * width + gx + dx, 1)[0]
               for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))]
    if any(v & 0x10 or table[v & 15] < 30 for v in corners):
        raise RuntimeError("requires deep ice away from shoreline")
    if nearby_holes(nav, holder, tipx, tipy, clearance_cm):
        raise RuntimeError('existing or occupied hole nearby')


def drill(nav, timeout_s=30):
    """Drill at the current position and wait until seated; return the hole ID.

    Only fresh deep ice; refuse existing holes even when unoccupied.
    A timeout stops waiting, not the game action; do not blindly retry it.
    """
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout must be finite and positive")
    if not nav.revalidate(): raise RuntimeError("player unavailable")
    human = nav.human; animator = nav.anim_obj()
    if (nav.rod_active() or nav.read_i32(animator + 0x1AC) != 5 or
            nav.read_i32(animator + 0x1B0) != -1 or nav.read_i32(human + 0x4C0) != -1):
        raise RuntimeError("requires an idle player without an active hole")
    if nav.read_i32(human + 0x4D0) != 0:
        raise RuntimeError("player is not on level ice")
    x, y = nav.pos()
    vx, vy = struct.unpack("<2d", nav.read(human + 0x508, 16))
    tipx, tipy = x - int(vx * -75), y - int(vy * -75)
    _check_ice(nav, human, tipx, tipy)
    inventory = nav.read_ptr(human + 0x434)
    index = nav.read_i32(inventory + 0x164)
    if index not in (0, 1): raise RuntimeError("invalid drill selection")
    tool = nav.read_ptr(inventory + 0x15C + index * 4)
    seconds = nav.read_i32(tool + 8)
    duration = max(0, min(seconds, 100)) * 1000
    if duration: duration += 200  # Same equipment timing as FUN_0047a1b0.
    tick = nav.read_i32(nav.base + 0x3C695C)
    if not nav.revalidate() or nav.human != human:
        raise RuntimeError("map restarted before drilling")
    if nav.pos() != (x, y) or nav.anim_obj() != animator or nav.read_i32(human + 0x4C0) != -1:
        raise RuntimeError('drill position or hole changed')
    # FUN_004764b0 preparation; the game creates/reserves the hole on its own thread.
    for off, value in ((0x724, x), (0x728, y), (0x720, tick), (0x46C, duration),
                       (0x450, 0), (0x470, tick), (0x4E4, 2), (0x4BC, 0)):
        nav._write(human + off, value)
    nav._write(human + 0x4E8, 0, size=1)
    nav._write(human + 0x6C0, 0, size=1)
    nav._write(animator + 0x1B0, 6)
    started = time.monotonic()
    deadline = started + timeout_s
    while time.monotonic() < deadline:
        if not nav.revalidate() or nav.human != human:
            raise RuntimeError("map restarted while drilling")
        hole = nav.read_i32(human + 0x4C0)
        if hole != -1 and nav.read_i32(animator + 0x1AC) == 24:
            telemetry.record_drill(nav, hole, (4, 6)[index], seconds, round((time.monotonic() - started) * 1000))
            return hole
        time.sleep(0.05)
    raise TimeoutError("drilling not confirmed; action may still be running")


def _pulse_b1(nav, fishing, check_session, ack_states, timeout_s, *, rebait=False):
    """Shared controller handshake for lowering and striking; always release b1."""
    controller = nav.read_ptr(nav.base + 0x3BC7B8)
    if not controller: raise RuntimeError("controller object unavailable")
    if (nav.read_i32(controller) != -1 or nav.read(controller + 4, 1) != b'\x00' or
            nav.read(controller + 0x24, 3) != bytes(3) or
            nav.read(nav.base + 0x3BCD54, 1) != b'\x00'):
        raise RuntimeError("COM controller is busy")
    if rebait and (any(nav.read(nav.base + 0x3BCD54, 2)) or any(nav.read(nav.base + 0x3BCC7C, 1))):
        raise RuntimeError('bait command already pending')
    check_session()
    deadline = time.monotonic() + timeout_s
    try:
        if rebait:
            nav._write(controller + 0x25, 1, size=1)
        nav._write(controller + 0x24, 1, size=1)
        nav._write(controller + 4, 1, size=1)
        ack_deadline = min(deadline, time.monotonic() + 2)
        while time.monotonic() < ack_deadline:
            check_session()
            state = nav.read_i32(fishing + 0x3B8)
            if state in ack_states:
                break
            time.sleep(0.01)
        else:
            raise TimeoutError("controller button was not acknowledged")
    finally:
        if nav.read_ptr(nav.base + 0x3BC7B8) != controller:
            raise RuntimeError("controller changed; cannot safely restore old object")
        try:
            try:
                nav._write(controller + 0x24, 0, size=1)
            finally:
                if rebait and nav.read_ptr(nav.base + 0x3BC7B8) == controller:
                    nav._write(controller + 0x25, 0, size=1)
            # Let the game consume release, or the next b1 pulse has no rising edge.
            # The first drop after drilling can leave COM input unpolled for over 750 ms.
            release_deadline = time.monotonic() + 3
            while any(nav.read(nav.base + 0x3BCD54, 2 if rebait else 1)):
                if time.monotonic() >= release_deadline:
                    raise TimeoutError("controller button release was not acknowledged")
                time.sleep(0.01)
        finally:
            if nav.read_ptr(nav.base + 0x3BC7B8) == controller:
                nav._write(controller + 4, 0, size=1)
    return state


def lower_lure(nav, timeout_s=30, *, _guard=None):
    """Pulse the inactive COM controller's b1; wait for fishing state 2, return depth in cm.

    Uses the game's selected depth and sinking speed. Timeout does not undo the action.
    """
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout must be finite and positive")
    if not nav.revalidate(): raise RuntimeError("player unavailable")
    human = nav.human
    fishing = nav.read_ptr(nav.base + 0x3C84A8)
    if not fishing: raise RuntimeError("fishing object unavailable")
    hole = nav.read_i32(human + 0x4C0)
    if (nav.read_ptr(fishing + 0x1BC) != human or hole == -1 or
            nav.read_i32(nav.anim_obj() + 0x1AC) not in (24, 40)):  # JUST_SITTING / KORJAILEE
        raise RuntimeError("requires the current player seated at a hole")
    initial = nav.read_i32(fishing + 0x3B8)
    target = nav.read_i32(fishing + 0x418)
    if (initial not in (1, 30) or nav.read_i32(fishing + 0x3C0) != initial or
            nav.read_i32(fishing + 0x414) != 0):
        raise RuntimeError("lure is not idle above water")
    if not 20 < target <= nav.read_i32(fishing + 0x420):
        raise RuntimeError("invalid selected depth")
    def check_session():
        if (not nav.revalidate() or nav.human != human or
                nav.read_ptr(nav.base + 0x3C84A8) != fishing or
                nav.read_ptr(fishing + 0x1BC) != human or nav.read_i32(human + 0x4C0) != hole):
            raise RuntimeError("fishing session changed")

    deadline = time.monotonic() + timeout_s
    if _guard:
        _guard()
    else:
        current = equipment_state(nav)['current']
        if not _hook_ready(nav, fishing, current):
            raise RuntimeError('missing lure or inactive bait')
        check_session()
    _pulse_b1(nav, fishing, check_session, (7, 6, 8, 5, 2), min(2, timeout_s))
    while time.monotonic() < deadline:
        check_session()
        depth = nav.read_i32(fishing + 0x414)
        if nav.read_i32(fishing + 0x3B8) == 2 and depth > 0 and abs(depth - target) <= 20:
            return depth
        time.sleep(0.05)
    raise TimeoutError("lure depth not confirmed; action may still be running")


def _bite_sample(curve, progress):
    """Current timing score (0059fbe0) and signed nod input (0059fb20), not screen coordinates."""
    count = struct.unpack_from('<i', curve, 0x308)[0]
    step = struct.unpack_from('<f', curve, 0x30C)[0]
    if not 1 <= count <= 254 or not math.isfinite(step) or step <= 0:
        raise RuntimeError('invalid bite curve')
    position = progress / step
    index = int(position + 0.001)
    if progress < 0 or not 0 <= index < count:
        return 0, None
    nxt = min(index + 1, count - 1)
    fraction = min(1, max(0, position - index))
    a, b = curve[0xFF + index], curve[0xFF + nxt]
    score = int(((77 - a) + (a - b) * fraction) * 6.25)
    a, b = curve[index], curve[nxt]
    nod = int(((a - 24) + (b - a) * fraction) * 5 + 0.5)
    return score, nod


def bite_state(nav):
    """Read the native bite window and fighting state without input or RNG calls."""
    if not nav.revalidate(): raise RuntimeError('player unavailable')
    human = nav.human; fishing = nav.read_ptr(nav.base + 0x3C84A8)
    if not fishing or nav.read_ptr(fishing + 0x1BC) != human:
        raise RuntimeError('fishing session unavailable')
    hole = nav.read_i32(human + 0x4C0)
    if hole == -1: raise RuntimeError('player has no active hole')
    state = nav.read_i32(fishing + 0x3B8)
    depth = nav.read_i32(fishing + 0x414)
    curve = nav.read_ptr(fishing + 0x1B0)
    handle = nav.read_ptr(fishing + 0x20C)
    manager = nav.read_ptr(nav.base + 0x3C6948)
    active, score, nod = False, 0, None
    index = handle & 0xFFFFF
    if manager and curve and 0 < index < nav.read_i32(manager):
        timer = nav.read_ptr(nav.read_ptr(manager + 8) + index * 4)
        if timer:
            raw = nav.read(timer, 0x30)
            generation, target, status = (struct.unpack_from('<I', raw, off)[0]
                                          for off in (0, 0x18, 0x28))
            active = generation == handle and target == fishing + 0x24C and status == 1
            if active:
                data = nav.read(curve, 0x310)
                score, nod = _bite_sample(data, nav.read_i32(fishing + 0x24C))
    if (not nav.revalidate() or nav.human != human or
            nav.read_ptr(nav.base + 0x3C84A8) != fishing or
            nav.read_i32(human + 0x4C0) != hole):
        raise RuntimeError('fishing session changed')
    # Timer handles include a generation; slots and curves can change between reads.
    if nav.read_ptr(fishing + 0x20C) != handle or nav.read_ptr(fishing + 0x1B0) != curve:
        active, score, nod = False, 0, None
    telemetry.observe(handle if active else None, score, state, depth, nod)
    return {'state': state, 'hole_id': hole, 'depth_cm': depth,
            'bite_active': active, 'strike_score': score, 'nod_signal': nod,
            'biting': active and score > 0 and state in (2, 4, 5),
            'hooked': state in (12, 13, 34)}


def wait_bite(nav, timeout_s=60, *, min_score=1, accept_score=None):
    """Wait for a qualifying native strike window or hook-up; score is not a probability."""
    if type(min_score) is not int or min_score < 1:
        raise ValueError('min_score must be a positive integer')
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError('timeout must be finite and positive')
    snapshot = bite_state(nav)
    human = nav.human; fishing = nav.read_ptr(nav.base + 0x3C84A8)
    hole = snapshot['hole_id']
    deadline = time.monotonic() + timeout_s
    while True:
        if (nav.human != human or nav.read_ptr(nav.base + 0x3C84A8) != fishing or
                snapshot['hole_id'] != hole):
            raise RuntimeError('fishing session changed while waiting')
        if snapshot['hooked']:
            return snapshot
        if snapshot['depth_cm'] <= 0:
            raise RuntimeError('lower the lure before waiting')
        if snapshot['biting'] and snapshot['strike_score'] >= min_score:
            return snapshot
        if time.monotonic() >= deadline:
            raise TimeoutError('no qualifying bite within timeout')
        if snapshot['biting'] and accept_score and accept_score(snapshot['strike_score']):
            return snapshot
        time.sleep(0.02)
        snapshot = bite_state(nav)


def strike(nav, timeout_s=2, *, _guard=None):
    """Press b1 only in a fresh bite window; return True only for a native hook-up."""
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError('timeout must be finite and positive')
    snapshot = bite_state(nav)
    if snapshot['hooked']:
        return True
    if not snapshot['biting']:
        raise RuntimeError('no active bite window')
    human = nav.human; fishing = nav.read_ptr(nav.base + 0x3C84A8)
    if nav.read_i32(nav.anim_obj() + 0x1AC) != 24:
        raise RuntimeError('player is not seated')

    def check_session():
        if (not nav.revalidate() or nav.human != human or
                nav.read_ptr(nav.base + 0x3C84A8) != fishing or
                nav.read_ptr(fishing + 0x1BC) != human or
                nav.read_i32(human + 0x4C0) != snapshot['hole_id']):
            raise RuntimeError('fishing session changed')

    if _guard:
        _guard()
    telemetry.mark('strike_request', snapshot['strike_score'])
    state = _pulse_b1(nav, fishing, check_session, (9, 12, 13, 35), min(2, timeout_s))
    return state in (12, 13)


# PP2 2.0.7: FUN_0049dcb0 reads [base + 0x3992A8 + id * 0x348], keys 0x420..0x43F.
_SPECIES = (
    'unknown', 'perch', 'ruffe', 'pike', 'zander', 'rainbow_trout', 'trout',
    'arctic_char', 'brook_trout', 'lake_trout', 'salmon', 'grayling', 'whitefish',
    'vendace', 'smelt', 'roach', 'dace', 'bream', 'silver_bream', 'zope', 'ide',
    'rudd', 'bleak', 'chub', 'asp', 'crucian_carp', 'burbot', 'viviparous_eelpout',
    'bull_rout', 'sabrefish', 'tench', 'herring', 'stickleback',
)


def catch_totals(nav):
    """Read the game's accounted catch bag, not the current fish animation."""
    if not nav.revalidate(): raise RuntimeError('player unavailable')
    human = nav.human
    # FUN_006082f0 increments species, count and weight separately.
    for _ in range(2):
        *counts, count, weight = struct.unpack('<35i', nav.read(human + 0x3A8, 140))
        if not nav.revalidate() or nav.human != human:
            raise RuntimeError('player changed while reading catch')
        if min(counts) >= 0 and sum(counts) == count and weight >= 0:
            return dict(count=count, total_weight_g=weight,
                        species_counts={key: n for key, n in zip(_SPECIES, counts) if n})
    raise RuntimeError('invalid catch totals or inconsistent species counters')


def catch_positions(nav):
    """Use only a stable list matching the accounted bag, never the fish being fought."""
    totals = catch_totals(nav)
    h = nav.human
    bag = h + 0x360
    count = totals['count']
    if not count or count != nav.read_i32(bag) or count > 10000:
        return []
    node = nav.read_ptr(bag + 12)
    records, counts = [], {}
    for _ in range(count):
        node = nav.read_ptr(node + 8)
        # FUN_006082f0 copies position and lure depth to record + 0x34.
        raw = nav.read(nav.read_ptr(node + 4), 64)
        index, weight, x, y, depth = struct.unpack('<ii44xiii', raw)
        if not 0 < index < len(_SPECIES) or min(weight, depth) <= 0 or min(x, y) < 0:
            return []
        species = _SPECIES[index]
        counts[species] = counts.get(species, 0) + 1
        records.append(dict(species=species, weight_g=weight, x_m=x / 100, y_m=y / 100, depth_cm=depth))
    if catch_totals(nav) != totals or nav.human != h:
        raise RuntimeError('catch changed while reading positions')
    if counts != totals['species_counts'] or sum(r['weight_g'] for r in records) != totals['total_weight_g']:
        return []
    return records


def hole_limits(nav, species):
    """FUN_005f77d0: thresholds of just the hole-fit check, not landing probabilities."""
    index = _SPECIES.index(species)
    small, large = struct.iter_unpack('<2i', nav.read(nav.base + 0x346278 + 16 * index, 16))
    if any(low <= 0 or high < low for low, high in (small, large)):
        return None
    return {str(size): dict(full_fit_g=low, zero_fit_above_g=high)
            for size, (low, high) in ((4, small), (6, large))}


def _added_species(before, after):
    if 'species_counts' not in before or after['count'] != before['count'] + 1:
        return None
    old, new = before['species_counts'], after['species_counts']
    changed = [key for key in _SPECIES if new.get(key, 0) != old.get(key, 0)]
    if len(changed) != 1 or new.get(changed[0], 0) != old.get(changed[0], 0) + 1:
        raise RuntimeError('inconsistent species change')
    return changed[0]


def wait_catch(nav, before, timeout_s=120):
    """Observe native landing until the catch bag increases; never force-reel a fish."""
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError('timeout must be finite and positive')
    old_count, old_weight = before['count'], before['total_weight_g']
    if any(type(v) is not int or v < 0 for v in (old_count, old_weight)):
        raise ValueError('previous catch totals must be non-negative integers')
    if not nav.revalidate(): raise RuntimeError('player unavailable')
    human = nav.human; fishing = nav.read_ptr(nav.base + 0x3C84A8)
    if not fishing or nav.read_ptr(fishing + 0x1BC) != human:
        raise RuntimeError('fishing session unavailable')
    hole = nav.read_i32(human + 0x4C0)
    if hole == -1: raise RuntimeError('player has no active hole')
    deadline = time.monotonic() + timeout_s
    candidate = None
    oversized = False
    while time.monotonic() < deadline:
        totals = catch_totals(nav)
        if (nav.human != human or nav.read_ptr(nav.base + 0x3C84A8) != fishing or
                nav.read_ptr(fishing + 0x1BC) != human or nav.read_i32(human + 0x4C0) != hole):
            raise RuntimeError('fishing session changed')
        if totals['count'] < old_count or totals['total_weight_g'] < old_weight:
            raise RuntimeError('catch totals decreased')
        state = nav.read_i32(fishing + 0x3B8)
        oversized |= state == 34  # Native "Fish is too big for the hole!" branch.
        if totals['count'] > old_count:
            # Count and weight are updated separately; require two matching snapshots.
            if totals == candidate and totals['total_weight_g'] > old_weight:
                result = dict(totals, species=_added_species(before, totals),
                              added_count=totals['count'] - old_count,
                              added_weight_g=totals['total_weight_g'] - old_weight)
                if oversized:
                    result['oversized_at_hole'] = True
                return result
            candidate = totals
        elif state in (1, 9, 10, 11, 15, 16, 30, 35):
            lost = FishLost('fish was not landed; catch bag unchanged')
            lost.oversized_at_hole = oversized
            if oversized or state in (15, 16):
                lost.reason = 'line_snapped' if state in (15, 16) else 'oversized_at_hole'
            raise lost
        time.sleep(0.05)
    raise TimeoutError('catch not confirmed; game action may still be running')


def _hole_guard(nav, human, fishing, hole):
    def guard():
        if (not nav.revalidate() or nav.human != human or not fishing or hole == -1 or
                nav.read_ptr(nav.base + 0x3C84A8) != fishing or
                nav.read_ptr(fishing + 0x1BC) != human or nav.read_i32(human + 0x4C0) != hole):
            raise RuntimeError('fishing session changed or unavailable')
        if any(nav.read(nav.base + 0x3C84B8, 8)):
            raise RuntimeError('automatic fishing is not validated for LAN')

    return guard


def _wait_ready(nav, fishing, guard):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        guard()
        state = nav.read_i32(fishing + 0x3B8)
        if (state in (1, 30) and nav.read_i32(fishing + 0x3C0) == state and
                nav.read_i32(fishing + 0x414) == 0 and
                nav.read_i32(nav.anim_obj() + 0x1AC) in (24, 40)):
            return
        time.sleep(0.05)
    raise TimeoutError('rod not ready after attempt; no retry')


def _landing(nav, before, event, timeout_s=120):
    started = time.perf_counter()
    try:
        landed = wait_catch(nav, before, timeout_s=timeout_s)
    except FishLost as lost:
        event.update(outcome='lost', oversized_at_hole=lost.oversized_at_hole)
        if lost.reason:
            event['reason'] = lost.reason
        return None
    finally:
        event['fight_ms'] = round((time.perf_counter() - started) * 1000)
    event.update(outcome='caught', species=landed['species'], added_weight_g=landed['added_weight_g'],
                 oversized_at_hole=landed.get('oversized_at_hole', False))
    return landed


def follow_fight(nav, hole_id: int, timeout_s=120):
    """Resume observing a native fight, including state 34 at the hole. Never force a pull."""
    if not nav.revalidate():
        raise RuntimeError('player unavailable')
    f = nav.read_ptr(nav.base + 0x3C84A8)
    guard = _hole_guard(nav, nav.human, f, hole_id)
    guard()
    before = catch_totals(nav)
    guard()
    if nav.read_i32(f + 0x3B8) not in (12, 13, 34):
        raise RuntimeError('no active native fight; inspect the catch bag')
    result = {}
    _landing(nav, before, result, timeout_s)
    _inspect_raised(nav, f, guard, result)
    guard()
    result['catch'] = catch_totals(nav)
    telemetry.record_landing(nav, hole_id, 'follow', result)
    return result


def lift_lure(nav, hole_id: int, *, attempt_id=None):
    """Retrieve from stable state 2 without a bite. A coincident hook-up is possible."""
    if not nav.revalidate():
        raise RuntimeError('player unavailable')
    human = nav.human
    fishing = nav.read_ptr(nav.base + 0x3C84A8)
    guard = _hole_guard(nav, human, fishing, hole_id)
    guard()
    before = catch_totals(nav)
    snapshot = bite_state(nav)
    if (snapshot['state'] != 2 or snapshot['bite_active'] or snapshot['depth_cm'] <= 0
            or nav.read_i32(fishing + 0x3C0) != 2 or nav.read_i32(nav.anim_obj() + 0x1AC) != 24):
        raise RuntimeError('requires a settled lure without an active bite')
    ack = _pulse_b1(nav, fishing, guard, (9, 12, 13, 35), 2)
    result = dict(outcome='retrieved')
    if ack in (12, 13):
        result['depth_cm'] = snapshot['depth_cm']
        _landing(nav, before, result)
    _inspect_raised(nav, fishing, guard, result)
    result['catch'] = catch_totals(nav)
    guard()
    telemetry.record_landing(nav, hole_id, 'retrieve', result, attempt_id)
    return result


def _inspect_raised(nav, fishing, guard, event):
    _wait_ready(nav, fishing, guard)
    current = equipment_state(nav)['current']
    guard()
    lure = current['lure']
    bait = current['bait']
    if not lure or not lure['available']:
        event.setdefault('reason', 'missing_lure')
        rod = current['rod']
        if rod and rod['lure_id'] is None and not lure and not bait and rod['guide_number']:
            active = nav.read_ptr(fishing + 0x194)
            if active and nav.read_i32(active) == rod['model_id']:
                event['bare_rod'] = rod['guide_number']
    elif bait and bait['group'] in HOOK_OFFSETS:
        event['bait_after'] = dict(group=bait['group'], **bait_state(nav, fishing, bait['group']))
    if event.get('reason') == 'oversized_at_hole' and lure and lure['available']:
        event['lure_retained'] = True
    guard()


# 00487330 selects these LiveBait objects; fish bait has a separate piece cycle.
HOOK_OFFSETS = {'maggot': 0x398, 'bloodworm': 0x39C, 'shrimp': 0x3A0, 'paste': 0x3A4}


def bait_state(nav, fishing, group):
    """Read the active hook object, not the stale inventory copy."""
    pointer = fishing + HOOK_OFFSETS[group]
    obj = nav.read_ptr(pointer)
    if not obj:
        raise RuntimeError(f'active {group} object missing')
    stage, condition = struct.unpack('<ii', nav.read(obj + 12, 8))
    if (not 0 <= stage <= 3 or not 0 <= condition <= 5 or
            nav.read_ptr(pointer) != obj):
        raise RuntimeError(f'invalid or changing {group} state')
    # Conserve scarce shrimp and paste while they still contribute to bites.
    due = condition == 0 if group in ('shrimp', 'paste') else condition <= 1
    if group == 'maggot' and stage == 0:
        due = True
    return dict(stage=stage, condition=condition, refresh_due=due)


def maggot_state(nav, fishing):
    return bait_state(nav, fishing, 'maggot')


def _hook_ready(nav, fishing, current, live=None):
    lure, bait = current['lure'], current['bait']
    if not lure or not lure['available']:
        return False
    if not bait:
        return (lure['group'] == 1 and lure['bait_slot'] is None and
                not lure['compatible_bait_groups'])
    if bait['group'] in HOOK_OFFSETS:
        live = live or bait_state(nav, fishing, bait['group'])
        return live['condition'] > 0
    return bait['on_hook_active']


def _refresh_bait(nav, fishing, current, guard):
    """Native same-bait command (b1+b2); never modify inventory or timers."""
    def ready():
        guard()
        if (nav.read_i32(fishing + 0x3B8) != 30 or nav.read_i32(fishing + 0x3C0) != 30 or
                nav.read_i32(fishing + 0x414) or nav.read_ptr(fishing + 0x184) or
                nav.read_i32(nav.anim_obj() + 0x1AC) not in (24, 40)):
            raise RuntimeError('not ready to change bait')

    ready()
    bait = current['bait']
    if (bait['stock_remaining'] < 1 or equipment_state(nav)['current'] != current or
            not bait_state(nav, fishing, bait['group'])['refresh_due']):
        raise RuntimeError('bait changed, unavailable or not due for replacement')
    ready()
    _pulse_b1(nav, fishing, guard, (23,), 2, rebait=True)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        guard()
        if (nav.read_i32(fishing + 0x3B8) == 30 and nav.read_i32(fishing + 0x3C0) == 30
                and not any(nav.read(nav.base + 0x3BCC7C, 1))):
            after = equipment_state(nav)['current']
            fresh = after['bait']
            ready()
            live = bait_state(nav, fishing, bait['group'])
            if (fresh and fresh['slot'] == bait['slot'] and after['rod'] == current['rod']
                    and fresh['stock_remaining'] == bait['stock_remaining'] - 1
                    and live['stage'] == 3 and live['condition'] == 5):
                return live
            raise RuntimeError('bait replacement not confirmed; inspect before retrying')
        time.sleep(0.05)
    raise TimeoutError('bait change may still be running; do not retry blindly')


# Each level is a COM Y target held for the given time, not a physical depth.
_STROKES = {
    'rise': (0.18, (20, 26, 32, 38, 44, 50, 50, 40, 30, 20, 10)),
    'steps': (0.22, (20, 20, 35, 35, 50, 50, 25)),
    'glide': (0.14, (50, 50, 40, 30, 20, 10)),
    'hold': (0.25, (20, 20, 20, 15, 10)),
}


_LANDING_STATES = (12, 13, 34, 14)  # Fight, hole check or catch being registered.


def _motion(nav, fishing, guard, direction, *, amplitude=20, allow_passive=False,
            stroke=None, until=math.inf):
    """Return the observed game state, or 0 for a safely restored unconfirmed motion."""
    if amplitude not in (20, 50):
        raise ValueError('unsupported jig amplitude')
    interval, levels = _STROKES[stroke] if stroke else (0, (amplitude,))
    if stroke and (direction or levels[0] != amplitude):
        raise ValueError('invalid jig stroke')
    guard()
    p, i = nav.read_ptr, nav.read_i32
    controller = p(nav.base + 0x3BC7B8)

    def owned():
        if not controller or p(nav.base + 0x3BC7B8) != controller or i(controller) != -1:
            raise RuntimeError('controller unavailable or changed')

    def require_idle():
        owned()
        if (any(nav.read(controller + 4, 1)) or any(nav.read(controller + 8, 8)) or
                any(nav.read(controller + 0x20, 7)) or any(nav.read(nav.base + 0x3BCD54, 2))):
            raise RuntimeError('COM controller is busy')
        if (i(fishing + 0x3B8) != 2 or i(fishing + 0x3C0) != 2 or
                i(nav.anim_obj() + 0x1AC) != 24 or not p(fishing + 0x5B0)):
            raise RuntimeError('requires a settled lure and active depth control')

    require_idle()
    rod_y = i(fishing + 0x4F0)
    depth = i(fishing + 0x414) if allow_passive else None
    acknowledged = True
    offset, value = (0x20, direction) if direction else (12, -amplitude)
    if not direction and (rod_y < -1777 + 2 * (max(levels) - 20) or i(nav.base + 0x3BCCC4)):
        raise RuntimeError('rod not centered for jig')
    guard()
    try:
        nav._write(controller + offset, value)
        nav._write(controller + 4, 1, size=1)
        deadline = time.monotonic() + 0.6
        while time.monotonic() < deadline:
            guard()
            owned()
            state = i(fishing + 0x3B8)
            if allow_passive and state in _LANDING_STATES:
                return state
            if direction:
                if state == 19 and i(controller + offset) == 0:
                    telemetry.mark('reel', direction)
                    break
            elif state == 4 and i(fishing + 0x4F0) < rod_y:
                telemetry.mark('jig', amplitude)
                break
            time.sleep(0.005)
        else:
            telemetry.mark('motion_timeout', dict(direction=direction, state=i(fishing + 0x3B8),
                                                   next_state=i(fishing + 0x3C0), rod_y=i(fishing + 0x4F0)))
            # COM can trigger a jig instead of reeling (00490060). Disconnect, never replay.
            if not allow_passive or (direction and not (i(fishing + 0x3B8) == i(fishing + 0x3C0) == 4)):
                raise TimeoutError('motion not acknowledged; inspect lure before retrying')
            acknowledged = False
        if acknowledged and stroke:
            # Hold one connected axis. Never press again to approximate a long lift.
            for level in levels:
                stop = min(until, time.monotonic() + interval)
                while time.monotonic() < stop:
                    guard()
                    snapshot = bite_state(nav)
                    if snapshot['bite_active'] or snapshot['state'] in _LANDING_STATES:
                        telemetry.mark('stroke_bite', stroke)
                        return snapshot['state']  # finally neutralizes the axis before detection
                    owned()
                    if (snapshot['state'] not in (2, 4, 5) or i(fishing + 0x3C0) not in (2, 4, 5)
                            or snapshot['depth_cm'] <= 0 or i(nav.anim_obj() + 0x1AC) != 24
                            or i(controller + offset) != value or not any(nav.read(controller + 4, 1))
                            or any(nav.read(controller + 0x20, 7))):
                        raise RuntimeError('stroke interrupted; inspect rod and controller')
                    if value != -level:
                        nav._write(controller + offset, -level)
                        value = -level
                    time.sleep(0.02)
                telemetry.mark('stroke_level', (stroke, -value, i(fishing + 0x4F0), i(fishing + 0x414)))
                if time.monotonic() >= until:
                    break
    finally:
        owned()
        try:
            if i(controller + offset) == value:
                nav._write(controller + offset, 0)
            if not direction:
                # COM axes are interpolated; let the game consume the return stroke.
                deadline = time.monotonic() + 0.4
                while time.monotonic() < deadline:
                    owned()
                    if not i(nav.base + 0x3BCCC4):
                        break
                    time.sleep(0.01)
        finally:
            owned()
            nav._write(controller + 4, 0, size=1)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        guard()
        state = i(fishing + 0x3B8)
        if allow_passive and state in _LANDING_STATES:
            return state
        if state == i(fishing + 0x3C0) == 2:
            time.sleep(0.08)  # The physics update trails the reel animation.
            guard()
            if not acknowledged:
                require_idle()
                if (depth <= 0 or i(fishing + 0x414) != depth or i(fishing + 0x4F0) != rod_y or
                        i(nav.base + 0x3BCCC4)):
                    raise TimeoutError('unconfirmed motion; lure or controller not safely restored')
            return state if acknowledged else 0
        time.sleep(0.01)
    guard()
    telemetry.mark('settle_timeout', dict(direction=direction, state=i(fishing + 0x3B8),
                                         next_state=i(fishing + 0x3C0), depth_cm=i(fishing + 0x414)))
    raise TimeoutError('lure not settled after motion')


def _validate_depth(depth_cm, bottom):
    if type(depth_cm) is not int or not 50 <= depth_cm <= bottom - 5:
        raise ValueError('depth must be 50 cm or deeper and at least 5 cm above bottom')


def present_lure(nav, hole_id, *, depth_cm=None, jig=False, _until=math.inf, _auto=False):
    """Move an already lowered lure via COM, never by writing physics fields."""
    if depth_cm is None and not jig:
        raise ValueError('specify a depth or request a jig')
    if not nav.revalidate():
        raise RuntimeError('player unavailable')
    fishing = nav.read_ptr(nav.base + 0x3C84A8)
    guard = _hole_guard(nav, nav.human, fishing, hole_id)
    guard()
    bottom = nav.read_i32(fishing + 0x420)
    if depth_cm is not None:
        _validate_depth(depth_cm, bottom)
    steps = 0
    jigged = False
    previous_error = None
    while True:
        guard()
        snapshot = bite_state(nav)
        guard()
        depth = snapshot['depth_cm']
        if _auto and snapshot['state'] in _LANDING_STATES:
            return dict(depth_cm=depth, reached=False, landing_during_reel=snapshot['state'])
        if snapshot['state'] != 2 or not 0 < depth <= bottom:
            raise RuntimeError('requires a settled lure in the water')
        error = 0 if depth_cm is None else depth_cm - depth
        reached = abs(error) <= 20
        if (snapshot['bite_active'] or jigged or (reached and not jig)
                or (_until != math.inf and time.monotonic() >= _until)):
            return dict(depth_cm=depth, requested_cm=depth_cm, reached=reached,
                        steps=steps, jigged=jigged, bite_active=snapshot['bite_active'])
        if reached:
            _motion(nav, fishing, guard, 0)
            jigged = True
        else:
            if steps >= 60 or (previous_error is not None and abs(error) >= previous_error):
                raise RuntimeError('depth target not reached; stopped without further input')
            previous_error = abs(error)
            state = _motion(nav, fishing, guard, 1 if error > 0 else -1, allow_passive=_auto)
            if _auto and (not state or state in _LANDING_STATES):
                result = dict(depth_cm=depth, requested_cm=depth_cm, reached=False, steps=steps)
                if state:
                    result['landing_during_reel'] = state
                else:
                    result['passive_reason'] = 'reel_triggered_jig'
                return result
            steps += 1


# Trial patterns: (short impulse or shaped stroke, rest seconds after settling).
_PATTERNS = {
    'balance_sweep': ((50, 4.2), ('glide', 5.0)),
    'vertical_pulse': ((20, 1.1), (50, 2.8)),
    'micro_burst': ((20, 0.45), (20, 0.45), (50, 2.5), ('steps', 3.0)),
    'spoon_lift': (('rise', 2.0), (50, 3.2)),
}


def default_profile(lure_id):
    if 16 <= lure_id < 32:
        return 'balance_sweep'
    if 40 <= lure_id < 48:
        return 'micro_burst'
    if 32 <= lure_id < 40:
        return 'spoon_lift'
    return 'vertical_pulse'


def _fish_window(nav, fishing, guard, event, timeout_s, min_score, profile, *,
                 pattern=None, signals=None, quiet_s=None, accept_score=None):
    """Keep one deadline. A motion timeout must never look like empty water."""
    def passive(seconds):
        if seconds <= 0:
            return None
        try:
            return wait_bite(nav, seconds, min_score=min_score)
        except TimeoutError:
            return None

    if not profile:
        return passive(timeout_s)
    start = time.monotonic()
    deadline = start + timeout_s
    pause = 1.2  # Let the initial drop/reel movement clear.
    if pattern is None:
        pattern = _PATTERNS[profile]
    event.update(presentation=profile, jigged=False)
    event.setdefault('jigs', 0)
    previous_jigs = event['jigs']
    while True:
        # A weak signal anywhere in this drop keeps the original deadline.
        early = quiet_s is not None and signals is not None and not signals and timeout_s > quiet_s
        until = start + quiet_s if early else deadline
        now = time.monotonic()
        remaining = until - now
        if remaining <= 0:
            if early:
                event.update(quiet_timeout=True, window_s=round(min(timeout_s, now - start), 3))
            return None
        try:
            return wait_bite(nav, min(pause, remaining), min_score=min_score, accept_score=accept_score)
        except TimeoutError:
            if time.monotonic() >= until:
                if early:
                    continue
                return None
        guard()
        snapshot = bite_state(nav)
        if snapshot['hooked'] or (snapshot['biting'] and snapshot['strike_score'] >= min_score):
            return snapshot
        if snapshot['bite_active'] or snapshot['state'] != 2:
            pause = 0.25
            continue
        action, pause = pattern[(event['jigs'] - previous_jigs) % len(pattern)]
        stroke = action if isinstance(action, str) else None
        amplitude = _STROKES[stroke][1][0] if stroke else action
        state = _motion(nav, fishing, guard, 0, amplitude=amplitude, allow_passive=True,
                        stroke=stroke, until=until)
        if state in _LANDING_STATES:
            event['landing_during_jig'] = state
            return dict(hooked=True, strike_score=None)
        if not state:
            event['passive_reason'] = 'unconfirmed_jig'
            return passive(deadline - time.monotonic())
        event['jigs'] += 1
        event['jigged'] = True


def fish_hole(nav, attempts: int, *, min_score=80, bite_timeout_s=60, depth_cm=None, jig=False,
              fish_until=math.inf, next_depths=(), stop_on_quiet=False,
              window_options=None, metadata=None):
    """Fish one local hole. Rates include recovery, not travel or drilling.

    With jig=True, window_options(rig, trace, index) may supply a profile name,
    a sequence of (stroke, pause) pairs and an optional accept_score predicate.
    Trace is None unless telemetry is enabled. Depths are in centimetres.
    """
    if type(attempts) is not int or attempts < 1:
        raise ValueError('attempts must be a positive integer')
    if type(min_score) is not int or min_score < 1:
        raise ValueError('min_score must be a positive integer')
    if not math.isfinite(bite_timeout_s) or bite_timeout_s <= 0:
        raise ValueError('bite timeout must be finite and positive')
    start = time.monotonic()
    totals = catch_totals(nav)
    human = nav.human
    fishing = nav.read_ptr(nav.base + 0x3C84A8)
    hole = nav.read_i32(human + 0x4C0)

    guard = _hole_guard(nav, human, fishing, hole)
    guard()
    if depth_cm is not None:
        _validate_depth(depth_cm, nav.read_i32(fishing + 0x420))
    for target in next_depths:
        _validate_depth(target, nav.read_i32(fishing + 0x420))
    events = []
    count = grams = 0
    stop = 'attempt_limit'
    for _ in range(attempts):
        clock = match_state(nav)
        # Autonomous runs cap the bite window and retrieve; standalone fish leaves the lure down.
        required = 12 if math.isfinite(fish_until) else bite_timeout_s + 120
        if clock['remaining_s'] <= clock['return_reserve_s'] + required:
            stop = 'return_due'
            break
        current = equipment_state(nav)['current']
        guard()
        model = nav.read_ptr(fishing + 0x194)
        if not model or not current['rod'] or nav.read_i32(model) != current['rod']['model_id']:
            raise RuntimeError('active rod does not match inventory')
        if catch_totals(nav) != totals:
            raise RuntimeError('unexpected catch change between attempts')
        event = {}
        live = None
        bait = current['bait']
        if bait and bait['group'] in HOOK_OFFSETS:
            live = bait_state(nav, fishing, bait['group'])
            if live['refresh_due'] and bait['stock_remaining'] > 0:
                live = _refresh_bait(nav, fishing, current, guard)
                event['bait_replaced'] = bait['key']
            event[bait['group']] = live
        if not _hook_ready(nav, fishing, current, live):
            stop = 'no_active_bait'
            break
        with telemetry.attempt(nav, fishing, hole, current, event, min_score=min_score,
                              timeout_s=bite_timeout_s, requested_cm=depth_cm, jig=jig,
                              next_depths=next_depths, **(metadata or {})) as trace:
            guard()
            event['depth_cm'] = lower_lure(nav, _guard=guard)
            events.append(event)
            bite = None
            window = 0
            for index, target in enumerate((depth_cm, *next_depths)):
                if target is not None:
                    guard()
                    position = present_lure(nav, hole, depth_cm=target, _until=fish_until, _auto=True)
                    event.update(position)
                    if position.get('landing_during_reel'):
                        bite = dict(hooked=True, strike_score=None)
                        break
                window = bite_timeout_s
                if fish_until != math.inf:
                    window = min(window, max(0, fish_until - time.monotonic()))
                if not window:
                    break
                if next_depths:
                    event.setdefault('depths_cm', []).append(event['depth_cm'])
                event['window_s'] = round(window, 3)
                options = {}
                profile = None
                if jig and not event.get('passive_reason'):
                    if window_options:
                        options = dict(window_options(current, trace, index))
                        profile = options.pop('profile')
                    else:
                        profile = default_profile(current['lure']['id'])
                bite = _fish_window(nav, fishing, guard, event, window, min_score, profile, **options)
                if bite or event.get('passive_reason') or event.get('reached') is False:
                    break
                if window < bite_timeout_s and not event.get('quiet_timeout'):
                    break
                if index < len(next_depths):
                    if index == 0 and stop_on_quiet and event.get('quiet_timeout'):
                        break
                    event.pop('quiet_timeout', None)
                elif next_depths:
                    event['depths_complete'] = True
            if bite is None:
                limited = window < bite_timeout_s and not event.get('quiet_timeout')
                stop = 'time_limit' if limited else 'bite_timeout'
                event['outcome'] = 'bite_timeout'
                break  # Lure remains in the water.
            guard()
            if not bite.get('hooked') and bite.get('depth_cm', 0) > 0:
                event['depth_cm'] = bite['depth_cm']
            event['score_at_detection'] = bite['strike_score']
            if not bite.get('hooked') and bite['strike_score'] < min_score:
                event['weak_plateau'] = True
            event['hooked'] = bool(bite.get('hooked') or strike(nav, _guard=guard))
            if not event['hooked']:
                event['outcome'] = 'miss'
            else:
                landed = _landing(nav, totals, event)
                if landed:
                    guard()
                    totals = {key: landed[key] for key in totals}
                    count += landed['added_count']
                    grams += landed['added_weight_g']
            _inspect_raised(nav, fishing, guard, event)
            if event.get('reason'):
                stop = 'inspect_tackle'
                break
    guard()
    elapsed = time.monotonic() - start
    return dict(hole_id=hole, attempts=events, stop=stop, elapsed_s=round(elapsed, 2),
                added_count=count, added_weight_g=grams,
                fish_per_minute=round(count * 60 / elapsed, 2),
                grams_per_minute=round(grams * 60 / elapsed, 2))


if __name__ == "__main__":
    with Nav() as nav:
        print("Ready at hole", drill(nav))
