"""Read the competition countdown and the selected weigh-in zone in PP2 2.0.7."""
import math
import struct


# Mäntylahti: ~34.9 m in 6.5 s each way, including acceleration and stopping.
WALK_MPS = 5.3
RETURN_MARGIN_S = 25


def walk_seconds(distance_m):
    return math.ceil(distance_m / WALK_MPS)


def _zone(nav, holder, index):
    # FUN_004adb90 skips type 2 entries even when their index matches.
    p = nav.read_ptr
    items = p(holder + 0x28A68)
    count = nav.read_i32(items)
    if not 0 <= count <= 256:
        raise RuntimeError('invalid start zone list')
    node = p(items + 12)
    for _ in range(count):
        node = p(node + 8)
        left, top, right, bottom, shape, water_ok, key = struct.unpack('<4i3B', nav.read(p(node + 4), 19))
        if key == index and shape != 2:
            if left < right and top < bottom:
                return left, top, right, bottom, shape, water_ok
            break
    return None


def _inside(nav, holder, zone, pos):
    if zone is None:
        return None
    left, top, right, bottom, shape, water_ok = zone
    x, y = pos
    if shape:
        cx, cy = (left + right) // 2, (top + bottom) // 2
        inside = ((x - cx) / (right - cx))**2 + ((y - cy) / (bottom - cy))**2 <= 1
    else:
        inside = left < x < right and top < y < bottom
    if not inside or water_ok:
        return inside
    # FUN_004b08c0 also rejects water. Do not guess at mixed shoreline triangles.
    grid = nav.read_ptr(nav.read_ptr(holder + 0x15168))
    pixels, width, height = struct.unpack('<Iii', nav.read(grid + 0x500, 12))
    col, row = x // 600, y // 600
    if not (0 <= col < width - 1 and 0 <= row < height - 1):
        return None
    cell = pixels + row * width + col
    land = [bool(v & 16) for v in nav.read(cell, 2) + nav.read(cell + width, 2)]
    return land[0] if all(v == land[0] for v in land) else None


def match_state(nav):
    if not nav.revalidate():
        raise RuntimeError('player unavailable')
    h, p, i = nav.human, nav.read_ptr, nav.read_i32
    match, holder = p(h + 0x52C), p(h + 0x528)
    if not match or not holder or p(nav.base + 0x3C8488) != match or p(match + 0x9C4) != holder:
        raise RuntimeError('current match unavailable')
    index = i(match + 0x144)
    zone = _zone(nav, holder, index)
    start = struct.unpack('<ii', nav.read(h + 0x318, 8))
    pos = nav.pos()
    valid = _inside(nav, holder, zone, start)
    inside = _inside(nav, holder, zone, pos)
    marked = bool(nav.read(h + 0xA4, 1)[0])
    # FUN_004383c0 checks the area once per second in the final 6000 centiseconds.
    remaining = i(match + 0x64) / 100
    if (not nav.revalidate() or nav.human != h or p(h + 0x52C) != match or p(h + 0x528) != holder
            or p(nav.base + 0x3C8488) != match or i(match + 0x144) != index):
        raise RuntimeError('match changed while reading countdown')
    distance = math.dist(pos, start) / 100
    # Conservative direct travel estimate, not a guarantee against obstacles or a long fight.
    travel = walk_seconds(distance)
    reserve = travel + RETURN_MARGIN_S
    return dict(remaining_s=max(0, remaining), start_cm=list(start), start_verified=valid is True,
                in_weigh_in_area=inside, return_marked=marked, distance_m=round(distance, 2),
                return_walk_s=travel, return_reserve_s=reserve, return_due=remaining <= reserve)
