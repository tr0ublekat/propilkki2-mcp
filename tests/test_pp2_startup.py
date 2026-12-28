import struct
import unittest
from unittest.mock import Mock, patch

from pp2 import startup


class StartupTests(unittest.TestCase):
    @patch('pp2.startup.Nav')
    def test_bad_settings_never_attach(self, nav):
        for args in [('../meri', 'spring', 'day', 10), ('meri', 'summer', 'day', 10),
                     ('meri', 'spring', 'night', 10), ('meri', 'winter', 'day', 11)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                startup.start_match(*args)
        nav.assert_not_called()

    def test_no_writes_in_active_or_network_game(self):
        for address in (0x7C849C, 0x7C8488, 0x7C848C, 0x7C84AC, 0x7C84B8):
            nav = Mock(base=0x400000)
            nav.read_ptr.side_effect = lambda a: int(a == address)
            nav.read.side_effect = lambda a, size: int(a == address).to_bytes(size, 'little')
            with self.subTest(address=address), self.assertRaises(RuntimeError):
                startup._select(nav, 'meri', 'winter', 'day', 15)
            nav._write.assert_not_called()
            nav._write_buffer.assert_not_called()

    def test_catalog_requires_available_single_game_entry(self):
        nav = Mock()
        nav.read_i32.return_value = 1
        nav.read_ptr.return_value = 100
        entry = b'Meri.ves'.ljust(100, b'\0') + b'Meri'.ljust(100, b'\0')
        nav.read.return_value = entry + b'\1\0'
        with self.assertRaisesRegex(ValueError, 'not offered'):
            startup._lake_name(nav, 0, 'meri')
        nav.read.return_value = entry + b'\1\1'
        self.assertEqual(startup._lake_name(nav, 0, 'meri'), b'Meri')

    @patch('pp2.startup._check_local')
    @patch('pp2.startup.current_lake', return_value='meri')
    @patch('pp2.startup.catch_totals', return_value={'count': 0})
    @patch('pp2.startup.match_state')
    def test_confirm_checks_actual_clock_and_lake(self, clock, bag, lake, local):
        nav = Mock(human=1000, pid=42)
        nav.read_ptr.return_value = 2000
        nav.conditions.return_value = {'season': 'winter'}
        nav.pos.return_value = (10, 20)
        for minutes, start in ((15, 9.2), (120, 7.3)):
            clock.return_value = dict(remaining_s=minutes * 60 - 1, start_cm=[10, 20])
            nav.read_i32.side_effect = {2000 + 0x54: 1, 2000 + 0x58: minutes * 60,
                                        1000 + 0x4C0: -1}.__getitem__
            nav.read.return_value = struct.pack('<d', start)
            result = startup._confirm(nav, 'meri', 'winter', 'morning', minutes)
            self.assertEqual(result['session'], '42:1000:2000')
            for name, period in [('meri', 'day'), ('kivijoki', 'morning')]:
                with self.assertRaisesRegex(RuntimeError, 'unexpected round'):
                    startup._confirm(nav, name, 'winter', period, minutes)
