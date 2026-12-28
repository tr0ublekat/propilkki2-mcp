import struct
import unittest
from unittest.mock import Mock, patch

from pp2.match import match_state, _inside
from pp2.nav import Nav
from pp2.relocate import return_to_start


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.nav = n = Mock(spec=Nav)
        n.human = 0x1000
        n.base = 0
        n.revalidate.return_value = True
        n.pos.return_value = (53396, 61807)
        n.read_ptr.side_effect = {0x152C: 0x2000, 0x1528: 0x3000, 0x3C8488: 0x2000,
                                  0x29C4: 0x3000, 0x2BA68: 100, 112: 200, 208: 220,
                                  224: 300, 0x18168: 400, 400: 500}.__getitem__
        self.values = {0x2144: 0, 0x2064: 340412, 100: 1, 0x14C0: 7}
        n.read_i32.side_effect = self.values.__getitem__
        self.data = {300: struct.pack('<4i3B', 37063, 39625, 55297, 54552, 0, 0, 0),
                     0x1318: struct.pack('<ii', 47339, 47164), 0x10A4: b'\0',
                     500 + 0x500: struct.pack('<Iii', 10000, 140, 140),
                     20998: b'55', 21138: b'55', 0x3C84B8: bytes(8)}
        n.read.side_effect = lambda addr, size: self.data[addr]

    def test_centiseconds_distance_and_return_reserve(self):
        s = match_state(self.nav)
        self.assertEqual(s['remaining_s'], 3404.12)
        self.assertTrue(s['start_verified'])
        self.assertFalse(s['in_weigh_in_area'])
        self.assertEqual(s['return_walk_s'], 30)
        self.assertEqual(s['return_reserve_s'], 55)
        self.values[0x2064] = 5501
        self.assertFalse(match_state(self.nav)['return_due'])
        self.values[0x2064] = 5500
        self.assertTrue(match_state(self.nav)['return_due'])
        self.nav._write.assert_not_called()

    def test_return_checks_arrival_without_claiming_scoring(self):
        def arrive(*args, **kw):
            self.values[0x14C0] = -1
            self.nav.pos.return_value = (47339, 47164)
        with patch('pp2.relocate._move', side_effect=arrive) as move:
            result = return_to_start(self.nav, 7)
        move.assert_called_once_with(self.nav, 7, 473.39, 471.64, drill_after=False, returning=True)
        self.assertTrue(result['in_weigh_in_area'])
        self.assertFalse(result['return_marked'])

    def test_mixed_shore_water_or_wrong_zone_blocks_return(self):
        for cell in (b'5%', b'%%'):
            self.data[20998] = self.data[21138] = cell
            with self.assertRaisesRegex(RuntimeError, 'verified'):
                return_to_start(self.nav, 7)
        self.values[0x2144] = 1
        self.assertIsNone(match_state(self.nav)['in_weigh_in_area'])
        self.nav._write.assert_not_called()

    def test_ellipse_excludes_corner(self):
        zone = (0, 0, 100, 200, 1, 1)
        self.assertTrue(_inside(self.nav, 0, zone, (50, 100)))
        self.assertFalse(_inside(self.nav, 0, zone, (5, 5)))
