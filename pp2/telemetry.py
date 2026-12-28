"""Optional in-memory observations. Deliver attempts only after the bite window."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import logging
from time import perf_counter_ns
from uuid import uuid4

from pp2.lakes import current_lake


_active = ContextVar('fishing_trace', default=None)
_sink = ContextVar('observation_sink', default=None)


@contextmanager
def recording(sink):
    """Send completed observations to sink only in this context."""
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)


def _identity(nav, hole):
    return dict(schema=1, utc=datetime.now(timezone.utc).isoformat(), hole_id=hole,
                session=f'{nav.pid}:{nav.human}:{nav.read_ptr(nav.human + 0x52C)}')


def record_drill(nav, hole, inches, calibration, elapsed_ms):
    sink = _sink.get()
    if sink is None:
        return
    try:
        row = _identity(nav, hole)
        row.update(lake_id=current_lake(nav), conditions=nav.conditions())
    except (RuntimeError, OSError, ValueError) as exc:
        logging.warning('PP2 drill not recorded: %s', exc)
        return
    sink(dict(row, kind='drill', drill_inches=inches,
              calibration_seconds=calibration, elapsed_ms=elapsed_ms))


def record_landing(nav, hole, kind, result, attempt_id=None):
    sink = _sink.get()
    if sink is None:
        return
    try:
        identity = _identity(nav, hole)
    except RuntimeError as exc:
        logging.warning('PP2 landing not recorded: %s', exc)
        return
    sink(dict(identity, kind=kind, attempt_id=attempt_id, result=result))


@contextmanager
def attempt(nav, fishing, hole, rig, event, **settings):
    sink = _sink.get()
    if sink is None:
        yield None
        return
    try:
        identity = _identity(nav, hole)
        lake = current_lake(nav)
        conditions = nav.conditions()
        position = nav.pos()
        water = nav.read_i32(fishing + 0x420)
    except (RuntimeError, OSError, ValueError) as exc:
        logging.warning('PP2 attempt not recorded: %s', exc)
        yield
        return
    row = dict(identity, kind='attempt', attempt_id=uuid4().hex,
               lake_id=lake, conditions=conditions, position_cm=position,
               water_cm=water, rod=rig['rod']['guide_number'],
               lure_id=rig['lure']['id'], bait=rig['bait']['key'] if rig['bait'] else None,
               drill_inches=rig['drill']['diameter_inches'], settings=settings,
               bites=[], motions=[], result=event)
    event['attempt_id'] = row['attempt_id']
    start = perf_counter_ns()
    token = _active.set((row, start))
    try:
        yield row
    except BaseException as exc:
        row['interrupted'] = type(exc).__name__
        if isinstance(exc, TimeoutError):
            row['timeout_reason'] = str(exc)
        raise
    finally:
        _active.reset(token)
        row['elapsed_ms'] = (perf_counter_ns() - start) // 1_000_000
        sink(row)


def observe(handle, score, state, depth, nod=None):
    trace = _active.get()
    if trace is None:
        return
    row, start = trace
    ms = (perf_counter_ns() - start) // 1_000_000
    row.setdefault('first_poll_ms', ms)
    row['last_poll_ms'] = ms
    row['polls'] = row.get('polls', 0) + 1
    bites = row['bites']
    last = bites[-1] if bites else None
    if last and last['end_ms'] is None and handle != last['timer']:
        last['end_ms'] = ms
    if handle is None:
        return
    if not last or last['end_ms'] is not None:
        last = dict(timer=handle, samples=[], nod_signal=[], end_ms=None, peak_seen=score)
        bites.append(last)
    last['peak_seen'] = max(last['peak_seen'], score)
    last['samples'].append((ms, score, state, depth))
    last['nod_signal'].append(nod)


def mark(action, value):
    trace = _active.get()
    if trace is not None:
        row, start = trace
        ms = (perf_counter_ns() - start) // 1_000_000
        row['motions'].append((ms, action, value))
