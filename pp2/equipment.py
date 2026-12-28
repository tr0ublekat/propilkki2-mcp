#!/usr/bin/env python3
"""Read PP2 2.0.7 inventory and resolve tackle proposals; no validated gear changer yet."""
import json
from pathlib import Path
import struct

CATALOG = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))
LURE_NAMES = {item['id']: item for item in CATALOG['lures']}
BAIT_GROUPS = ('maggot', 'bloodworm', 'shrimp', 'paste', 'fish_bait')
BAIT_TYPES = (0, 0, 0, 0, 1, 2, 3, 3, 3, 4, -1)


def _stock(encoded):
    # FUN_0058e680; keep uint32 arithmetic, then interpret the native signed count.
    value = ((encoded ^ 0xFEEF) - 0x39DF) & 0xFFFFFFFF
    if value >= 0x80000000:
        value -= 0x100000000
    if value < 0:
        raise RuntimeError('invalid bait stock')
    return value


def _snapshot(nav, inventory):
    header = nav.read(inventory, 0x168)
    pointers = struct.unpack_from('<75I', header)
    rods = struct.unpack_from('<7I', header, 0x13C)
    drills = struct.unpack_from('<2I', header, 0x15C)
    lures = [None if not p else (nav.read(p + 8, 13), nav.read(p + 0x238, 20),
                                 nav.read(p + 0x28C, 8)) for p in pointers[:64]]
    baits = [None if not p else nav.read(p, 24) for p in pointers[64:]]
    return (header, lures, baits,
            [None if not p else nav.read(p, 20) for p in rods],
            [None if not p else nav.read(p, 16) for p in drills])


def equipment_state(nav):
    """Return inventory-selected tackle and stock, or fail if the snapshot changed.

    Stock excludes already mounted bait. bait_condition_raw is NOT a stock count.
    This does not select equipment or assert that a proposed setup is usable now.
    """
    if not nav.revalidate():
        raise RuntimeError('player unavailable')
    human = nav.human
    inventory = nav.read_ptr(human + 0x434)
    if not inventory:
        raise RuntimeError('inventory unavailable')

    def check_session():
        if (not nav.revalidate() or nav.human != human or
                nav.read_ptr(human + 0x434) != inventory):
            raise RuntimeError('player/inventory changed while reading equipment')

    snapshot = _snapshot(nav, inventory)
    check_session()
    if _snapshot(nav, inventory) != snapshot:
        raise RuntimeError('equipment changed while reading; retry the read')
    check_session()
    header, lure_raw, bait_raw, rod_raw, drill_raw = snapshot
    rod_index = struct.unpack_from('<i', header, 0x158)[0]
    drill_index = struct.unpack_from('<i', header, 0x164)[0]
    if not -1 <= rod_index < 7 or not 0 <= drill_index < 2:
        raise RuntimeError('invalid selected rod/drill index')
    lure_pointers = struct.unpack_from('<64I', header)
    bait_pointers = struct.unpack_from('<11I', header, 0x100)
    lure_slots = {p: i for i, p in enumerate(lure_pointers) if p}
    bait_slots = {p: i for i, p in enumerate(bait_pointers) if p}
    if len(lure_slots) != sum(bool(p) for p in lure_pointers) or len(bait_slots) != sum(bool(p) for p in bait_pointers):
        raise RuntimeError('duplicate inventory item pointers')

    baits = []
    for slot, raw in enumerate(bait_raw):
        if raw is None:
            raise RuntimeError('missing bait inventory object')
        kind, color, native_slot, consume, stock, initial = struct.unpack('<4i2I', raw)
        if native_slot != slot or kind != BAIT_TYPES[slot]:
            raise RuntimeError('bait inventory metadata mismatch')
        if slot < 10:
            baits.append(dict(CATALOG['baits'][slot], group=BAIT_GROUPS[kind],
                              stock_remaining=_stock(stock), initial_stock=_stock(initial)))

    lures = []
    for slot, raw in enumerate(lure_raw):
        if raw is None:
            continue
        identity, compatibility, mounting = raw
        native_id, group, index, available = struct.unpack('<3iB', identity)
        if native_id != slot or (group, index) != divmod(slot, 16) or slot not in LURE_NAMES:
            raise RuntimeError('lure inventory metadata mismatch')
        bait_pointer, condition = struct.unpack('<Ii', mounting)
        if bait_pointer and bait_pointer not in bait_slots:
            raise RuntimeError('mounted bait is outside current inventory')
        if condition < 0:
            raise RuntimeError('invalid mounted bait condition')
        bait_slot = bait_slots.get(bait_pointer)
        if bait_slot == 10:
            bait_slot = None  # Native no-bait sentinel, not a real stock item.
        allowed = [BAIT_GROUPS[i] for i, flag in enumerate(struct.unpack('<5i', compatibility)) if flag]
        lures.append(dict(LURE_NAMES[slot], available=bool(available),
                          compatible_bait_groups=allowed, bait_slot=bait_slot,
                          bait_condition_raw=condition))
    by_lure = {item['id']: item for item in lures}

    rods = []
    for slot, raw in enumerate(rod_raw):
        if raw is None:
            continue
        model, type_code, available, native_slot, lure_pointer = struct.unpack('<4iI', raw)
        if native_slot != slot or (lure_pointer and lure_pointer not in lure_slots):
            raise RuntimeError('rod inventory metadata mismatch')
        rods.append(dict(CATALOG['rods'][slot], model_id=model, type_code=type_code,
                         available=bool(available), lure_id=lure_slots.get(lure_pointer)))
    by_rod = {item['slot']: item for item in rods}
    if rod_index >= 0 and rod_index not in by_rod:
        raise RuntimeError('selected rod object unavailable')

    drills = []
    for slot, raw in enumerate(drill_raw):
        if raw is None:
            continue
        available, kind, calibration, native_slot = struct.unpack('<4i', raw)
        if native_slot != slot or kind != slot:
            raise RuntimeError('drill inventory metadata mismatch')
        drills.append({'slot': slot, 'available': bool(available), 'diameter_inches': (4, 6)[kind],
                       'calibration_seconds': calibration})
    by_drill = {item['slot']: item for item in drills}
    if drill_index not in by_drill:
        raise RuntimeError('selected drill object unavailable')

    rod = by_rod.get(rod_index)
    lure = by_lure.get(rod['lure_id']) if rod else None
    bait = dict(baits[lure['bait_slot']]) if lure and lure['bait_slot'] is not None else None
    if bait is not None:
        bait['condition_raw'] = lure['bait_condition_raw']
        bait['on_hook_active'] = lure['bait_condition_raw'] > 0
    return {'current': {'rod': rod, 'lure': lure, 'bait': bait, 'drill': by_drill[drill_index]},
            'rods': rods, 'lures': lures, 'baits': baits, 'drills': drills}


def resolve_tackle(proposal, equipment):
    """Check stock/availability and bait-group compatibility; do not execute a plan."""
    if not isinstance(proposal, dict) or not isinstance(equipment, dict):
        raise ValueError('proposal and equipment must be dictionaries')
    number = proposal.get('rod_guide_number')
    diameter = proposal.get('drill_inches')
    name = proposal.get('lure_name_fi')
    bait_request = proposal.get('bait')
    bait_keys = {b['key'] for b in CATALOG['baits']} | set(BAIT_GROUPS)
    if (type(number) is not int or number not in (1, 2, 3, 4) or
            type(diameter) is not int or diameter not in (4, 6) or
            not isinstance(name, str) or not name or 'bait' not in proposal or
            (bait_request is not None and
             (not isinstance(bait_request, str) or bait_request not in bait_keys))):
        raise ValueError('invalid tackle proposal')
    if any(not isinstance(equipment.get(k), list) for k in ('rods', 'lures', 'baits', 'drills')):
        raise ValueError('equipment must come from equipment_state()')
    current = equipment.get('current')
    if not isinstance(current, dict) or any(k not in current for k in ('rod', 'lure', 'bait', 'drill')):
        raise ValueError('equipment has no current tackle')
    rod = next((r for r in equipment['rods'] if r['guide_number'] == number and r['available']), None)
    lure = next((l for l in equipment['lures'] if l['guide_name_fi'] == name and l['available']), None)
    drill = next((d for d in equipment['drills'] if d['diameter_inches'] == diameter and d['available']), None)
    issues = []
    for item, label in ((rod, 'rod'), (lure, 'lure'), (drill, 'drill')):
        if item is None: issues.append(label + ' unavailable')
    if rod and not any(l['id'] == rod['lure_id'] and l['available'] and l['id'] < 48
                       for l in equipment['lures']):
        issues.append('rod has no usable lure')
    bait = None
    if bait_request is not None:
        candidates = [b for b in equipment['baits']
                      if b['key'] == bait_request or b['group'] == bait_request]
        mounted = next((b for b in candidates if lure and lure['bait_slot'] == b['slot'] and
                        lure['bait_condition_raw'] > 0), None)
        bait = mounted or next((b for b in candidates if b['stock_remaining'] > 0), None)
        if bait is None:
            issues.append('bait unavailable: no spare stock or active bait already on this lure')
        elif lure and bait['group'] not in lure['compatible_bait_groups']:
            issues.append('bait group incompatible with lure')
    resolved = {'rod_slot': rod['slot'] if rod else None, 'lure_id': lure['id'] if lure else None,
                'bait_slot': 10 if bait_request is None else bait['slot'] if bait else None,
                'drill_slot': drill['slot'] if drill else None}
    changes = []
    for key, item, field in (('rod', rod, 'slot'), ('lure', lure, 'id'), ('drill', drill, 'slot')):
        if item and (current[key] is None or current[key][field] != item[field]): changes.append(key)
    # Bait belongs to the target lure; changing rods/lures can reuse its existing mount.
    if lure and ((bait_request is None and lure['bait_slot'] is not None) or
                 (bait is not None and (lure['bait_slot'] != bait['slot'] or
                                        lure['bait_condition_raw'] <= 0))):
        changes.append('bait')
    return {'inventory_ok': not issues, 'resolved': resolved, 'changes': changes, 'issues': issues,
            'automatic_execution': False,
            'limitations': ['Stock/availability check only; rod-lure mechanics and current action safety are not guaranteed.',
                            'No equipment is changed; re-read before any later action.']}


def select_stowed_rod(nav, guide_number):
    """Disabled: inventory-only selection did not update the active fishing model."""
    if type(guide_number) is not int or guide_number not in (1, 2, 3, 4):
        raise ValueError('ordinary rod guide number must be 1..4')
    raise RuntimeError('unverified stowed rod selection disabled; a seated native changer is not implemented')


if __name__ == '__main__':
    from pp2.nav import Nav
    with Nav() as nav:
        print(json.dumps(equipment_state(nav), indent=2))
