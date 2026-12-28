import struct
import unittest
from unittest.mock import Mock, call, patch

from pp2.fishing import (drill, lower_lure, _bite_sample, bite_state, wait_bite,
                         strike, catch_totals, wait_catch, follow_fight, fish_hole, FishLost, _refresh_bait,
                         lift_lure, present_lure, _fish_window, catch_positions)
from pp2.nav import Nav


class DrillTests(unittest.TestCase):
    def setUp(self):
        self.nearby = self.enterContext(patch('pp2.fishing.nearby_holes', return_value={}))

    def test_old_and_occupied_holes_block_drilling(self):
        for reserved in (False, True):
            n = self.nav()
            self.nearby.return_value = {123: reserved}
            with self.assertRaisesRegex(RuntimeError, 'existing or occupied'):
                drill(n)
            n._write.assert_not_called()

    def nav(self, seconds=0):
        self.record_drill = self.enterContext(patch('pp2.telemetry.record_drill'))
        n = Mock(spec=Nav)
        n.human = 0x1000; n.base = 0x840000
        n.revalidate.return_value = True
        n.anim_obj.return_value = 0x2000
        n.rod_active.return_value = False
        n.pos.return_value = (600, 600)
        n.started = False; n.ready = True; n.water = 0x29
        n.values = {0x21ac: 5, 0x21b0: -1, 0x14c0: -1, 0x14d0: 0,
                    0x5504: 10, 0x5508: 10, 0x7164: 0, 0x8008: seconds,
                    0xc0695c: 12345}
        pointers = {0x1528: 0x3000, 0x18168: 0x4000, 0x4000: 0x5000,
                    0x5500: 0x6000, 0x1434: 0x7000, 0x715c: 0x8000}
        n.read_ptr.side_effect = pointers.__getitem__
        def read_i32(addr):
            if n.started:
                if addr == 0x14c0: return 851971 if n.ready else -1
                if addr == 0x21ac: return 24 if n.ready else 9
            return n.values[addr]
        n.read_i32.side_effect = read_i32
        def read(addr, size):
            if (addr, size) == (0x1508, 16): return struct.pack('<2d', 1, 0)
            if (addr, size) == (0x21fd8, 68): return struct.pack('<17I', *([400]*17))
            if 0x6000 <= addr < 0x6064 and size == 1: return bytes([n.water])
            raise AssertionError((addr, size))
        n.read.side_effect = read
        def write(addr, value, **kwargs):
            if addr == 0x21b0 and value == 6: n.started = True
        n._write.side_effect = write
        return n

    def test_standard_drilling_queues_only_after_preparation(self):
        n = self.nav()
        self.assertEqual(drill(n), 851971)
        self.assertEqual(self.record_drill.call_args.args[:4], (n, 851971, 4, 0))
        self.assertEqual(n._write.call_count, 11)
        self.assertEqual(n._write.call_args_list[-3:],
                         [call(0x14e8, 0, size=1), call(0x16c0, 0, size=1), call(0x21b0, 6)])
        self.assertNotIn(0x14c0, [args.args[0] for args in n._write.call_args_list])

    def test_equipment_timing_is_not_shortened(self):
        for seconds, expected in ((-1, 0), (0, 0), (2, 2200), (101, 100200)):
            n = self.nav(seconds)
            drill(n)
            self.assertIn(call(0x146c, expected), n._write.call_args_list)

    def test_busy_or_existing_active_hole_is_rejected(self):
        n = self.nav(); n.rod_active.return_value = True
        with self.assertRaisesRegex(RuntimeError, 'idle player'): drill(n)
        n._write.assert_not_called()
        n = self.nav(); n.values[0x14c0] = 123
        with self.assertRaisesRegex(RuntimeError, 'idle player'): drill(n)
        n._write.assert_not_called()

    def test_land_is_rejected_without_writes(self):
        n = self.nav(); n.water = 0x39
        with self.assertRaisesRegex(RuntimeError, 'deep ice'): drill(n)
        n._write.assert_not_called()

    def test_restart_before_request_prevents_writes(self):
        n = self.nav(); n.revalidate.side_effect = [True, False]
        with self.assertRaisesRegex(RuntimeError, 'map restarted'): drill(n)
        n._write.assert_not_called()

    def test_restart_during_drilling_aborts_wait(self):
        n = self.nav(); n.revalidate.side_effect = [True, True, False]
        with self.assertRaisesRegex(RuntimeError, 'map restarted'): drill(n)
        self.assertEqual(n._write.call_count, 11)

    def test_timeout_does_not_resubmit_request(self):
        n = self.nav(); n.ready = False
        with patch('pp2.fishing.time.monotonic', side_effect=[0, 1]):
            with self.assertRaises(TimeoutError): drill(n, timeout_s=1)
        self.assertEqual(n._write.call_count, 11)

    def test_invalid_timeout_never_writes(self):
        for timeout in (0, -1, float('nan'), float('inf')):
            n = self.nav()
            with self.assertRaises(ValueError): drill(n, timeout)
            n._write.assert_not_called()


class LowerLureTests(unittest.TestCase):
    def setUp(self):
        rig = dict(lure=dict(available=True, group=1, bait_slot=None, compatible_bait_groups=[]), bait=None)
        self.equipment = self.enterContext(patch('pp2.fishing.equipment_state', return_value=dict(current=rig)))

    def test_direct_lower_checks_hook_before_press(self):
        n = self.nav()
        self.equipment.return_value['current']['lure'] = None
        with self.assertRaisesRegex(RuntimeError, 'missing lure'):
            lower_lure(n)
        n._write.assert_not_called()

    def nav(self, state=30):
        n = Mock(spec=Nav)
        n.human = 0x1000; n.base = 0x840000
        n.revalidate.return_value = True
        n.anim_obj.return_value = 0x2000
        n.state = state; n.depth = 0; n.ack = n.ready = n.release_ack = True
        n.latch = 0; n.flags = {4: 0, 0x24: 0}
        n.press_state = 7; n.release_state = 2
        n.values = {0x14c0: 123, 0x21ac: 24, 0x3418: 380, 0x3420: 400, 0x4000: -1}
        pointers = {0xc084a8: 0x3000, 0xbfc7b8: 0x4000, 0x31bc: 0x1000, 0x3184: 0, 0x3398: 0x5000}
        n.read_ptr.side_effect = pointers.__getitem__
        def read_i32(addr):
            if addr in (0x33b8, 0x33c0): return n.state
            if addr == 0x3414: return n.depth
            return n.values[addr]
        n.read_i32.side_effect = read_i32
        def read(addr, size):
            if (addr, size) == (0x4004, 1): return bytes([n.flags[4]])
            if (addr, size) == (0x4024, 3): return bytes([n.flags[0x24], 0, 0])
            if addr == 0xbfcd54: return bytes([n.latch]) * size
            if (addr, size) == (0xbfcc7c, 1): return bytes(1)
            if (addr, size) == (0x500c, 8):
                return struct.pack('<ii', 3 if n.flags[4] == 0 and n._write.called else 0, 5)
            raise AssertionError((addr, size))
        n.read.side_effect = read
        def write(addr, value, *, size):
            self.assertEqual(size, 1)
            n.flags[addr - 0x4000] = value
            if addr == 0x4004 and value == 1 and n.ack:
                n.state = n.press_state; n.latch = 1
            if addr == 0x4024 and value == 0 and n.release_ack:
                n.latch = 0
            if addr == 0x4004 and value == 0 and n.ack:
                n.state = n.release_state if n.ready else 6
                n.depth = 378 if n.ready and n.state == 2 else 0
        n._write.side_effect = write
        return n

    @patch('pp2.fishing.equipment_state')
    def test_refresh_checks_live_stage_and_native_stock_debit(self, equipment):
        for remaining in (32, 33):
            n = self.nav(30)
            n.press_state, n.release_state = 23, 30
            current = dict(rod=2, bait=dict(group='maggot', slot=0, stock_remaining=33))
            after = dict(rod=2, bait=dict(current['bait'], stock_remaining=remaining))
            equipment.side_effect = [dict(current=current), dict(current=after)]
            if remaining == 32:
                self.assertFalse(_refresh_bait(n, 0x3000, current, Mock())['refresh_due'])
            else:
                with self.assertRaisesRegex(RuntimeError, 'not confirmed'):
                    _refresh_bait(n, 0x3000, current, Mock())
            self.assertEqual(n._write.call_args_list, [
                call(0x4025, 1, size=1), call(0x4024, 1, size=1), call(0x4004, 1, size=1),
                call(0x4024, 0, size=1), call(0x4025, 0, size=1), call(0x4004, 0, size=1)])

    def test_native_pulse_lowers_lure_without_writing_depth(self):
        for state, clip in ((1, 24), (30, 24), (30, 40)):
            n = self.nav(state)
            n.values[0x21ac] = clip
            self.assertEqual(lower_lure(n), 378)
            self.assertEqual(n._write.call_args_list,
                             [call(0x4024, 1, size=1), call(0x4004, 1, size=1),
                              call(0x4024, 0, size=1), call(0x4004, 0, size=1)])
            self.assertEqual(n.flags, {4: 0, 0x24: 0})
            self.assertEqual(n.latch, 0)

    def test_refuses_real_controller(self):
        n = self.nav(); n.values[0x4000] = 55
        with self.assertRaisesRegex(RuntimeError, 'controller is busy'): lower_lure(n)
        n._write.assert_not_called()

    def test_refuses_already_lowered_or_standing_player(self):
        for state, clip in ((2, 24), (30, 5), (30, 39), (30, 41)):
            n = self.nav(state); n.values[0x21ac] = clip
            with self.assertRaises(RuntimeError): lower_lure(n)
            n._write.assert_not_called()

    @patch('pp2.fishing.time.sleep')
    def test_ack_timeout_releases_controller(self, sleep):
        n = self.nav(); n.ack = False
        with patch('pp2.fishing.time.monotonic', side_effect=[i/10 for i in range(100)]):
            with self.assertRaisesRegex(TimeoutError, 'not acknowledged'):
                lower_lure(n, timeout_s=1)
        self.assertEqual(n.flags, {4: 0, 0x24: 0})
        self.assertEqual(n._write.call_count, 4)

    @patch('pp2.fishing.time.sleep')
    def test_depth_timeout_does_not_repeat_pulse(self, sleep):
        n = self.nav(); n.ready = False
        with patch('pp2.fishing.time.monotonic', side_effect=[i/10 for i in range(100)]):
            with self.assertRaisesRegex(TimeoutError, 'depth not confirmed'):
                lower_lure(n, timeout_s=1)
        self.assertEqual(n._write.call_count, 4)
        self.assertEqual(n.flags, {4: 0, 0x24: 0})

    @patch('pp2.fishing.time.sleep')
    def test_delayed_release_does_not_send_a_second_press(self, sleep):
        n = self.nav()
        n.release_ack = False
        def release(_):
            if sleep.call_count == 10:
                n.latch = 0
        sleep.side_effect = release
        with patch('pp2.fishing.time.monotonic', side_effect=[i/10 for i in range(100)]):
            self.assertEqual(lower_lure(n), 378)
        self.assertEqual(n._write.call_args_list.count(call(0x4024, 1, size=1)), 1)

    @patch('pp2.fishing.time.sleep')
    def test_release_timeout_still_disconnects_controller(self, sleep):
        n = self.nav(); n.release_ack = False
        with patch('pp2.fishing.time.monotonic', side_effect=[i/10 for i in range(100)]):
            with self.assertRaisesRegex(TimeoutError, 'button release'):
                lower_lure(n)
        self.assertEqual(n.flags, {4: 0, 0x24: 0})

    def test_restart_or_interrupt_releases_controller(self):
        for result, error in ((False, RuntimeError), (KeyboardInterrupt(), KeyboardInterrupt)):
            n = self.nav(); n.revalidate.side_effect = [True, True, result]
            with self.assertRaises(error): lower_lure(n)
            self.assertEqual(n.flags, {4: 0, 0x24: 0})

    def test_write_failure_releases_button(self):
        n = self.nav(); original = n._write.side_effect
        def write(addr, value, **kwargs):
            if (addr, value) == (0x4004, 1): raise RuntimeError('write fail')
            original(addr, value, **kwargs)
        n._write.side_effect = write
        with self.assertRaisesRegex(RuntimeError, 'write fail'): lower_lure(n)
        self.assertEqual(n.flags, {4: 0, 0x24: 0})

    def test_invalid_timeout_never_writes(self):
        for timeout in (0, -1, float('nan'), float('inf')):
            n = self.nav()
            with self.assertRaises(ValueError): lower_lure(n, timeout)
            n._write.assert_not_called()

    @patch('pp2.fishing.bite_state', return_value={'biting': True, 'hooked': False, 'hole_id': 123, 'strike_score': 37})
    def test_strike_accepts_only_native_hooked_states(self, snapshot):
        for state, expected in ((12, True), (13, True), (9, False), (35, False)):
            n = self.nav(2); n.press_state = n.release_state = state
            self.assertEqual(strike(n), expected)
            self.assertEqual(n.flags, {4: 0, 0x24: 0})
            self.assertEqual(n._write.call_count, 4)

    @patch('pp2.fishing.bite_state', return_value={'biting': False, 'hooked': False})
    def test_strike_rejects_expired_window_without_input(self, snapshot):
        n = self.nav(2)
        with self.assertRaisesRegex(RuntimeError, 'no active bite'): strike(n)
        n._write.assert_not_called()

    @patch('pp2.fishing.bite_state', return_value={'biting': False, 'hooked': True})
    def test_strike_does_not_press_again_when_already_hooked(self, snapshot):
        n = self.nav(12)
        self.assertTrue(strike(n))
        n._write.assert_not_called()


class BiteTests(unittest.TestCase):
    def nav(self, status=1, generation=0x10000001):
        n = Mock(spec=Nav)
        n.human = 0x1000; n.base = 0x840000
        n.revalidate.return_value = True
        n.values = {0xc084a8: 0x2000, 0x21bc: 0x1000, 0x14c0: 123,
                    0x23b8: 2, 0x2414: 378, 0x21b0: 0x6000, 0x220c: 0x10000001,
                    0xc06948: 0x3000, 0x3000: 10, 0x3008: 0x4000,
                    0x4004: 0x5000, 0x224c: 1}
        n.read_ptr.side_effect = n.values.__getitem__
        n.read_i32.side_effect = n.values.__getitem__
        timer = bytearray(0x30)
        for offset, value in ((0, generation), (0x18, 0x224c), (0x28, status)):
            struct.pack_into('<I', timer, offset, value)
        curve = bytearray(0x310)
        curve[0xff:0x101] = bytes([77, 61])
        struct.pack_into('<i', curve, 0x308, 2)
        struct.pack_into('<f', curve, 0x30c, 1)
        n.curve = curve
        n.read.side_effect = lambda address, size: bytes(timer if address == 0x5000 else n.curve)
        return n

    def test_score_interpolation_and_bounds(self):
        curve = self.nav().curve
        self.assertEqual([_bite_sample(curve, p)[0] for p in (-1, 0, 0.5, 1, 2)],
                         [0, 0, 50, 100, 0])
        struct.pack_into('<f', curve, 0x30c, 0)
        with self.assertRaisesRegex(RuntimeError, 'invalid bite curve'):
            _bite_sample(curve, 1)

    def test_opposite_nod_signals_allow_the_same_strike(self):
        n = self.nav()
        n.curve[:2] = bytes([20, 28])
        self.assertEqual(_bite_sample(n.curve, 0.5), (50, 0))
        for value, expected in [(20, -19), (28, 20)]:
            n.curve[1] = value
            state = bite_state(n)
            self.assertEqual(state['nod_signal'], expected)
            self.assertTrue(state['biting'])
            self.assertEqual(state['strike_score'], 100)

    def test_live_timer_and_curve_give_positive_window_without_writes(self):
        n = self.nav()
        state = bite_state(n)
        self.assertTrue(state['bite_active'])
        self.assertTrue(state['biting'])
        self.assertEqual(state['strike_score'], 100)
        self.assertFalse(state['hooked'])
        n._write.assert_not_called()

    def test_expired_paused_and_recycled_timers_are_not_bites(self):
        for status, generation in ((2, 0x10000001), (0, 0x10000001), (1, 0x20000001)):
            n = self.nav(status, generation)
            state = bite_state(n)
            self.assertFalse(state['biting'])
            self.assertEqual(state['strike_score'], 0)

    def test_timer_replaced_during_read_is_not_reported(self):
        n = self.nav(); original = n.read.side_effect
        def read(addr, size):
            result = original(addr, size)
            if addr == 0x6000: n.values[0x220c] = 0x20000001
            return result
        n.read.side_effect = read
        self.assertFalse(bite_state(n)['biting'])

    def test_hooked_state_is_separate_from_bite_window(self):
        n = self.nav(status=2); n.values[0x23b8] = 12
        state = bite_state(n)
        self.assertTrue(state['hooked'])
        self.assertFalse(state['biting'])

    def test_other_owner_is_rejected(self):
        n = self.nav(); n.values[0x21bc] = 0x9000
        with self.assertRaisesRegex(RuntimeError, 'session unavailable'):
            bite_state(n)

    def test_restart_during_read_is_rejected(self):
        n = self.nav(); n.revalidate.side_effect = [True, False]
        with self.assertRaisesRegex(RuntimeError, 'session changed'):
            bite_state(n)

    @patch('pp2.fishing.time.sleep')
    def test_wait_times_out_without_striking(self, sleep):
        n = self.nav(status=2)
        with patch('pp2.fishing.time.monotonic', side_effect=[0, 0, 1]):
            with self.assertRaises(TimeoutError): wait_bite(n, timeout_s=1)
        n._write.assert_not_called()

    @patch('pp2.fishing.time.sleep')
    def test_wait_skips_weak_bite_until_threshold(self, sleep):
        n = self.nav()
        snapshot = bite_state(n)
        with patch('pp2.fishing.bite_state', side_effect=[
                dict(snapshot, strike_score=12), dict(snapshot, strike_score=37)]):
            self.assertEqual(wait_bite(n, min_score=37)['strike_score'], 37)
        sleep.assert_called_once()
        for invalid in (0, True, 1.5):
            with self.assertRaises(ValueError):
                wait_bite(n, min_score=invalid)
        n._write.assert_not_called()

    def test_wait_returns_detected_bite_without_striking(self):
        n = self.nav()
        self.assertTrue(wait_bite(n)['biting'])
        n._write.assert_not_called()

    @patch('pp2.fishing.time.sleep')
    def test_wait_does_not_switch_to_a_different_hole(self, sleep):
        n = self.nav(status=2)
        def move(_): n.values[0x14c0] = 456
        sleep.side_effect = move
        with self.assertRaisesRegex(RuntimeError, 'session changed'):
            wait_bite(n)
        n._write.assert_not_called()

    def test_invalid_timeout_and_above_water_are_rejected(self):
        for timeout in (0, -1, float('nan'), float('inf')):
            with self.assertRaises(ValueError): wait_bite(self.nav(), timeout)
        n = self.nav(); n.values[0x2414] = 0
        with self.assertRaisesRegex(RuntimeError, 'lower the lure'): wait_bite(n)
        n._write.assert_not_called()


class CatchTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('pp2.telemetry.record_landing'))

    def nav(self):
        n = Mock(spec=Nav); n.human = 0x1000; n.base = 0x840000
        n.revalidate.return_value = True
        n.read.return_value = struct.pack('<8xi120x2i', 1, 1, 16)
        n.read_ptr.side_effect = {0xc084a8: 0x2000, 0x21bc: 0x1000}.__getitem__
        n.values = {0x14c0: 123, 0x23b8: 13}
        n.read_i32.side_effect = n.values.__getitem__
        return n

    def test_resume_fight_at_hole_without_input(self):
        n = self.nav()
        n.values[0x23b8] = 34
        n.read.side_effect = lambda addr, size: bytes(size)
        with patch('pp2.fishing.wait_catch', side_effect=FishLost()), patch('pp2.fishing._wait_ready'), \
                patch('pp2.fishing.equipment_state', return_value={'current': dict(rod=None, lure=None, bait=None)}):
            self.assertEqual(follow_fight(n, 123)['outcome'], 'lost')
        n.values[0x23b8] = 30
        with self.assertRaisesRegex(RuntimeError, 'no active'):
            follow_fight(n, 123)
        n._write.assert_not_called()

    @patch('pp2.fishing.time.sleep')
    def test_oversize_then_break_is_not_an_ordinary_miss(self, sleep):
        n = self.nav()
        n.read.side_effect = lambda addr, size: bytes(size)
        n.values[0x23b8] = 34
        sleep.side_effect = lambda _: n.values.update({0x23b8: 16})
        with patch('pp2.fishing._wait_ready') as ready, patch('pp2.fishing.equipment_state',
                return_value={'current': dict(rod=None, lure=None, bait=None)}):
            result = follow_fight(n, 123)
        ready.assert_called_once()
        self.assertTrue(result['oversized_at_hole'])
        self.assertEqual(result['reason'], 'line_snapped')
        self.assertEqual(result['catch']['count'], 0)
        n._write.assert_not_called()

    def test_positions_require_correct_species_and_weight(self):
        n = self.nav()
        n.read_ptr.side_effect = {0x136C: 100, 108: 200, 204: 300}.__getitem__
        n.values[0x1360] = 1
        totals = n.read.return_value
        for species, weight in ((1, 16), (2, 17), (2, 16)):
            entry = struct.pack('<ii44xiii', species, weight, 55685, 57520, 206)
            n.read.side_effect = lambda addr, size: entry if addr == 300 else totals
            result = catch_positions(n)
            if (species, weight) == (2, 16):
                self.assertEqual(result, [dict(species='ruffe', weight_g=16, x_m=556.85,
                                               y_m=575.2, depth_cm=206)])
            else:
                self.assertEqual(result, [])
        n._write.assert_not_called()

    def test_real_bag_totals_are_read_without_writes(self):
        n = self.nav()
        self.assertEqual(catch_totals(n), dict(count=1, total_weight_g=16, species_counts={'ruffe': 1}))
        n.read.assert_called_once_with(0x13a8, 140)
        n._write.assert_not_called()

    @patch('pp2.fishing.time.sleep')
    def test_species_is_the_increment_not_the_most_common_fish(self, sleep):
        n = self.nav()
        before = dict(count=2, total_weight_g=109, species_counts={'perch': 2})
        n.read.return_value = struct.pack('<4x2i120x2i', 2, 1, 3, 125)
        result = wait_catch(n, before)
        self.assertEqual(result['species'], 'ruffe')
        self.assertEqual(result['added_weight_g'], 16)
        self.assertEqual(result['species_counts'], {'perch': 2, 'ruffe': 1})

    def test_species_sum_must_match_the_official_total(self):
        n = self.nav()
        n.read.return_value = struct.pack('<132x2i', 1, 59)
        with self.assertRaisesRegex(RuntimeError, 'inconsistent species'):
            catch_totals(n)

    @patch('pp2.fishing.time.sleep')
    def test_multiple_additions_do_not_identify_a_single_fish(self, sleep):
        n = self.nav()
        n.read.return_value = struct.pack('<4x2i120x2i', 1, 1, 2, 66)
        result = wait_catch(n, dict(count=0, total_weight_g=0, species_counts={}))
        self.assertIsNone(result['species'])

    def test_invalid_or_restarted_catch_bag_is_rejected(self):
        n = self.nav(); n.read.return_value = struct.pack('<132x2i', -1, 0)
        with self.assertRaisesRegex(RuntimeError, 'invalid catch'): catch_totals(n)
        n = self.nav(); n.revalidate.side_effect = [True, False]
        with self.assertRaisesRegex(RuntimeError, 'player changed'): catch_totals(n)

    @patch('pp2.fishing.time.sleep')
    def test_wait_requires_accounted_weight_not_just_count_or_animation(self, sleep):
        n = self.nav()
        before = {'count': 0, 'total_weight_g': 0}
        snapshots = [{'count': 0, 'total_weight_g': 0}, {'count': 1, 'total_weight_g': 0},
                     {'count': 1, 'total_weight_g': 16}, {'count': 1, 'total_weight_g': 16}]
        with patch('pp2.fishing.catch_totals', side_effect=snapshots):
            result = wait_catch(n, before)
        self.assertEqual(result, dict(snapshots[-1], species=None, added_count=1, added_weight_g=16))
        n._write.assert_not_called()

    def test_miss_or_escape_is_not_reported_as_a_catch(self):
        for state in (9, 15, 16, 30, 35):
            n = self.nav(); n.values[0x23b8] = state
            n.read.return_value = bytes(140)
            with self.assertRaisesRegex(RuntimeError, 'not landed'):
                wait_catch(n, {'count': 0, 'total_weight_g': 0})
            n._write.assert_not_called()

    @patch('pp2.fishing.time.sleep')
    def test_still_fighting_times_out_without_fake_catch(self, sleep):
        n = self.nav(); n.read.return_value = bytes(140)
        with patch('pp2.fishing.time.monotonic', side_effect=[0, 0, 1]):
            with self.assertRaises(TimeoutError):
                wait_catch(n, {'count': 0, 'total_weight_g': 0}, timeout_s=1)
        n._write.assert_not_called()

    @patch('pp2.fishing.time.sleep')
    def test_changed_hole_aborts_catch_wait(self, sleep):
        n = self.nav(); n.read.return_value = bytes(140)
        sleep.side_effect = lambda _: n.values.update({0x14c0: 456})
        with self.assertRaisesRegex(RuntimeError, 'session changed'):
            wait_catch(n, {'count': 0, 'total_weight_g': 0})

    def test_wait_rejects_invalid_arguments_before_reading_memory(self):
        n = self.nav()
        for timeout in (0, -1, float('nan'), float('inf')):
            with self.assertRaises(ValueError): wait_catch(n, {}, timeout)
        with self.assertRaises(ValueError): wait_catch(n, {'count': -1, 'total_weight_g': 0})
        n.revalidate.assert_not_called()


class PatternTests(unittest.TestCase):
    def test_early_cutoff_only_shortens_silent_window(self):
        for signal, expected in [(False, 35), (True, 60)]:
            bites = []
            event = {}
            elapsed = 0

            def wait(nav, seconds, **kwargs):
                nonlocal elapsed
                elapsed += seconds
                if signal and elapsed >= 35:
                    bites.append({'peak_seen': 12})
                raise TimeoutError

            with patch('pp2.fishing.time.monotonic', side_effect=lambda: elapsed), \
                    patch('pp2.fishing.wait_bite', side_effect=wait), \
                    patch('pp2.fishing.bite_state', return_value=dict(state=2, hooked=False, biting=False,
                                                                      bite_active=False)), \
                    patch('pp2.fishing._motion', return_value=True):
                _fish_window(Mock(), 100, Mock(), event, 60, 80, 'vertical_pulse', signals=bites, quiet_s=35)
            self.assertEqual(elapsed, expected)
            self.assertEqual(bool(event.get('quiet_timeout')), not signal)

    def test_no_motion_during_active_bite_and_no_new_deadline(self):
        event = {}
        inactive = dict(state=2, hooked=False, biting=False, bite_active=False)
        with patch('pp2.fishing.time.monotonic', side_effect=[0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5]), \
                patch('pp2.fishing.wait_bite', side_effect=TimeoutError()), \
                patch('pp2.fishing.bite_state', side_effect=[inactive, dict(inactive, bite_active=True),
                                                             inactive, inactive]), \
                patch('pp2.fishing._motion') as motion:
            self.assertIsNone(_fish_window(Mock(), 100, Mock(), event, 5, 80, 'micro_burst'))
        self.assertEqual(event['jigs'], 3)
        self.assertEqual([c.kwargs['amplitude'] for c in motion.call_args_list], [20, 20, 50])

    def test_landing_during_jig_ends_window_without_another_poll(self):
        event = {}
        with patch('pp2.fishing.wait_bite', side_effect=TimeoutError()) as wait, \
                patch('pp2.fishing.bite_state', return_value=dict(state=2, hooked=False, biting=False,
                                                                  bite_active=False)), \
                patch('pp2.fishing._motion', return_value=12):
            bite = _fish_window(Mock(), 100, Mock(), event, 5, 80, 'vertical_pulse')
        self.assertTrue(bite['hooked'])
        self.assertEqual(event['landing_during_jig'], 12)
        wait.assert_called_once()

    def test_unconfirmed_motion_never_counts_as_empty_water(self):
        event = {}
        with patch('pp2.fishing.wait_bite', side_effect=TimeoutError()), \
                patch('pp2.fishing.bite_state', return_value=dict(state=2, hooked=False, biting=False,
                                                                  bite_active=False)), \
                patch('pp2.fishing._motion', side_effect=TimeoutError('motion not acknowledged')):
            with self.assertRaisesRegex(TimeoutError, 'motion not acknowledged'):
                _fish_window(Mock(), 100, Mock(), event, 5, 80, 'balance_sweep')
        self.assertEqual(event['jigs'], 0)


class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.nav = n = CatchTests().nav()
        n.anim_obj.return_value = 0x3000
        n.values.update({0x23b8: 2, 0x23c0: 2, 0x2420: 250, 0x24f0: -1380, 0x31ac: 24,
                         0x4000: -1, 0x4020: 0, 0x400c: 0, 0xbfccc4: 0})
        n.read_ptr.side_effect = {0xc084a8: 0x2000, 0x21bc: 0x1000, 0xbfc7b8: 0x4000,
                                  0x25b0: 0x5000}.__getitem__
        n.read.side_effect = lambda addr, size: bytes(size)
        self.depth = 150
        self.bite = self.enterContext(patch('pp2.fishing.bite_state'))
        self.bite.side_effect = lambda _: dict(state=2, depth_cm=self.depth, bite_active=False)
        self.enterContext(patch('pp2.fishing.time.sleep'))
        def write(addr, value, *, size=4):
            n.values[addr] = value
            if addr == 0x4004 and value:
                if n.values[0x4020]:
                    self.depth += n.values[0x4020] * 15
                    n.values.update({0x23b8: 19, 0x4020: 0})
                else:
                    n.values.update({0x23b8: 4, 0x24f0: -1400})
            elif addr == 0x4004:
                n.values.update({0x23b8: 2, 0x24f0: -1380})
        n._write.side_effect = write

    def stroke(self, *, until=5, bite_at=10):
        from pp2.fishing import _motion
        n = self.nav
        n.values[0x2414] = 150
        n.read.side_effect = lambda addr, size: bytes([n.values.get(addr, 0)]) if size == 1 else bytes(size)
        now = 0
        def sleep(seconds):
            nonlocal now
            now += seconds
        self.bite.side_effect = lambda _: dict(state=4, depth_cm=150, bite_active=now >= bite_at,
                                              hooked=False)
        with patch('pp2.fishing.time.monotonic', side_effect=lambda: now), \
                patch('pp2.fishing.time.sleep', side_effect=sleep):
            self.assertTrue(_motion(n, 0x2000, Mock(), 0, stroke='rise', until=until))
        writes = n._write.call_args_list
        self.assertEqual([c.args[1] for c in writes if c.args[0] == 0x4004], [1, 0])
        return [c.args[1] for c in writes if c.args[0] == 0x400c]

    def test_slow_lift_has_ramp_and_return_on_one_connection(self):
        self.assertEqual(self.stroke(), [-20, -26, -32, -38, -44, -50, -40, -30, -20, -10, 0])

    def test_weak_bite_stops_lift_without_finishing_ramp(self):
        self.assertEqual(self.stroke(bite_at=0.29), [-20, -26, 0])

    def test_deadline_cuts_lift_short(self):
        self.assertEqual(self.stroke(until=0.12), [-20, 0])

    def test_reel_and_jig_only_touch_controller(self):
        result = present_lure(self.nav, 123, depth_cm=105, jig=True)
        self.assertEqual((result['steps'], result['depth_cm'], result['jigged']), (2, 120, True))
        self.assertEqual(present_lure(self.nav, 123, depth_cm=150)['depth_cm'], 135)
        self.assertEqual({c.args[0] for c in self.nav._write.call_args_list}, {0x4004, 0x400c, 0x4020})
        self.assertEqual(self.nav.values[0x4004], 0)
        self.assertEqual(self.nav.values[0x400c], 0)

    def test_bite_interrupts_before_jig(self):
        self.bite.side_effect = [dict(state=2, depth_cm=150, bite_active=False),
                                 dict(state=2, depth_cm=135, bite_active=True)]
        result = present_lure(self.nav, 123, depth_cm=60, jig=True)
        self.assertFalse(result['reached'])
        self.assertFalse(result['jigged'])
        self.assertEqual(result['steps'], 1)

    def test_no_progress_does_not_repeat(self):
        self.bite.side_effect = None
        self.bite.return_value = dict(state=2, depth_cm=150, bite_active=False)
        with self.assertRaisesRegex(RuntimeError, 'not reached'):
            present_lure(self.nav, 123, depth_cm=60)
        self.assertEqual(self.nav._write.call_args_list.count(call(0x4020, -1)), 1)

    def test_rejects_invalid_depth_wrong_hole_and_busy_controller(self):
        for depth in (None, 49, 246, True, 80.5):
            with self.assertRaises(ValueError):
                present_lure(self.nav, 123, depth_cm=depth)
        with self.assertRaises(RuntimeError):
            present_lure(self.nav, 456, jig=True)
        self.nav.values[0x4000] = 1
        with self.assertRaises(RuntimeError):
            present_lure(self.nav, 123, jig=True)
        self.nav._write.assert_not_called()

    def test_hook_on_jig_release_does_not_wait_for_idle_or_repeat(self):
        from pp2.fishing import _motion
        n = self.nav
        n.values[0x2414] = 223
        write = n._write.side_effect

        def hook(addr, value, **kwargs):
            write(addr, value, **kwargs)
            if addr == 0x4004 and value == 0:
                n.values[0x23b8] = 12

        n._write.side_effect = hook
        self.assertEqual(_motion(n, 0x2000, Mock(), 0, allow_passive=True), 12)
        self.assertEqual([c.args for c in n._write.call_args_list],
                         [(0x400c, -20), (0x4004, 1), (0x400c, 0), (0x4004, 0)])

    def test_jig_timeout_requires_same_depth_and_neutral_controller(self):
        from pp2.fishing import _motion
        n = self.nav
        for drift in (0, 10):
            n.values[0x2414] = 150
            def write(addr, value, **kwargs):
                n.values[addr] = value
                if addr == 0x4004 and value == 0:
                    n.values[0x2414] += drift
            n._write.side_effect = write
            with patch('pp2.fishing.time.monotonic', side_effect=[0, 1, 1, 1, 1, 1]):
                if drift:
                    with self.assertRaisesRegex(TimeoutError, 'not safely restored'):
                        _motion(n, 0x2000, Mock(), 0, allow_passive=True)
                else:
                    self.assertFalse(_motion(n, 0x2000, Mock(), 0, allow_passive=True))
            self.assertEqual(n.values[0x4004], 0)
            self.assertEqual(n.values[0x400c], 0)
            self.assertEqual(n._write.call_args_list.count(call(0x400c, -20)), 1)
            n._write.reset_mock()

    def test_reel_triggering_jig_requires_confirmed_restoration(self):
        from pp2.fishing import _motion
        n = self.nav
        for drift in (0, -18):
            n.values[0x2414] = 953
            def write(addr, value, **kwargs):
                n.values[addr] = value
                if addr == 0x4004:
                    state = 4 if value else 2
                    n.values.update({0x23b8: state, 0x23c0: state, 0x24f0: -1400 if value else -1380})
                    if not value:
                        n.values[0x2414] += drift
            n._write.side_effect = write
            with patch('pp2.fishing.time.monotonic', side_effect=[0, 1, 1, 1]):
                if drift:
                    with self.assertRaisesRegex(TimeoutError, 'not safely restored'):
                        _motion(n, 0x2000, Mock(), -1, allow_passive=True)
                else:
                    self.assertEqual(_motion(n, 0x2000, Mock(), -1, allow_passive=True), 0)
            self.assertEqual(n._write.call_args_list.count(call(0x4020, -1)), 1)
            self.assertEqual((n.values[0x4004], n.values[0x4020]), (0, 0))
            n._write.reset_mock()

    def test_unacknowledged_step_releases_and_clears_pending_delta(self):
        n = self.nav
        n._write.side_effect = lambda addr, value, **kw: n.values.update({addr: value})
        with patch('pp2.fishing.time.monotonic', side_effect=[0, 1]):
            with self.assertRaises(TimeoutError):
                present_lure(n, 123, depth_cm=60)
        self.assertEqual(n.values[0x4020], 0)
        self.assertEqual(n.values[0x4004], 0)


class HoleTests(unittest.TestCase):
    def test_time_reserve_prevents_new_attempt(self):
        self.clock.return_value = dict(remaining_s=200, return_reserve_s=90)
        self.assertEqual(fish_hole(self.nav, 1)['stop'], 'return_due')
        self.lower_lure.assert_not_called()
        self.nav._write.assert_not_called()

    def setUp(self):
        self.enterContext(patch('pp2.telemetry.record_landing'))
        self.attempt = self.enterContext(patch('pp2.telemetry.attempt'))
        self.clock = self.enterContext(patch('pp2.fishing.match_state',
                                            return_value=dict(remaining_s=7200, return_reserve_s=90)))
        self.nav = n = CatchTests().nav()
        n.anim_obj.return_value = 0x3000
        n.values.update({0x23b8: 30, 0x23c0: 30, 0x2414: 0, 0x31ac: 40, 0x4000: 4})
        n.read_ptr.side_effect = {0xc084a8: 0x2000, 0x21bc: 0x1000, 0x2194: 0x4000,
                                  0x239c: 0x5000, 0x23a0: 0x5000, 0x23a4: 0x5000}.__getitem__
        self.condition = 5
        n.read.side_effect = lambda addr, size: struct.pack('<ii', 3, self.condition) if addr == 0x500c else (
            bytes(8) if addr == 0xc084b8 else struct.pack('<4xi124x2i', 1, 1, 56))
        for name in ('equipment_state', 'lower_lure', 'wait_bite', 'strike', 'wait_catch'):
            mock = self.enterContext(patch('pp2.fishing.' + name))
            setattr(self, name, mock)
        self.equipment_state.return_value = {'current': {
            'rod': {'model_id': 4}, 'lure': dict(id=40, group=2, available=True),
            'bait': dict(group='bloodworm', key='bloodworm', stock_remaining=3, on_hook_active=True)}}
        self.lower_lure.return_value = 235
        self.wait_bite.return_value = {'strike_score': 81}

    @patch('pp2.fishing.time.monotonic', side_effect=[0, 1, 2, 3, 4, 5, 6, 60])
    def test_miss_loss_and_catch_exclude_previous_bag(self, clock):
        self.strike.side_effect = [False, True, True]
        self.wait_catch.side_effect = [FishLost(), dict(count=2, total_weight_g=96,
                                                       species_counts={'perch': 1, 'roach': 1},
                                                       species='roach', added_count=1, added_weight_g=40)]
        result = fish_hole(self.nav, 3)
        self.assertEqual([e['outcome'] for e in result['attempts']], ['miss', 'lost', 'caught'])
        self.assertEqual([e['hooked'] for e in result['attempts']], [False, True, True])
        self.assertEqual(result['fish_per_minute'], 1)
        self.assertEqual(result['grams_per_minute'], 40)
        self.assertEqual(result['attempts'][-1]['species'], 'roach')
        self.assertEqual([e['bait_after']['condition'] for e in result['attempts']], [5, 5, 5])

    def test_silence_review_keeps_lure_down_after_weak_signal(self):
        self.nav.values[0x2420] = 1000
        for quiet in (True, False):
            def wait(nav, fishing, guard, event, *args, **kwargs):
                event['quiet_timeout'] = quiet
            with patch('pp2.fishing.present_lure', side_effect=[dict(depth_cm=969), dict(depth_cm=500)]) as move, \
                    patch('pp2.fishing._fish_window', side_effect=wait):
                fish_hole(self.nav, 1, jig=True, depth_cm=985, next_depths=[500],
                          stop_on_quiet=True)
            self.assertEqual(move.call_count, 1 if quiet else 2)
            self.lower_lure.assert_called_once()
            self.lower_lure.reset_mock()

    def test_three_depths_one_drop_with_full_windows(self):
        self.nav.values[0x2420] = 1491
        with patch('pp2.fishing.present_lure', side_effect=[dict(depth_cm=d) for d in (1460, 740, 60)]) as move, \
                patch('pp2.fishing._fish_window', return_value=None) as window:
            result = fish_hole(self.nav, 1, jig=True, depth_cm=1476, next_depths=[745, 60])
        self.lower_lure.assert_called_once()
        self.assertEqual([c.kwargs['depth_cm'] for c in move.call_args_list], [1476, 745, 60])
        self.assertEqual([c.args[4] for c in window.call_args_list], [60, 60, 60])
        event = result['attempts'][0]
        self.assertTrue(event['depths_complete'])
        self.assertEqual(event['depths_cm'], [1460, 740, 60])

    def test_bite_at_second_depth_stops_before_third(self):
        self.nav.values[0x2420] = 1491
        self.wait_catch.return_value = dict(count=2, total_weight_g=387, species_counts={'perch': 2},
                                            species='perch', added_count=1, added_weight_g=331)
        with patch('pp2.fishing.present_lure', side_effect=[dict(depth_cm=1460), dict(depth_cm=740)]), \
                patch('pp2.fishing._fish_window', side_effect=[None, dict(depth_cm=738, strike_score=87)]):
            result = fish_hole(self.nav, 1, jig=True, depth_cm=1476, next_depths=[745, 60])
        self.lower_lure.assert_called_once()
        self.assertEqual(result['attempts'][0]['depth_cm'], 738)

    def test_balance_reel_fallback_waits_without_retry(self):
        self.nav.values[0x2420] = 1033
        positions = [dict(depth_cm=1010), dict(depth_cm=953, passive_reason='reel_triggered_jig')]
        with patch('pp2.fishing.present_lure', side_effect=positions), \
                patch('pp2.fishing._fish_window', return_value=None) as window:
            result = fish_hole(self.nav, 1, jig=True, depth_cm=1018, next_depths=[516, 60])
        self.assertIsNone(window.call_args.args[6])
        self.assertNotIn('depths_complete', result['attempts'][0])

    def test_already_hooked_fish_uses_official_bag_without_strike(self):
        self.wait_bite.return_value = dict(hooked=True, strike_score=None)
        self.wait_catch.return_value = dict(count=2, total_weight_g=85, species_counts={'perch': 2},
                                            species='perch', added_count=1, added_weight_g=29)
        result = fish_hole(self.nav, 1)
        self.strike.assert_not_called()
        self.wait_catch.assert_called_once()
        self.assertEqual(result['added_weight_g'], 29)
        self.assertEqual(result['attempts'][0]['outcome'], 'caught')

    @patch('pp2.fishing._refresh_bait')
    def test_shrimp_and_paste_use_active_hook_and_conserve_last_stage(self, refresh):
        rig = self.equipment_state.return_value['current']
        rig['lure']['id'] = 35
        self.strike.return_value = False
        for group, key, offset in [('shrimp', 'shrimp', 0x23a0), ('paste', 'red_paste', 0x23a4)]:
            rig['bait'].update(group=group, key=key, stock_remaining=0)
            self.condition = 0
            self.lower_lure.reset_mock()
            self.nav.read_ptr.reset_mock()
            self.assertEqual(fish_hole(self.nav, 1)['stop'], 'no_active_bait')
            self.nav.read_ptr.assert_any_call(offset)
            self.lower_lure.assert_not_called()
            rig['bait']['stock_remaining'] = 1
            self.condition = 1
            refresh.reset_mock()
            event = fish_hole(self.nav, 1)['attempts'][0]
            refresh.assert_not_called()
            self.assertEqual(event['bait_after']['condition'], 1)
            self.condition = 0
            refresh.return_value = dict(stage=3, condition=5, refresh_due=False)
            event = fish_hole(self.nav, 1)['attempts'][0]
            refresh.assert_called_once()
            self.assertEqual(event['bait_replaced'], key)

    def test_missed_strike_replaces_stripped_bloodworm_before_next_drop(self):
        def miss(*args, **kwargs):
            self.condition = 0
            return False

        def refresh(*args):
            self.assertEqual(self.lower_lure.call_count, 1)
            self.condition = 5
            return dict(stage=3, condition=5, refresh_due=False)

        self.strike.side_effect = miss
        with patch('pp2.fishing._refresh_bait', side_effect=refresh) as replace:
            first, second = fish_hole(self.nav, 2)['attempts']
        replace.assert_called_once()
        self.assertTrue(first['bait_after']['refresh_due'])
        self.assertEqual(second['bait_replaced'], 'bloodworm')
        self.assertEqual(self.lower_lure.call_count, 2)

    def test_bloodworm_empty_despite_inventory_and_no_stock(self):
        self.condition = 0
        self.equipment_state.return_value['current']['bait']['stock_remaining'] = 0
        self.assertEqual(fish_hole(self.nav, 1)['stop'], 'no_active_bait')
        self.lower_lure.assert_not_called()

    def test_lost_lure_stops_before_second_drop(self):
        self.wait_catch.side_effect = FishLost()
        current = self.equipment_state.return_value['current']
        bare = dict(current, lure=None, bait=None, rod=dict(model_id=4, guide_number=2, lure_id=None))
        self.equipment_state.side_effect = [dict(current=current), dict(current=bare)]
        result = fish_hole(self.nav, 2)
        self.assertEqual(result['stop'], 'inspect_tackle')
        self.assertEqual(result['attempts'][0]['reason'], 'missing_lure')
        self.assertEqual(result['attempts'][0]['bare_rod'], 2)
        self.assertIn('fight_ms', result['attempts'][0])
        self.lower_lure.assert_called_once()

    @patch('pp2.fishing._refresh_bait')
    @patch('pp2.fishing.bait_state')
    def test_only_worn_maggots_with_stock_are_replaced(self, live, refresh):
        bait = dict(group='maggot', key='red_maggot', stock_remaining=0)
        self.equipment_state.return_value['current']['bait'] = bait
        live.return_value = dict(condition=0, refresh_due=True)
        self.assertEqual(fish_hole(self.nav, 1)['stop'], 'no_active_bait')
        self.lower_lure.assert_not_called()
        refresh.assert_not_called()
        bait['stock_remaining'] = 3
        refresh.return_value = dict(condition=5, refresh_due=False)
        self.strike.return_value = False
        result = fish_hole(self.nav, 1)
        self.assertEqual(result['attempts'][0]['bait_replaced'], 'red_maggot')
        live.return_value = refresh.return_value
        fish_hole(self.nav, 1)
        refresh.assert_called_once()

    @patch('pp2.fishing.time.monotonic', side_effect=[10, 25, 30])
    def test_short_window_accounts_for_lowering_time(self, clock):
        self.wait_bite.side_effect = TimeoutError()
        self.clock.return_value = dict(remaining_s=65, return_reserve_s=45)
        result = fish_hole(self.nav, 2, fish_until=30)
        self.wait_bite.assert_called_once_with(self.nav, 5, min_score=80)
        self.assertEqual(result['stop'], 'time_limit')
        self.lower_lure.assert_called_once()

    def test_timeout_does_not_lower_again(self):
        self.wait_bite.side_effect = TimeoutError()
        self.assertEqual(fish_hole(self.nav, 3)['stop'], 'bite_timeout')
        self.lower_lure.assert_called_once()
        self.strike.assert_not_called()

    def test_hole_change_before_strike_stops_batch(self):
        def move(*args, **kwargs):
            self.nav.values[0x14c0] = 456
            return {'strike_score': 90}
        self.wait_bite.side_effect = move
        with self.assertRaisesRegex(RuntimeError, 'session changed'):
            fish_hole(self.nav, 2)
        self.strike.assert_not_called()

    @patch('pp2.fishing._pulse_b1', return_value=9)
    @patch('pp2.fishing.bite_state')
    def test_retrieve_refuses_live_bite_then_waits_for_idle(self, bite, pulse):
        n = self.nav
        n.values.update({0x23b8: 2, 0x23c0: 2, 0x31ac: 24})
        bite.return_value = dict(state=2, bite_active=True, depth_cm=235)
        with self.assertRaisesRegex(RuntimeError, 'active bite'):
            lift_lure(n, 123)
        pulse.assert_not_called()
        bite.return_value['bite_active'] = False
        def lift(*args):
            n.values.update({0x23b8: 30, 0x23c0: 30, 0x31ac: 40})
            return 9
        pulse.side_effect = lift
        self.condition = 0
        result = lift_lure(n, 123)
        self.assertEqual(result['outcome'], 'retrieved')
        self.assertTrue(result['bait_after']['refresh_due'])
        self.wait_bite.side_effect = TimeoutError()
        with patch('pp2.fishing._refresh_bait', return_value=dict(condition=5)) as refresh:
            event = fish_hole(n, 1)['attempts'][0]
            refresh.assert_called_once()
            self.assertEqual(event['bait_replaced'], 'bloodworm')
        pulse.assert_called_once()

    def test_balance_without_bait_can_fish_but_not_a_bare_baited_hook(self):
        rig = self.equipment_state.return_value['current']
        rig.update(bait=None, lure=dict(group=1, available=True, bait_slot=None, compatible_bait_groups=[]))
        self.wait_bite.side_effect = TimeoutError()
        self.assertEqual(fish_hole(self.nav, 1)['stop'], 'bite_timeout')
        rig['lure']['compatible_bait_groups'] = ['maggot']
        self.assertEqual(fish_hole(self.nav, 1)['stop'], 'no_active_bait')
        self.lower_lure.assert_called_once()

    def test_no_bait_or_mismatched_rod_prevents_lowering(self):
        self.equipment_state.return_value['current']['bait'] = None
        self.assertEqual(fish_hole(self.nav, 1)['stop'], 'no_active_bait')
        self.nav.values[0x4000] = 5
        with self.assertRaisesRegex(RuntimeError, 'active rod'):
            fish_hole(self.nav, 1)
        self.lower_lure.assert_not_called()


if __name__ == '__main__':
    unittest.main()
