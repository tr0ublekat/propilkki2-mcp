"""Single seated equipment requests, Pro Pilkki 2 v2.0.7. No item or stock writes."""
import struct
import time

from pp2.equipment import equipment_state
from pp2.fishing import _hole_guard
from pp2.match import match_state

_KEY = {'rod': 'guide_number', 'lure': 'id', 'bait': 'slot'}
# Selector offset, selection state, native work state, post-selection result offset.
_COMMANDS = {'rod': (0x1C8, 25, 26, 12), 'lure': (0x1C0, 20, 21, 0xF4),
             'bait': (0x1C4, 22, 24, 12)}


def _check_local(nav, identity):
    h, match, holder = identity
    if (not nav.revalidate() or nav.human != h or nav.read_ptr(h + 0x52C) != match or
            nav.read_ptr(h + 0x528) != holder or any(nav.read(nav.base + 0x3C84B8, 8))):
        raise RuntimeError('local round changed; inspect state')
    _check_controller(nav)


def _check_controller(nav):
    c = nav.read_ptr(nav.base + 0x3BC7B8)
    if (not c or nav.read_i32(c) != -1 or any(nav.read(c + 4, 1)) or
            any(nav.read(c + 0x20, 7)) or any(nav.read(nav.base + 0x3BCD54, 2))):
        raise RuntimeError('COM controller is busy')


def change_drill(nav, slot):
    """Queue one local start-area drill toggle; verify the actual human model."""
    if type(slot) is not int or slot not in (0, 1):
        raise ValueError('expected drill slot 0 or 1')
    h, p, i = nav.human, nav.read_ptr, nav.read_i32
    identity = h, p(h + 0x52C), p(h + 0x528)
    inventory, animator = p(h + 0x434), nav.anim_obj()
    request = h + 0x4E9
    mode = nav.base + 0x3C6904

    def check():
        _check_local(nav, identity)
        if (not inventory or p(h + 0x434) != inventory or nav.anim_obj() != animator or
                i(h + 0x4C0) != -1 or i(animator + 0x1AC) != 5 or i(animator + 0x1B0) != -1 or
                nav.rod_active() or i(mode) != 20 or i(mode + 4) != 20 or i(mode + 8) != 1):
            raise RuntimeError('requires standing idle in map mode')

    def model_matches(index):
        model = p(h + 0x5C0)
        path = f'gfx\\obj/hum/newkair{4 + 2 * index}_2.obj'.encode() + b'\0'
        return model and nav.read(model + 0x609, len(path)) == path

    check()
    clock = match_state(nav)
    if not clock['in_weigh_in_area'] or clock['remaining_s'] < 65:
        raise RuntimeError('drill change requires start area and at least 65 seconds')
    before = equipment_state(nav)
    old = before['current']['drill']['slot']
    available = any(d['slot'] == slot and d['available'] for d in before['drills'])
    if not available or not model_matches(old) or any(nav.read(request, 1)):
        raise RuntimeError('unavailable drill, pending change or mismatched model')
    if old == slot:
        return before['current']['drill']
    # FUN_0063ca80: respect the 1500 ms selection delay before publishing the semantic request.
    deadline = time.monotonic() + 10
    while True:
        check()
        if i(identity[1] + 0x64) <= round(clock['remaining_s'] * 100) - 150:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError('game clock stalled; drill not requested')
        time.sleep(0.05)
    status = match_state(nav)
    if (not status['in_weigh_in_area'] or status['remaining_s'] < 61 or equipment_state(nav) != before or
            not model_matches(old) or any(nav.read(request, 1))):
        raise RuntimeError('drill selection changed before request')
    check()
    nav._write(request, 1, size=1)
    while time.monotonic() < deadline:
        time.sleep(0.05)
        check()
        if not any(nav.read(request, 1)) and i(inventory + 0x164) == slot and model_matches(slot):
            after = equipment_state(nav)
            if (after['current']['drill']['slot'] != slot or
                    any(before[key] != after[key] for key in ('drills', 'rods', 'lures', 'baits'))):
                raise RuntimeError('unexpected inventory change after drill selection')
            return after['current']['drill']
    raise TimeoutError('drill change not confirmed; inspect before retrying')


def _row(nav, selector, payload):
    items = nav.read_ptr(nav.read_ptr(selector + 4) + 8)
    count = nav.read_i32(items)
    if not payload or not 2 <= count <= 11:
        raise RuntimeError('invalid selector list')
    node = nav.read_ptr(items + 12)
    matches = []
    for index in range(count):
        node = nav.read_ptr(node + 8)
        item = nav.read_ptr(node + 4)
        if nav.read_ptr(item + 8) == payload:
            matches.append(index)
    if len(matches) != 1 or not matches[0]:
        raise RuntimeError('selection not uniquely available')
    return matches[0]


def _check_models(nav, fishing, current):
    rod = nav.read_ptr(fishing + 0x194)
    lure = nav.read_ptr(fishing + 0x190)
    selected = current['rod']
    if (not rod or not lure or not selected or not selected['guide_number'] or
            not selected['available'] or nav.read_i32(rod) != selected['model_id'] or
            not current['lure'] or not current['lure']['available']):
        raise RuntimeError('requires an active ordinary rod and lure')
    group, slot = divmod(current['lure']['id'], 16)
    prefix = ('pysty', 'tasari', 'specia')
    if group >= len(prefix):
        raise RuntimeError('passive gear is unsupported')
    path = f'gfx\\3ds/lures/{prefix[group]}{slot + 1}.3ds\0'.encode('ascii')
    if nav.read(lure + 8, len(path)) != path:
        raise RuntimeError('deployed lure differs from inventory')


def _target(snapshot, kind, number):
    key = _KEY[kind]
    item = next((v for v in snapshot[kind + 's'] if v[key] == number), None)
    if not item or not item.get('available', True):
        raise ValueError('item unavailable')
    current = snapshot['current']
    if current[kind] and current[kind][key] == number:
        return None
    if kind == 'rod':
        if not any(l['id'] == item['lure_id'] and l['available'] and l['id'] < 48
                   for l in snapshot['lures']):
            raise ValueError('requested rod has no usable lure')
    elif kind == 'bait':
        if item['stock_remaining'] < 1 or item['group'] not in current['lure']['compatible_bait_groups']:
            raise ValueError('bait depleted or incompatible')
    elif number >= 48 or any(r['lure_id'] == number for r in snapshot['rods']):
        raise ValueError('requires a free ordinary lure; select its rod instead')
    return item


def change_gear(nav, hole_id: int, kind: str, number: int):
    """Request one rod (1..4), unmounted lure (0..47) or different bait (0..9)."""
    if kind not in _COMMANDS or type(number) is not int or type(hole_id) is not int:
        raise ValueError('expected gear kind, integer item number and hole ID')
    before = equipment_state(nav)
    human = nav.human
    p, i = nav.read_ptr, nav.read_i32
    f = p(nav.base + 0x3C84A8)
    guard = _hole_guard(nav, human, f, hole_id)
    guard()
    inv = p(human + 0x434)
    offset, selecting, working, result = _COMMANDS[kind]
    selector = p(f + offset)

    def check():
        guard()
        if (not selector or p(f + offset) != selector or p(human + 0x434) != inv or
                p(selector + (4 if kind == 'lure' else 0)) != inv or i(f + 0x414)):
            raise RuntimeError('selection context changed')
        c = p(nav.base + 0x3BC7B8)
        if (not c or i(c) != -1 or any(nav.read(c + 4, 1)) or any(nav.read(c + 0x24, 3)) or
                any(nav.read(nav.base + 0x3BCD54, 2))):
            raise RuntimeError('controller busy')

    def idle(state):
        check()
        return (i(f + 0x3B8) == i(f + 0x3C0) == state and not p(f + 0x184) and
                not i(selector + result) and i(nav.anim_obj() + 0x1AC) in (24, 40))

    def cancel_selection():
        if not idle(selecting):
            raise RuntimeError('selection no longer idle; inspect before retrying')
        nav._write(f + 0x3C0, initial)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if idle(initial):
                return
            time.sleep(0.02)
        raise TimeoutError('selection cancellation not confirmed')

    initial = i(f + 0x3B8)
    if initial not in (1, 30) or not idle(initial):
        raise RuntimeError('requires seated idle with lure above water')
    current = before['current']
    if kind == 'rod' and current['rod'] and current['rod']['lure_id'] is None and not current['lure']:
        # A snapped line leaves the old lure mesh loaded. Only switch to a different equipped rod.
        active = p(f + 0x194)
        if (not active or i(active) != current['rod']['model_id'] or
                current['rod']['guide_number'] == number or current['bait']):
            raise RuntimeError('cannot confirm bare rod after line break')
    else:
        _check_models(nav, f, current)
    target = _target(before, kind, number)
    if target is None:
        return before['current']
    if kind == 'lure':
        if i(selector + 0x30 + 4 * number) != -1:
            raise RuntimeError('lure reservation changed')
        fields = [(0xF0, number // 16), (0xF8, number % 16)]
    else:
        base = 0x13C if kind == 'rod' else 0x100
        payload = p(inv + base + target['slot'] * 4)
        fields = [(16, _row(nav, selector, payload))]
    if equipment_state(nav) != before or not idle(initial):
        raise RuntimeError('gear changed before request')
    nav._write(f + 0x3C0, selecting)
    start = time.monotonic()
    # First render clears old results. Publish only after a full selection tick.
    while time.monotonic() - start < 2:
        check()
        if i(f + 0x3B8) == i(f + 0x3BC) == i(f + 0x3C0) == selecting:
            break
        time.sleep(0.005)
    else:
        raise TimeoutError('selection not ready; inspect game before retrying')
    for off, value in fields:
        if not idle(selecting):
            raise RuntimeError('selection interrupted')
        if i(selector + off) != value:
            nav._write(selector + off, value)
    if equipment_state(nav) != before or not idle(selecting) or any(
            i(selector + off) != value for off, value in fields):
        raise RuntimeError('selection payload changed')
    # FUN_00649810 snapshots and clears the draw counters at presentation.
    # Submit after the selector reset, before the next update. Never spam the result.
    counters = nav.base + 0x3C8AE8
    deadline = time.monotonic() + 1.5  # Background frames can take over 400 ms.
    drawing = False
    while time.monotonic() < deadline:
        draws, previous = struct.unpack('<II', nav.read(counters, 8))
        if 0 < draws < previous:
            drawing = True
        if drawing and draws == previous and draws:
            break
    else:
        cancel_selection()
        raise TimeoutError('no complete frame; selection not submitted')
    if not idle(selecting) or any(i(selector + off) != value for off, value in fields):
        raise RuntimeError('selection interrupted')
    nav._write(selector + result, 1)
    accepted = False
    while time.monotonic() - start < 16:
        check()
        state = i(f + 0x3B8)
        if state == working:
            accepted = True
        elif accepted and state in (1, 30) and idle(state):
            after = equipment_state(nav)
            check()
            current = after['current']
            _check_models(nav, f, current)
            if (current[kind] is None or current[kind][_KEY[kind]] != number or
                    current['drill'] != before['current']['drill']):
                raise RuntimeError('selection not confirmed')
            if kind == 'bait' and current['bait']['stock_remaining'] != target['stock_remaining'] - 1:
                raise RuntimeError('bait debit not confirmed')
            if kind == 'rod' and (after['baits'] != before['baits'] or after['rods'] != before['rods']):
                raise RuntimeError('unexpected rig or stock change')
            return current
        elif not accepted and time.monotonic() - start > 2 and idle(selecting):
            cancel_selection()
            raise RuntimeError('selection not accepted; returned to idle without retrying')
        time.sleep(0.02)
    raise TimeoutError('gear change not confirmed; do not repeat blindly')
