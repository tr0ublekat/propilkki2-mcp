import struct
import unittest
from unittest.mock import Mock, call, patch

from pp2.lakes import nearby_holes
from pp2.nav import Nav
from pp2.relocate import relocate


class HoleListTests(unittest.TestCase):
    def test_radius_includes_free_and_reserved_but_not_inactive_holes(self):
        nav = Mock(spec=Nav)
        nav.read_i32.side_effect = {0x15178: 2, 100: 4}.__getitem__
        nav.read_ptr.side_effect = {0x240C0: 200, 0x240C8: 300, 204: 100, 112: 400,
                                    408: 420, 428: 440, 448: 460, 468: 480,
                                    424: 500, 444: 520, 464: 540, 484: 560}.__getitem__
        records = {300: bytes(28) + struct.pack('<4i12x', 1000, 2000, 1000, 2000)}
        for index, (distance, status, reserved) in enumerate([(300, 0, 0), (200, 0, 1),
                                                              (301, 0, 1), (50, 1, 0)]):
            records[500 + 20 * index] = struct.pack('<5i', 1500 + distance, 1500, 0, status, reserved)
        nav.read.side_effect = lambda addr, size: records[addr]
        self.assertEqual(nearby_holes(nav, 0, 1500, 1500), {65536: False, 65537: True})
        nav._write.assert_not_called()


class RelocationTests(unittest.TestCase):
    def setUp(self):
        self.nav = n = Mock(spec=Nav)
        n.base = 0
        n.human = 0x1000
        n.revalidate.return_value = True
        n.anim_obj.return_value = 0x2000
        n.pos.return_value = (1000, 2000)
        n.target.return_value = (3000, 4000)
        n.read.side_effect = lambda addr, size: bytes(size)
        self.mem = {0x1528: 0x3000, 0x3C84A8: 0x4000, 0x41BC: 0x1000, 0x3BC7B8: 0x5000,
                    0x5000: -1, 0x14C0: 7, 0x43B8: 30, 0x43C0: 30, 0x4414: 0, 0x4184: 0,
                    0x1438: 0, 0x14D4: 0, 0x163C: 0, 0x21AC: 24, 0x21B0: -1,
                    0x3C6904: 21, 0x3C6908: 21, 0x3C690C: 1}
        n.read_ptr.side_effect = n.read_i32.side_effect = self.mem.__getitem__
        self.ice = self.enterContext(patch('pp2.relocate._check_ice'))
        self.holes = self.enterContext(patch('pp2.relocate.nearby_holes'))
        self.holes.side_effect = [{7: True}, {7: False}, {8: True}]
        self.drill = self.enterContext(patch('pp2.relocate.drill'))

        def write(addr, value):
            if addr == 0x3C6904:
                self.mem[0x3C6904] = self.mem[0x3C6908] = 20
            elif addr == 0x21B0:
                self.mem[0x21AC] = 40
            elif addr == 0x14D4:
                self.mem[0x14C0] = -1

        def walk(*args, **kwargs):
            n.pos.return_value = (3000, 4000)
            return True

        def drill(nav):
            self.mem.update({0x14C0: 8, 0x3C6904: 21, 0x3C6908: 21})
            return 8

        n._write.side_effect = write
        n.walk_to_mem.side_effect = walk
        self.drill.side_effect = drill

    def test_from_fresh_hole_releases_before_drilling(self):
        result = relocate(self.nav, 7, 30, 40, drill_after=True)
        self.assertEqual(result['hole_id'], 8)
        self.assertEqual(self.nav._write.call_args_list, [call(0x3C6904, 20), call(0x21B0, 39),
                         call(0x14D8, 3000), call(0x14DC, 4000), call(0x14E0, 0), call(0x14D4, 2)])
        self.drill.assert_called_once_with(self.nav)

    def test_from_stowed_clip_can_move_without_drilling(self):
        self.mem[0x21AC] = 40
        self.assertEqual(relocate(self.nav, 7, 30, 40)['hole_id'], -1)
        self.assertNotIn(call(0x21B0, 39), self.nav._write.call_args_list)
        self.drill.assert_not_called()

    def test_wrong_hole_underwater_or_blocked_target_does_not_depart(self):
        with self.assertRaises(RuntimeError):
            relocate(self.nav, 8, 30, 40)
        self.mem[0x4414] = 50
        with self.assertRaisesRegex(RuntimeError, 'retrieve'):
            relocate(self.nav, 7, 30, 40)
        self.mem[0x4414] = 0
        self.ice.side_effect = RuntimeError('occupied')
        with self.assertRaisesRegex(RuntimeError, 'occupied'):
            relocate(self.nav, 7, 30, 40, drill_after=True)
        self.nav._write.assert_not_called()
        self.drill.assert_not_called()

    def test_missing_release_stops_walk_and_does_not_drill(self):
        self.holes.side_effect = [{7: True}, {7: True}]
        with self.assertRaisesRegex(RuntimeError, 'release'):
            relocate(self.nav, 7, 30, 40, drill_after=True)
        self.nav.stop_walk.assert_called_once()
        self.drill.assert_not_called()

    def test_restart_during_map_transition_stops_before_queueing_walk(self):
        self.nav._write.side_effect = lambda *_: setattr(self.nav, 'human', 0x9000)
        with self.assertRaisesRegex(RuntimeError, 'session changed'):
            relocate(self.nav, 7, 30, 40, drill_after=True)
        self.nav._write.assert_called_once_with(0x3C6904, 20)
        self.drill.assert_not_called()

    def test_failed_walk_does_not_drill(self):
        self.nav.walk_to_mem.side_effect = None
        self.nav.walk_to_mem.return_value = False
        with self.assertRaisesRegex(TimeoutError, 'arrival'):
            relocate(self.nav, 7, 30, 40, drill_after=True)
        self.drill.assert_not_called()
