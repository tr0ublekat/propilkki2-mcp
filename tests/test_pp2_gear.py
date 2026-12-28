import struct
import unittest
from unittest.mock import call, patch

from tests import test_pp2_equipment as fixtures
from pp2.equipment import equipment_state
from pp2.gear import _row, _target, change_drill, change_gear


class DrillChangeTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import Mock
        self.nav = n = Mock()
        n.human, n.base = 0x1000, 0
        n.anim_obj.return_value = 0x2000
        n.rod_active.return_value = False
        n.read_ptr.side_effect = {0x152C: 0x3000, 0x1528: 0x4000, 0x1434: 0x5000,
                                  0x15C0: 0x6000, 0x3BC7B8: 0x7000}.__getitem__
        self.mem = {0x7000: -1, 0x14C0: -1, 0x21AC: 5, 0x21B0: -1, 0x3C6904: 20,
                    0x3C6908: 20, 0x3C690C: 1, 0x3064: 9800, 0x5164: 0}
        n.read_i32.side_effect = self.mem.__getitem__
        n.read.side_effect = lambda addr, size: self.model if addr == 0x6609 else bytes(size)
        self.model = b'gfx\\obj/hum/newkair4_2.obj\0'
        self.clock = self.enterContext(patch('pp2.gear.match_state', return_value=dict(
            remaining_s=100, in_weigh_in_area=True)))
        self.enterContext(patch('pp2.gear.equipment_state', side_effect=lambda nav: dict(
            current=dict(drill=dict(slot=self.mem[0x5164])), rods=[], baits=[], lures=[],
            drills=[dict(slot=0, available=True), dict(slot=1, available=True)])))

    def test_only_requests_toggle_and_checks_model(self):
        def toggle(*args, **kwargs):
            self.mem[0x5164] = 1
            self.model = b'gfx\\obj/hum/newkair6_2.obj\0'
        self.nav._write.side_effect = toggle
        self.assertEqual(change_drill(self.nav, 1)['slot'], 1)
        change_drill(self.nav, 1)
        self.nav._write.assert_called_once_with(0x14E9, 1, size=1)

    def test_slot_without_model_is_not_success(self):
        self.nav._write.side_effect = lambda *a, **kw: self.mem.update({0x5164: 1})
        with patch('pp2.gear.time.monotonic', side_effect=[0, 1, 11]):
            with self.assertRaises(TimeoutError):
                change_drill(self.nav, 1)
        self.nav._write.assert_called_once()

    def test_outside_start_or_late_does_not_toggle(self):
        for area, seconds in ((False, 900), (True, 60)):
            self.clock.return_value.update(in_weigh_in_area=area, remaining_s=seconds)
            with self.assertRaises(RuntimeError):
                change_drill(self.nav, 1)
        self.nav._write.assert_not_called()


class GearTests(unittest.TestCase):
    def setUp(self):
        self.nav = n = fixtures.EquipmentTests().nav()
        self.snapshot = equipment_state(n)
        n.base = 0
        n.anim_obj.return_value = 0x4000
        self.values = {0x3C84A8: 0x3000, 0x31BC: 0x1000, 0x14C0: 7, 0x1434: 0x2000,
                       0x31C0: 0x5000, 0x5004: 0x2000, 0x3414: 0, 0x3BC7B8: 0x6000,
                       0x6000: -1, 0x33B8: 30, 0x33C0: 30, 0x3184: 0, 0x50F4: 0,
                       0x41AC: 40, 0x3194: 0x7000, 0x7000: 4, 0x3190: 0x8000,
                       0x50F0: 0, 0x50F8: 0, 0x5034: -1}
        n.read_ptr.side_effect = n.read_i32.side_effect = self.values.__getitem__
        n.memory.update({0x3C84B8: bytes(8), 0x6004: bytes(40), 0x3BCD54: bytes(2),
                         0x8008: b'gfx\\3ds/lures/pysty1.3ds\0'})

    def test_target_rejects_occupied_lure_incompatible_or_depleted_bait(self):
        self.snapshot['baits'][4]['stock_remaining'] = 0
        for kind, number in [('lure', 40), ('lure', 48), ('bait', 5), ('bait', 4), ('rod', 9)]:
            with self.assertRaises(ValueError):
                _target(self.snapshot, kind, number)
        self.assertIsNone(_target(self.snapshot, 'rod', 2))
        self.assertEqual(_target(self.snapshot, 'rod', 1)['lure_id'], 40)

    def test_lookup_is_by_payload_not_slot_number(self):
        self.values.update({104: 200, 208: 300, 300: 2, 312: 400, 408: 500, 504: 600,
                            608: 0, 508: 700, 704: 800, 808: 999})
        self.assertEqual(_row(self.nav, 100, 999), 1)
        with self.assertRaises(RuntimeError):
            _row(self.nav, 100, 998)

    def test_noop_wrong_hole_busy_and_lan_do_not_write(self):
        change_gear(self.nav, 7, 'lure', 0)
        with self.assertRaises(RuntimeError):
            change_gear(self.nav, 8, 'lure', 0)
        self.values[0x6000] = 1
        with self.assertRaisesRegex(RuntimeError, 'busy'):
            change_gear(self.nav, 7, 'lure', 0)
        self.nav.memory[0x3C84B8] = bytes([1]) + bytes(7)
        with self.assertRaisesRegex(RuntimeError, 'LAN'):
            change_gear(self.nav, 7, 'lure', 0)
        self.nav._write.assert_not_called()

    def test_lure_request_waits_for_native_work_and_confirms_model(self):
        n = self.nav
        target = dict(self.snapshot['current']['lure'], id=1, slot=1)
        self.snapshot['lures'].append(target)
        frames = iter([1, 10])
        read = n.read.side_effect
        def read_frame(addr, size):
            if addr == 0x3C8AE8:
                return struct.pack('<II', next(frames), 10)
            return read(addr, size)
        n.read.side_effect = read_frame
        def write(addr, value):
            if addr == 0x33C0:
                self.values.update({0x33B8: value, 0x33BC: value, 0x33C0: value})
            elif addr == 0x50F4:
                self.values.update({0x33B8: 21, 0x33C0: 21})
            else:
                self.values[addr] = value
        n._write.side_effect = write
        def finish(_):
            self.values.update({0x33B8: 30, 0x33C0: 30})
            n.memory[0x8008] = b'gfx\\3ds/lures/pysty2.3ds\0'
        current = dict(self.snapshot['current'], lure=target,
                       rod=dict(self.snapshot['current']['rod'], lure_id=1))
        after = dict(self.snapshot, current=current)
        with patch('pp2.gear.equipment_state', side_effect=[self.snapshot] * 3 + [after]), \
                patch('pp2.gear.time.sleep', side_effect=finish):
            self.assertEqual(change_gear(n, 7, 'lure', 1), current)
        self.assertEqual(n._write.call_args_list, [call(0x33C0, 20), call(0x50F8, 1), call(0x50F4, 1)])
