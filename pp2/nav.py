#!/usr/bin/env python3
"""PP2 v2.0.7 navigation through memory fields; coordinates are world meters."""
import ctypes
import ctypes.wintypes as wt
import math
from pathlib import Path
import struct
import sys
import time

k32 = ctypes.WinDLL('kernel32', use_last_error=True)
for name, result, args in (
    ('CreateToolhelp32Snapshot', wt.HANDLE, [wt.DWORD, wt.DWORD]),
    ('Process32First', wt.BOOL, [wt.HANDLE, ctypes.c_void_p]),
    ('Process32Next', wt.BOOL, [wt.HANDLE, ctypes.c_void_p]),
    ('Module32FirstW', wt.BOOL, [wt.HANDLE, ctypes.c_void_p]),
    ('Module32NextW', wt.BOOL, [wt.HANDLE, ctypes.c_void_p]),
    ('OpenProcess', wt.HANDLE, [wt.DWORD, wt.BOOL, wt.DWORD]),
    ('CloseHandle', wt.BOOL, [wt.HANDLE]),
    ('QueryFullProcessImageNameW', wt.BOOL, [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]),
    ('ReadProcessMemory', wt.BOOL, [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]),
    ('WriteProcessMemory', wt.BOOL, [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]),
):
    fn = getattr(k32, name)
    fn.restype, fn.argtypes = result, args

version = ctypes.WinDLL('version')
version.GetFileVersionInfoSizeW.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)]
version.GetFileVersionInfoSizeW.restype = wt.DWORD
version.GetFileVersionInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p]
version.GetFileVersionInfoW.restype = wt.BOOL
version.VerQueryValueW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                   ctypes.POINTER(wt.UINT)]
version.VerQueryValueW.restype = wt.BOOL

OFF_GLOBAL_HUMAN = 0x3C849C
OFF_VTABLE_HUMAN = 0x2D9758
OFF_POS = 0x4C8
OFF_TARGET = 0x4A0


def _file_version(path):
    size = version.GetFileVersionInfoSizeW(path, None)
    if not size:
        raise RuntimeError('cannot read game version; controls disabled')
    data = ctypes.create_string_buffer(size)
    info, length = ctypes.c_void_p(), wt.UINT()
    if (not version.GetFileVersionInfoW(path, 0, size, data) or
            not version.VerQueryValueW(data, '\\', ctypes.byref(info), ctypes.byref(length)) or
            not info.value or length.value < 52):
        raise RuntimeError('invalid game version resource; controls disabled')
    # VS_FIXEDFILEINFO stores the file version in two high/low word pairs.
    signature, _, ms, ls = struct.unpack('<4I', ctypes.string_at(info, 16))
    if signature != 0xFEEF04BD:
        raise RuntimeError('invalid game version signature; controls disabled')
    return ms >> 16, ms & 0xffff, ls >> 16, ls & 0xffff


class Nav:
    def __init__(self):
        self.pid = self.h = self.base = self.human = self._wh = self.lakes_dir = None

    def close(self):
        for attr in ('_wh', 'h'):
            handle = getattr(self, attr)
            if handle:
                k32.CloseHandle(handle)
                setattr(self, attr, None)
        self.pid = self.base = self.human = self.lakes_dir = None

    def __enter__(self):
        self.attach()
        return self

    def __exit__(self, *exc):
        self.close()

    @staticmethod
    def game_pid(*, include_dx7=False):
        class PE(ctypes.Structure):
            _fields_ = [('dwSize', wt.DWORD), ('cntUsage', wt.DWORD), ('pid', wt.DWORD),
                        ('heap', ctypes.c_size_t), ('module', wt.DWORD), ('threads', wt.DWORD),
                        ('parent', wt.DWORD), ('priority', wt.LONG), ('flags', wt.DWORD),
                        ('name', ctypes.c_char * 260)]
        snap = k32.CreateToolhelp32Snapshot(2, 0)
        if snap in (None, ctypes.c_void_p(-1).value):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            e = PE(); e.dwSize = ctypes.sizeof(e)
            found = k32.Process32First(snap, ctypes.byref(e))
            while found:
                name = e.name.lower()
                if name == b'propilkki2.exe' or (include_dx7 and name == b'propilkki2_dx7.exe'):
                    return e.pid
                found = k32.Process32Next(snap, ctypes.byref(e))
            error = ctypes.get_last_error()
            if error != 18:  # ERROR_NO_MORE_FILES
                raise ctypes.WinError(error)
            return None
        finally:
            k32.CloseHandle(snap)

    def attach(self, *, require_player=True):
        self.close()
        class MI(ctypes.Structure):
            _fields_ = [('dwSize', wt.DWORD), ('module', wt.DWORD), ('pid', wt.DWORD),
                        ('global_usage', wt.DWORD), ('process_usage', wt.DWORD),
                        ('base', ctypes.c_void_p), ('size', wt.DWORD), ('handle', wt.HMODULE),
                        ('name', ctypes.c_wchar * 256), ('path', ctypes.c_wchar * 260)]
        self.pid = self.game_pid()
        if self.pid is None:
            raise RuntimeError('ProPilkki2.exe not running')
        snap = k32.CreateToolhelp32Snapshot(8 | 16, self.pid)
        if snap in (None, ctypes.c_void_p(-1).value):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            mi = MI(); mi.dwSize = ctypes.sizeof(mi)
            found = k32.Module32FirstW(snap, ctypes.byref(mi))
            while found:
                if mi.name.lower() == 'propilkki2.exe':
                    self.lakes_dir = Path(mi.path).parent / 'lakes'
                    self.base = mi.base
                    break
                found = k32.Module32NextW(snap, ctypes.byref(mi))
        finally:
            k32.CloseHandle(snap)
        if self.base is None:
            raise RuntimeError('module base not found')
        self.h = k32.OpenProcess(0x410, False, self.pid)  # QUERY | VM_READ
        if not self.h:
            raise ctypes.WinError(ctypes.get_last_error())
        if not require_player:
            return
        try:
            self._resolve_human()
        except BaseException:
            self.close()
            raise

    def read(self, addr, size):
        buf = ctypes.create_string_buffer(size); got = ctypes.c_size_t()
        if not k32.ReadProcessMemory(self.h, addr, buf, size, ctypes.byref(got)) or got.value != size:
            raise RuntimeError('read fail @0x%X' % addr)
        return buf.raw

    def read_i32(self, addr):
        return ctypes.c_int32.from_buffer_copy(self.read(addr, 4)).value

    def read_ptr(self, addr):
        return ctypes.c_uint32.from_buffer_copy(self.read(addr, 4)).value

    def _resolve_human(self):
        human = self.read_ptr(self.base + OFF_GLOBAL_HUMAN)
        if not human or self.read_ptr(human) != self.base + OFF_VTABLE_HUMAN:
            raise RuntimeError('human vtable mismatch (map restarted?)')
        self.human = human

    def revalidate(self):
        try:
            self._resolve_human()
            return True
        except RuntimeError:
            return False

    def pos(self):
        return self.read_i32(self.human + OFF_POS), self.read_i32(self.human + OFF_POS + 4)

    def target(self):
        return self.read_i32(self.human + OFF_TARGET), self.read_i32(self.human + OFF_TARGET + 4)

    def conditions(self):
        """Read the current game date/clock, not menu defaults or the start time."""
        if not self.revalidate(): raise RuntimeError('player unavailable')
        human = self.human
        match = self.read_ptr(human + 0x52C)
        holder = self.read_ptr(human + 0x528)
        if (not match or not holder or
                self.read_ptr(self.base + 0x3C8488) != match or
                self.read_ptr(match + 0x9C4) != holder):
            raise RuntimeError('current match unavailable')
        hours, month_index, day = struct.unpack('<dii', self.read(match + 0x150, 16))
        # Current weather (00438b50), not the queue of forecast changes.
        temp, wind, direction, sky, precip, flag = struct.unpack(
            '<ii4xiii4xi', self.read(match + 0x20, 32))
        if (not self.revalidate() or self.human != human or
                self.read_ptr(human + 0x52C) != match or
                self.read_ptr(human + 0x528) != holder or
                self.read_ptr(self.base + 0x3C8488) != match or
                self.read_ptr(match + 0x9C4) != holder):
            raise RuntimeError('map restarted while reading conditions')
        if (not math.isfinite(hours) or not 0 <= hours <= 24 or
                not 0 <= month_index < 8 or not 1 <= day <= 30):
            raise RuntimeError('invalid game date/clock')
        # shortcut: only the three standard season months; resolve campaign seasons before using them.
        season = {1: 'autumn', 3: 'winter', 5: 'spring'}.get(month_index)
        minutes = int(hours * 60 + 1e-6) % 1440
        return {'season': season, 'month': (month_index + 9) % 12 + 1, 'day': day,
                'time_hours': hours % 24, 'time_hhmm': '%02d:%02d' % divmod(minutes, 60),
                'weather': dict(temperature_c=temp, wind_speed=wind, wind_direction_code=direction,
                                sky_code=sky, precipitation_code=precip, long_wait=flag == 1)}

    def rod_active(self):
        return (self.read_i32(self.human + 0x4BC) == 1 or
                self.read_i32(self.human + 0x4D4) != 0 or
                self.read_i32(self.anim_obj() + 0x1AC) not in (0, 1, 2, 3, 4, 5, 30, 31))

    def anim_obj(self):
        return self.read_ptr(self.human + 0x5D4)

    def _check_control_build(self):
        if not self.h:
            raise RuntimeError('game not attached')
        path = ctypes.create_unicode_buffer(32768)
        length = wt.DWORD(len(path))
        if not k32.QueryFullProcessImageNameW(self.h, 0, path, ctypes.byref(length)):
            raise RuntimeError('cannot identify game executable; controls disabled')
        actual = _file_version(path.value)
        if actual != (2, 0, 7, 0):
            found = '.'.join(map(str, actual))
            raise RuntimeError(f'unsupported game version {found}; controls require ProPilkki2.exe v2.0.7')
        # The same start-time table is present in both menus and live matches.
        if struct.unpack('<5d', self.read(self.base + 0x3405C8, 40)) != (7.3, 9.2, 12.1, 14.2, 18.3):
            raise RuntimeError('unexpected game memory layout; controls disabled')

    def _write(self, addr, value, *, size=4):
        if size not in (1, 4) or (size == 1 and not 0 <= value <= 255):
            raise ValueError('write requires an int32 or a single unsigned byte')
        self._write_buffer(addr, ctypes.c_int32(value), size)

    def _write_buffer(self, addr, data, size):
        if not 0 < size <= ctypes.sizeof(data):
            raise ValueError('invalid buffer length')
        if self._wh is None:
            self._check_control_build()
            self._wh = k32.OpenProcess(0x28, False, self.pid)  # VM_WRITE | VM_OPERATION
            if not self._wh:
                self._wh = None
                raise ctypes.WinError(ctypes.get_last_error())
        got = ctypes.c_size_t()
        if not k32.WriteProcessMemory(self._wh, addr, ctypes.byref(data), size, ctypes.byref(got)) or got.value != size:
            raise RuntimeError('write fail @0x%X' % addr)

    def walk_start_mem(self):
        """Request a start-walk clip without calling game code on a remote thread."""
        animator = self.anim_obj()
        self._write(animator + 0x1B0, 2)
        self._write(animator + 0x1AC, -1)

    def stop_walk(self):
        """Queue the game's phase-matched stop and wait for idle (FUN_00479c60)."""
        if not self.revalidate(): raise RuntimeError('human ptr invalid')
        H = self.human; ST = self.anim_obj()
        clip = self.read_i32(ST + 0x1AC)
        if clip not in (0, 1, 2, 3, 4, 5, 30, 31):
            raise RuntimeError('cannot stop non-walking clip %d' % clip)
        self._write(H + 0x5E4, 0)
        if clip in (0, 1, 2, 30, 31):
            # Clip 1 is a step; queue 3/4 without restarting the current step.
            self._write(ST + 0x1B0, 4 if clip in (0, 30) else 3)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not self.revalidate() or self.human != H:
                raise RuntimeError('map restarted while stopping')
            if self.read_i32(ST + 0x1AC) == 5:
                return
            time.sleep(0.05)
        raise RuntimeError('walk stop timed out: idle clip not reached')

    def walk_to_mem(self, wx, wy, tol_m=2.5, timeout_s=300, verbose=True):
        """Walk to world meters, stop on arrival, timeout or interruption; return arrival status."""
        if not all(math.isfinite(v) for v in (wx, wy, tol_m, timeout_s)) or tol_m <= 0 or timeout_s < 0:
            raise ValueError('coordinates must be finite; tolerance > 0; timeout >= 0')
        if not self.revalidate(): raise RuntimeError('human ptr invalid')
        H = self.human
        if self.rod_active(): raise RuntimeError('put away the rod/drill before walking')
        terrain = self.read_ptr(self.read_ptr(H + 0x528) + 0x15168)
        xmax, ymax = self.read_i32(terrain + 8), self.read_i32(terrain + 12)
        if not (0 <= wx * 100 <= xmax and 0 <= wy * 100 <= ymax):
            raise ValueError('target outside the current map')
        goal = int(wx * 100), int(wy * 100)
        started = time.monotonic(); moved = started
        last = None; reqs = 0; arrived = False
        try:
            while True:
                if not self.revalidate() or self.human != H:
                    raise RuntimeError('map restarted while walking')
                p = self.pos(); now = time.monotonic()
                if math.hypot(goal[0] - p[0], goal[1] - p[1]) <= tol_m * 100:
                    arrived = True
                    break
                if now - started >= timeout_s:
                    break
                if p != last:
                    last = p; moved = now
                if reqs == 0 or now - moved >= 2.5:
                    # shortcut: direct targets, not pathfinding; add routes if obstacles prevent arrival.
                    for off, value in ((OFF_TARGET, goal[0]), (OFF_TARGET + 4, goal[1]),
                                       (0x4AC, goal[0]), (0x4B0, goal[1])):
                        self._write(H + off, value)
                    self.walk_start_mem()
                    reqs += 1; moved = now
                    if verbose: print('goal=(%.1f,%.1f)m request=%d' % (wx, wy, reqs))
                time.sleep(0.05)
        finally:
            if self.revalidate() and self.human == H:
                self.stop_walk()
        if verbose:
            p = self.pos()
            print('%s: (%.2f,%.2f)m, %.1fs, %d requests' %
                  ('ARRIVED' if arrived else 'TIMEOUT', p[0] / 100, p[1] / 100,
                   time.monotonic() - started, reqs))
        return arrived


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit('Usage: python -m pp2.nav X_METERS Y_METERS')
    with Nav() as nav:
        ok = nav.walk_to_mem(float(sys.argv[1]), float(sys.argv[2]))
    sys.exit(0 if ok else 1)
