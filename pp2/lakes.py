#!/usr/bin/env python3
"""Pro Pilkki 2 lake data extractor (.ves).

.ves format: 53-byte header, then sections: <NAME> + u32 length + body + u32 checksum.
<DEPTHMAP>/<TYPEMAP> are 8-bit PCX images; pixel value = data index:
  DEPTHMAP: bit 0x10 set = land elevation; clear = water depth index (low nibble).
  Water depth in cm comes from DEPTH_TABLE, not the land height function.
  TYPEMAP:  separate ground types
Cell size 6x6 m (set in game code FUN_004b6990: w*600-600).
Usage: python -m pp2.lakes [lakes_dir] > report.txt
"""
import struct, sys, os, collections
from pathlib import Path

LAKES_DIR = Path(r'C:\Program Files (x86)\ProPilkki2\lakes')

HDR = b'Pro Pilkki datafile v002\nCopyright Procyon Products\n'
CELL = 6.0  # meters

def sections(path):
    with open(path, 'rb') as f:
        d = f.read()
    if not d.startswith(HDR): raise ValueError('invalid .ves header')
    p = len(HDR); s = {}
    # The final four bytes and each section trailer are checksums, not decoded here.
    while p < len(d) - 4:
        q = d.find(b'>', p)
        if d[p:p+1] != b'<' or q < 0 or q + 5 > len(d):
            raise ValueError('invalid .ves section header')
        name = d[p:q+1].decode('latin1')
        ln = struct.unpack_from('<I', d, q + 1)[0]; p = q + 5
        if p + ln + 4 > len(d): raise ValueError('truncated .ves section')
        s[name] = d[p:p+ln]; p += ln + 4
    if len(d) - p not in (0, 4): raise ValueError('truncated .ves trailer')
    return s

def pcx_pixels(dm):
    if len(dm) < 897 or dm[:4] != b'\x0a\x05\x01\x08' or dm[65] != 1 or dm[-769] != 12:
        raise ValueError('expected an 8-bit single-plane PCX with palette')
    xmin, ymin, xmax, ymax = struct.unpack_from('<4H', dm, 4)
    w, h = xmax - xmin + 1, ymax - ymin + 1
    stride = struct.unpack_from('<H', dm, 66)[0]
    if w <= 0 or h <= 0 or stride < w: raise ValueError('invalid PCX dimensions')
    data = dm[128:-769]
    out = bytearray(); i = 0; expected = stride * h
    while len(out) < expected:
        if i >= len(data): raise ValueError('truncated PCX pixels')
        b = data[i]; i += 1
        count = 1
        if b >= 0xc0:
            count = b & 0x3f
            if not count or i >= len(data): raise ValueError('invalid PCX run')
            b = data[i]; i += 1
        if len(out) + count > expected: raise ValueError('PCX run exceeds image')
        out.extend(bytes([b]) * count)
    rows = [out[r*stride:r*stride+w] for r in range(h)]
    return w, h, rows

def current_lake(nav, lakes_dir=None) -> str:
    """Identify a unique installed lake by the full live depth grid and depth table."""
    def source():
        if not nav.revalidate():
            raise RuntimeError('player unavailable')
        holder = nav.read_ptr(nav.human + 0x528)
        grid = nav.read_ptr(nav.read_ptr(holder + 0x15168))
        return nav.human, holder, grid, nav.read(grid + 0x500, 12)

    snapshot = source()
    _, holder, _, header = snapshot
    ptr, width, height = struct.unpack('<Iii', header)
    if not ptr or min(width, height) < 2 or width * height > 4096 ** 2:
        raise RuntimeError('invalid live depth grid')
    pixels = nav.read(ptr, width * height)
    table = nav.read(holder + 0x1EFD8, 68)
    matches = []
    if lakes_dir is None:
        lakes_dir = nav.lakes_dir
    for path in Path(lakes_dir).glob('*.ves'):
        data = sections(path)
        if data.get('<DEPTH_TABLE>') != table or '<DEPTHMAP>' not in data:
            continue
        w, h, rows = pcx_pixels(data['<DEPTHMAP>'])
        if (w, h) == (width, height) and b''.join(rows) == pixels:
            matches.append(path.stem.lower())
    if source() != snapshot:
        raise RuntimeError('map restarted during lake detection')
    if len(matches) != 1:
        raise RuntimeError(f'expected one matching lake, found {len(matches)}')
    return matches[0]


def nearby_holes(nav, holder, x_cm, y_cm, radius_cm=300):
    """Read local hole reservations without touching the game's list iterators."""
    p, i = nav.read_ptr, nav.read_i32
    count = i(holder + 0x15178)
    lists, boxes = p(holder + 0x240C0), p(holder + 0x240C8)
    if not lists or not boxes or not 1 <= count <= 32768:
        raise RuntimeError('invalid hole sectors')
    regions = nav.read(boxes, count * 28)
    result = {}
    for sector, (left, right, top, bottom) in enumerate(struct.iter_unpack('<4i12x', regions)):
        if (left > x_cm + radius_cm or right < x_cm - radius_cm or
                top > y_cm + radius_cm or bottom < y_cm - radius_cm):
            continue
        address = lists + sector * 4
        items = p(address)
        size = i(items)
        if not 0 <= size <= 65536:
            raise RuntimeError('invalid hole count')
        node = p(items + 12)
        for index in range(size):
            node = p(node + 8)
            x, y, _, status, reserved = struct.unpack('<5i', nav.read(p(node + 4), 20))
            if status == 0 and (x - x_cm)**2 + (y - y_cm)**2 <= radius_cm**2:
                result[(sector << 16) | index] = bool(reserved)
        if p(address) != items or i(items) != size:
            raise RuntimeError('hole list changed during read')
    return result


def depth_of(v):
    # FUN_004a56a0: bit 0x10 is land, not water; bit 0x20 controls triangulation.
    return None if v & 0x10 else v & 0x0f

def deep_spots(rows, w, h, depth_table, top=10, min_cells=4):
    """Deep zones, each represented by a real deepest node near its center."""
    d = {(x, y): depth_of(rows[y][x]) for y in range(h) for x in range(w)}
    d = {k: v for k, v in d.items() if v is not None}
    if not d: return []
    mx = max(d.values())
    seen = set(); zones = []
    for (x, y), v in d.items():
        if v < mx - 1 or (x, y) in seen: continue
        stack = [(x, y)]; cells = []; seen.add((x, y))
        while stack:
            cx, cy = stack.pop(); cells.append((cx, cy))
            for nx, ny in ((cx+1,cy),(cx-1,cy),(cx,cy+1),(cx,cy-1)):
                if (nx, ny) in d and d[(nx, ny)] >= mx-1 and (nx, ny) not in seen:
                    seen.add((nx, ny)); stack.append((nx, ny))
        if len(cells) >= min_cells:
            zones.append(cells)
    zones.sort(key=lambda c: -max(d[p] for p in c))
    out = []
    for cells in zones[:top]:
        dv = max(d[p] for p in cells)
        ax = sum(p[0] for p in cells)/len(cells); ay = sum(p[1] for p in cells)/len(cells)
        cx, cy = min((p for p in cells if d[p] == dv),
                     key=lambda p: ((p[0]-ax)**2 + (p[1]-ay)**2, p[1], p[0]))
        out.append((depth_table[dv]/100.0, cx*CELL, cy*CELL, len(cells)))
    return out

def dropoffs(rows, w, h, top=5):
    """Cells where neighbor depth differs by >= 3 levels (steep edges)."""
    d = {(x, y): depth_of(rows[y][x]) for y in range(h) for x in range(w)}
    cnt = collections.Counter()
    for (x, y), v in d.items():
        if v is None: continue
        for nx, ny in ((x+1,y),(x,y+1)):
            nv = d.get((nx, ny))
            if nv is not None and abs(nv - v) >= 3:
                cnt[(x, y)] += 1; cnt[(nx, ny)] += 1
    # cluster hot cells roughly by 5x5 grid
    grid = collections.Counter()
    for (x, y), c in cnt.items():
        grid[(x//5, y//5)] += c
    return sorted(grid.items(), key=lambda kv: -kv[1])[:top]

def main():
    lakes_dir = sys.argv[1] if len(sys.argv) > 1 else LAKES_DIR
    failed = False
    for fn in sorted(os.listdir(lakes_dir)):
        if not fn.endswith('.ves'): continue
        try:
            s = sections(os.path.join(lakes_dir, fn))
            dm = s['<DEPTHMAP>']
            dt = struct.unpack('<17I', s['<DEPTH_TABLE>'])
            w, h, rows = pcx_pixels(dm)
            name = fn[:-4]
            depths = [depth_of(v) for r in rows for v in r]
            depths = [v for v in depths if v is not None]
            mx = max(depths) if depths else 0
            mxm = dt[mx]/100.0 if mx < len(dt) else 0
            print(f'== {name}: grid {w}x{h}, max depth idx {mx} ({mxm:.1f} m)')
            for dep, cx, cy, n in deep_spots(rows, w, h, dt):
                print(f'   deep zone: ~{dep:.1f} m at ({cx:.0f},{cy:.0f}) m, {n} cells')
            for (gx, gy), c in dropoffs(rows, w, h):
                print(f'   dropoff hot: grid ({gx*5*CELL:.0f},{gy*5*CELL:.0f}) m, score {c}')
        except Exception as e:
            failed = True
            print(f'== {fn}: ERROR {e}')
    return 1 if failed else 0

if __name__ == '__main__':
    sys.exit(main())
