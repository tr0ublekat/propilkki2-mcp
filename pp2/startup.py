"""Start a local single game in a running PP2 2.0.7 process without replacing a round."""
from contextlib import closing
import ctypes
import struct
import time

from pp2.fishing import catch_totals
from pp2.gear import _check_controller, _check_local
from pp2.lakes import current_lake
from pp2.match import match_state
from pp2.nav import Nav

_SEASONS = ('autumn', 'winter', 'spring')
_PERIODS = ('morning', 'day', 'evening')
_MINUTES = (10, 15, 30, 60, 90, 120)
_MENUS = {2: 0x741700, 3: 0x741768, 11: 0x7419A4, 12: 0x7419DC,
          13: 0x7419F4, 21: 0x741750}


def _wait(ready, label, timeout=25):
    end = time.monotonic() + timeout
    while not ready():
        if time.monotonic() >= end:
            raise TimeoutError(f'{label} not confirmed; inspect before retrying')
        time.sleep(0.05)


def _lake_name(nav, base, lake):
    root = nav.read_ptr(base + 0x7C26BC)
    count = nav.read_i32(root)
    if not 1 <= count <= 256:
        raise RuntimeError('invalid lake catalog')
    node = nav.read_ptr(root + 12)
    for _ in range(count):
        node = nav.read_ptr(node + 8)
        item = nav.read(nav.read_ptr(node + 4), 202)
        filename = item[:100].split(b'\0')[0]
        if filename.lower() == f'{lake}.ves'.encode() and item[201]:
            label = item[100:200].split(b'\0')[0]
            if 0 < len(label) < 100:
                return label
    raise ValueError(f'{lake} is not offered in the single-game menu')


def start_match(lake: str, season: str, period: str, minutes: int):
    """Use the existing player and first start area. The game must already be open."""
    if season not in _SEASONS or period not in _PERIODS:
        raise ValueError('expected autumn/winter/spring and morning/day/evening')
    if type(minutes) is not int or minutes not in _MINUTES:
        raise ValueError(f'expected minutes in {_MINUTES}')
    if not isinstance(lake, str) or not lake.isascii() or not lake.isalnum() or len(lake) > 89:
        raise ValueError('expected a lake ID without path or extension')
    lake = lake.lower()
    with closing(Nav()) as nav:
        nav.attach(require_player=False)
        if not (nav.lakes_dir / f'{lake}.ves').is_file():
            raise ValueError(f'lake not installed: {lake}')
        _select(nav, lake, season, period, minutes)
        return _confirm(nav, lake, season, period, minutes)


def _select(nav, lake, season, period, minutes):
    p, i, base = nav.read_ptr, nav.read_i32, nav.base - 0x400000

    def ready(mid, pending=-1):
        if any(nav.read(base + 0x7C84B8, 8)) or p(base + 0x7C848C) or p(base + 0x7C84AC):
            raise RuntimeError('local games only')
        if mid != 21 and (p(base + 0x7C849C) or p(base + 0x7C8488)):
            raise RuntimeError('match already active; refusing to replace it')
        mode = 20 if mid == 21 else 10
        if struct.unpack('<3i', nav.read(base + 0x7C6904, 12)) != (mode, mode, 1):
            return None
        manager = p(base + 0x7C3F38)
        if not manager or i(manager) != mid:
            return None
        q = p(manager + 4)
        if q and p(q) == base + _MENUS[mid] and i(q + 0x30) == 2 and i(q + 0x44) == pending:
            return q
        return None

    def guard(mid, pending=-1):
        q = ready(mid, pending)
        if (not q or i(base + 0x7BDD00) or any(nav.read(base + 0x7C6912, 5)) or
                i(base + 0x7A6B54) != 1 or (p(q + 0x50) and i(p(q + 0x50)))):
            raise RuntimeError('menu changed or input busy')
        _check_controller(nav)
        return q

    def go(mid, target, expected):
        # The game publishes the destination before requesting fade-out.
        q = guard(mid)
        nav._write(q + 0x44, target)
        if guard(mid, target) != q:
            raise RuntimeError('menu changed during transition')
        nav._write(q + 0x30, 3)
        _wait(lambda: ready(expected), f'menu {expected}')

    _wait(lambda: ready(2) or ready(3), 'main or play menu', timeout=60)
    if struct.unpack('<6i', nav.read(base + 0x7405B0, 24)) != tuple(m * 60 for m in _MINUTES):
        raise RuntimeError('unexpected game duration table')
    if ready(2):
        go(2, 3, 3)
    go(3, 4, 11)
    q = guard(11)
    if i(q + 8) != 1 or not nav.read(base + 0x7C42D8, 1)[0]:
        raise RuntimeError('no saved player; create one manually')
    nav._write(base + 0x7BCD60, 13)
    if guard(11) != q or i(base + 0x7BCD60) != 13:
        raise RuntimeError('key queue changed')
    nav._write(base + 0x7BDD00, 1)
    _wait(lambda: ready(12), 'lake selector')
    guard(12)
    fields = (0x7C25B0, 0x7C43AC, 0x7A614C, 0x7C43A8)
    if tuple(i(base + addr) for addr in fields) != (0, 0, 4, 1):
        raise RuntimeError('unexpected single-game settings')
    label = _lake_name(nav, base, lake)
    path = f'lakes/{lake}.ves'.encode()
    for addr, value in ((0x7C4148, label), (0x7C4210, path)):
        guard(12)
        data = ctypes.create_string_buffer(value)
        nav._write_buffer(base + addr, data, len(data))
        if nav.read(base + addr, len(data)) != data.raw:
            raise RuntimeError('menu lake selection changed')
    slot = _PERIODS.index(period) + 1
    if minutes == 120 and period == 'morning':
        slot = 0
    settings = ((0x7C43A4, 0), (0x7A6118, _SEASONS.index(season)), (0x7A6114, slot),
                (0x7C43A0, _MINUTES.index(minutes)), (0x7C43AC, 1), (0x7C25B0, 1))
    for addr, value in settings:
        guard(12)
        nav._write(base + addr, value)
    go(12, 13, 13)
    guard(13)
    if (i(base + 0x7A614C) != 4 or i(base + 0x7C43A8) != 1 or
            nav.read(base + 0x7C4210, 100).split(b'\0')[0] != path or
            any(i(base + addr) != value for addr, value in settings)):
        raise RuntimeError('unexpected lake or settings')
    nav._write(base + 0x7C25B0, 0)
    go(13, 4, 21)


def _confirm(nav, lake, season, period, minutes):
    if not nav.revalidate():
        raise RuntimeError('player not loaded')
    h = nav.human
    match = nav.read_ptr(h + 0x52C)
    identity = h, match, nav.read_ptr(h + 0x528)
    _check_local(nav, identity)
    seconds = minutes * 60
    if nav.read_i32(match + 0x54) != 1 or nav.read_i32(match + 0x58) != seconds:
        raise RuntimeError('unexpected match type or duration')
    _wait(lambda: match_state(nav)['remaining_s'] < seconds, 'running clock')
    clock = match_state(nav)
    conditions = nav.conditions()
    start = struct.unpack('<d', nav.read(match + 0x148, 8))[0]
    hours = {'morning': 7.3 if minutes == 120 else 9.2, 'day': 12.1, 'evening': 14.2}
    if (clock['remaining_s'] < seconds - 30 or start != hours[period] or
            conditions['season'] != season or current_lake(nav) != lake or
            tuple(clock['start_cm']) != nav.pos() or nav.read_i32(h + 0x4C0) != -1 or
            catch_totals(nav)['count']):
        raise RuntimeError('unexpected round; inspect before retrying')
    _check_local(nav, identity)
    return dict(session=f'{nav.pid}:{h}:{match}', lake_id=lake, conditions=conditions,
                minutes=minutes, remaining_s=clock['remaining_s'])
