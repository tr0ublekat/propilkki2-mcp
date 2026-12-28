import ctypes
import struct
import unittest
from unittest.mock import Mock, call, patch

from pp2.nav import Nav


class StopWalkTests(unittest.TestCase):
    def nav(self, clip):
        n = Nav()
        n.human = 0x1000
        n.revalidate = Mock(return_value=True)
        n.anim_obj = Mock(return_value=0x2000)
        n.read_i32 = Mock(side_effect=[clip, 5])
        n._write = Mock()
        return n

    def test_phase_matched_stop_without_restarting_step(self):
        for clip, stop in ((0, 4), (30, 4), (1, 3), (2, 3), (31, 3)):
            with self.subTest(clip=clip):
                n = self.nav(clip)
                n.stop_walk()
                self.assertEqual(n._write.call_args_list,
                                 [call(0x15e4, 0), call(0x21b0, stop)])
                self.assertEqual(n.read_i32.call_count, 2)

    def test_stopping_or_idle_does_not_queue_another_clip(self):
        for clip in (3, 4, 5):
            n = self.nav(clip)
            n.stop_walk()
            n._write.assert_called_once_with(0x15e4, 0)

    def test_non_walking_animation_is_not_overwritten(self):
        n = self.nav(24)
        with self.assertRaisesRegex(RuntimeError, 'non-walking'):
            n.stop_walk()
        n._write.assert_not_called()

    def test_stop_timeout_is_not_reported_as_success(self):
        n = self.nav(0)
        n.read_i32.side_effect = None
        n.read_i32.return_value = 0
        with patch('pp2.nav.time.monotonic', side_effect=[0, 0, 4]), \
             patch('pp2.nav.time.sleep'):
            with self.assertRaisesRegex(RuntimeError, 'timed out'):
                n.stop_walk()

    def test_restart_aborts_before_reading_old_animator(self):
        n = self.nav(0)
        n.revalidate.side_effect = [True, False]
        with self.assertRaisesRegex(RuntimeError, 'map restarted'):
            n.stop_walk()
        self.assertEqual(n.read_i32.call_count, 1)

    def test_write_errors_are_not_swallowed(self):
        n = self.nav(0)
        n._write.side_effect = RuntimeError('write fail')
        with self.assertRaisesRegex(RuntimeError, 'write fail'):
            n.stop_walk()


class WalkTests(unittest.TestCase):
    def nav(self):
        n = Nav()
        n.human = 0x1000
        n.revalidate = Mock(return_value=True)
        n.rod_active = Mock(return_value=False)
        n.read_ptr = Mock(return_value=0x3000)
        n.read_i32 = Mock(return_value=50000)
        n.pos = Mock(return_value=(0, 0))
        n._write = Mock()
        n.walk_start_mem = Mock()
        n.stop_walk = Mock()
        return n

    def test_invalid_parameters_never_write_memory(self):
        for args in ((float('nan'), 1), (1, float('inf')), (-1, 0), (501, 0)):
            n = self.nav()
            with self.subTest(args=args), self.assertRaises(ValueError):
                n.walk_to_mem(*args)
            n._write.assert_not_called()
            n.stop_walk.assert_not_called()
        for options in ({'tol_m': 0}, {'timeout_s': -1}):
            with self.assertRaises(ValueError):
                self.nav().walk_to_mem(1, 1, **options)

    def test_fishing_is_not_interrupted(self):
        n = self.nav(); n.rod_active.return_value = True
        with self.assertRaisesRegex(RuntimeError, 'rod/drill'):
            n.walk_to_mem(10, 0)
        n._write.assert_not_called()
        n.stop_walk.assert_not_called()

    @patch('pp2.nav.time.sleep')
    def test_arrival_stops_after_one_request(self, sleep):
        n = self.nav(); n.pos.side_effect = [(0, 0), (1000, 0)]
        with patch('pp2.nav.time.monotonic', side_effect=[0, 0, 0.1]):
            self.assertTrue(n.walk_to_mem(10, 0, verbose=False))
        self.assertEqual(n._write.call_args_list,
                         [call(0x14a0, 1000), call(0x14a4, 0),
                          call(0x14ac, 1000), call(0x14b0, 0)])
        n.walk_start_mem.assert_called_once()
        n.stop_walk.assert_called_once()

    @patch('pp2.nav.time.sleep')
    def test_timeout_stops(self, sleep):
        n = self.nav()
        with patch('pp2.nav.time.monotonic', side_effect=[0, 0, 1]):
            self.assertFalse(n.walk_to_mem(10, 0, timeout_s=1, verbose=False))
        n.stop_walk.assert_called_once()

    @patch('pp2.nav.time.sleep')
    def test_stall_retries_the_request(self, sleep):
        n = self.nav(); n.pos.side_effect = [(0, 0), (0, 0), (1000, 0)]
        with patch('pp2.nav.time.monotonic', side_effect=[0, 0, 2.6, 2.7]):
            self.assertTrue(n.walk_to_mem(10, 0, verbose=False))
        self.assertEqual(n.walk_start_mem.call_count, 2)
        n.stop_walk.assert_called_once()

    def test_failed_target_write_stops(self):
        n = self.nav(); n._write.side_effect = RuntimeError('write fail')
        with self.assertRaisesRegex(RuntimeError, 'write fail'):
            n.walk_to_mem(10, 0, verbose=False)
        n.stop_walk.assert_called_once()

    def test_keyboard_interrupt_stops(self):
        n = self.nav(); n.pos.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            n.walk_to_mem(10, 0, verbose=False)
        n.stop_walk.assert_called_once()

    @patch('pp2.nav.time.sleep')
    def test_map_restart_does_not_stop_the_new_player(self, sleep):
        n = self.nav(); calls = 0
        def resolve():
            nonlocal calls
            calls += 1
            if calls >= 3: n.human = 0x9000
            return True
        n.revalidate.side_effect = resolve
        with self.assertRaisesRegex(RuntimeError, 'map restarted'):
            n.walk_to_mem(10, 0, verbose=False)
        self.assertEqual(n._write.call_count, 4)
        n.stop_walk.assert_not_called()


class ConditionsTests(unittest.TestCase):
    def nav(self, hours=15.5, month_index=3, day=18):
        n = Nav(); n.base = 0x400000; n.human = 0x1000
        n.revalidate = Mock(return_value=True)
        pointers = {0x152C: 0x2000, 0x1528: 0x3000,
                    n.base + 0x3C8488: 0x2000, 0x29C4: 0x3000}
        n.read_ptr = Mock(side_effect=lambda address: pointers[address])
        data = {(0x2150, 16): struct.pack('<dii', hours, month_index, day),
                (0x2020, 32): struct.pack('<8i', -3, 5, 50, 7, 0, 2, 1, 0)}
        n.read = Mock(side_effect=lambda addr, size: data[addr, size])
        n._write = Mock()
        return n

    def test_reads_current_clock_not_start_or_menu_settings(self):
        n = self.nav()
        self.assertEqual(n.conditions(), {'season': 'winter', 'month': 1, 'day': 18,
                                         'time_hours': 15.5, 'time_hhmm': '15:30',
                                         'weather': dict(temperature_c=-3, wind_speed=5, wind_direction_code=7,
                                                         sky_code=0, precipitation_code=2, long_wait=False)})
        self.assertEqual(n.read.call_args_list, [call(0x2150, 16), call(0x2020, 32)])
        n._write.assert_not_called()
        self.assertIsNone(n._wh)

    def test_standard_seasons(self):
        for index, month, season in ((1, 11, 'autumn'), (3, 1, 'winter'), (5, 3, 'spring')):
            with self.subTest(index=index):
                state = self.nav(month_index=index).conditions()
                self.assertEqual((state['month'], state['season']), (month, season))

    def test_other_dates_keep_calendar_month_without_guessing_season(self):
        for index, month in ((0, 10), (2, 12), (4, 2), (6, 4), (7, 5)):
            with self.subTest(index=index):
                state = self.nav(month_index=index).conditions()
                self.assertEqual(state['month'], month)
                self.assertIsNone(state['season'])

    def test_clock_boundaries_and_fractional_hours(self):
        for hours, clock in ((0, '00:00'), (7.3, '07:18'), (12.1, '12:06'),
                             (23.999, '23:59'), (24, '00:00')):
            with self.subTest(hours=hours):
                state = self.nav(hours=hours).conditions()
                self.assertEqual(state['time_hhmm'], clock)
                self.assertEqual(state['time_hours'], hours % 24)

    def test_invalid_date_or_clock_is_rejected(self):
        cases = [{'hours': h} for h in (-1, 24.01, float('nan'), float('inf'))]
        cases += [{'month_index': -1}, {'month_index': 8}, {'day': 0}, {'day': 31}]
        for case in cases:
            n = self.nav(**case)
            with self.subTest(case=case), self.assertRaisesRegex(RuntimeError, 'invalid game'):
                n.conditions()
            n._write.assert_not_called()

    def test_unavailable_player(self):
        n = self.nav(); n.revalidate.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'player unavailable'):
            n.conditions()
        n.read_ptr.assert_not_called()

    def test_absent_or_foreign_match_is_rejected(self):
        for address, value in ((0x152C, 0), (0x1528, 0), (0x7C8488, 0x4000),
                               (0x29C4, 0x4000)):
            n = self.nav(); original = n.read_ptr.side_effect
            n.read_ptr.side_effect = lambda a: value if a == address else original(a)
            with self.subTest(address=address), self.assertRaisesRegex(RuntimeError, 'match unavailable'):
                n.conditions()
            n.read.assert_not_called()

    def test_restart_during_read_is_rejected(self):
        for target in ('player', 0x152C, 0x1528, 0x7C8488, 0x29C4):
            n = self.nav(); original = n.read_ptr.side_effect; read_done = False
            def snapshot(address, size):
                nonlocal read_done
                read_done = True
                if target == 'player': n.human = 0x9000
                return struct.pack('<dii', 15.5, 3, 18) if size == 16 else bytes(size)
            n.read.side_effect = snapshot
            n.read_ptr.side_effect = lambda a: 0x4000 if read_done and a == target else original(a)
            with self.subTest(target=target), self.assertRaisesRegex(RuntimeError, 'map restarted'):
                n.conditions()
            n._write.assert_not_called()
        n = self.nav(); n.revalidate.side_effect = [True, False]
        with self.assertRaisesRegex(RuntimeError, 'map restarted'):
            n.conditions()

    def test_read_error_is_not_hidden(self):
        n = self.nav(); n.read.side_effect = RuntimeError('read fail')
        with self.assertRaisesRegex(RuntimeError, 'read fail'):
            n.conditions()
        n._write.assert_not_called()


class MemoryTests(unittest.TestCase):
    @patch('pp2.nav.k32.WriteProcessMemory')
    @patch('pp2.nav.k32.OpenProcess')
    @patch('pp2.nav.k32.QueryFullProcessImageNameW')
    def test_incompatible_game_never_opens_write_handle(self, query, open_process, write):
        n = Nav()
        n.h, n.pid, n.base = 10, 42, 0x400000
        n.read = Mock(return_value=bytes(40))
        query.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'cannot identify'):
            n._write(100, 1)
        query.return_value = True
        with self.assertRaisesRegex(RuntimeError, 'cannot read game version'):
            n._write(100, 1)
        with patch('pp2.nav._file_version', return_value=(2, 0, 8, 0)):
            with self.assertRaisesRegex(RuntimeError, 'unsupported game version'):
                n._write(100, 1)
        n.read.assert_not_called()
        with patch('pp2.nav._file_version', return_value=(2, 0, 7, 0)):
            with self.assertRaisesRegex(RuntimeError, 'memory layout'):
                n._write_buffer(100, ctypes.create_string_buffer(b'meri'), 5)
        open_process.assert_not_called()
        write.assert_not_called()

    @patch('pp2.nav.k32.CloseHandle')
    @patch('pp2.nav.k32.OpenProcess', return_value=11)
    @patch('pp2.nav.k32.QueryFullProcessImageNameW', return_value=True)
    @patch('pp2.nav._file_version', side_effect=[(2, 0, 7, 0), (2, 0, 8, 0)])
    def test_verified_handle_is_reused_only_until_close(self, file_version, query, open_process, close):
        def transfer(handle, address, buffer, size, transferred):
            ctypes.cast(transferred, ctypes.POINTER(ctypes.c_size_t)).contents.value = size
            return True

        n = Nav()
        n.h, n.pid, n.base = 10, 42, 0x400000
        n.read = Mock(return_value=struct.pack('<5d', 7.3, 9.2, 12.1, 14.2, 18.3))
        with patch('pp2.nav.k32.WriteProcessMemory', side_effect=transfer) as write:
            n._write(100, 1)
            n._write(101, 0, size=1)
            n.read.assert_called_once_with(0x7405C8, 40)
            n.close()
            n.h, n.pid, n.base = 12, 42, 0x400000
            with self.assertRaisesRegex(RuntimeError, 'unsupported game version'):
                n._write(100, 1)
            self.assertEqual(file_version.call_count, 2)
            self.assertEqual(write.call_count, 2)
            open_process.assert_called_once_with(0x28, False, 42)

    def test_rod_flag_matches_game_comparison(self):
        for flag, substate, clip, expected in ((0, 0, 5, False), (1, 0, 5, True),
                                               (0x3e052c11, 0, 5, False), (0, 1, 5, True),
                                               (0, 0, 24, True), (0, 0, 6, True)):
            n = Nav(); n.human = 0x1000; n.anim_obj = Mock(return_value=0x2000)
            n.read_i32 = Mock(side_effect=[flag, substate, clip])
            self.assertEqual(n.rod_active(), expected)

    def test_single_byte_write_preserves_adjacent_fields(self):
        def write(handle, address, buffer, size, transferred):
            self.assertEqual(size, 1)
            self.assertEqual(ctypes.string_at(buffer, size), b'\x01')
            ctypes.cast(transferred, ctypes.POINTER(ctypes.c_size_t)).contents.value = size
            return True
        n = Nav(); n._wh = 1
        with patch('pp2.nav.k32.WriteProcessMemory', side_effect=write):
            n._write(0x1000, 1, size=1)

    @patch('pp2.nav.k32.CloseHandle')
    def test_close_releases_both_handles_and_is_repeatable(self, close):
        n = Nav(); n.h = 10; n._wh = 11; n.pid = 12
        n.close(); n.close()
        self.assertEqual(close.call_args_list, [call(11), call(10)])
        self.assertIsNone(n.pid)
        self.assertIsNone(n.h)
        self.assertIsNone(n._wh)

    def test_partial_io_is_rejected(self):
        def partial(handle, address, buffer, size, transferred):
            ctypes.cast(transferred, ctypes.POINTER(ctypes.c_size_t)).contents.value = 2
            return True
        n = Nav(); n.h = n._wh = 1
        with patch('pp2.nav.k32.ReadProcessMemory', side_effect=partial):
            with self.assertRaisesRegex(RuntimeError, 'read fail'):
                n.read(0x1000, 4)
        with patch('pp2.nav.k32.WriteProcessMemory', side_effect=partial):
            with self.assertRaisesRegex(RuntimeError, 'write fail'):
                n._write(0x1000, 5)


if __name__ == '__main__':
    unittest.main()
