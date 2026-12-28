import importlib.util
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec('mcp'), 'optional MCP SDK unavailable')
class LocalToolsTests(unittest.TestCase):
    def setUp(self):
        from pp2 import mcp_server
        self.tools = mcp_server
        self.nav = self.enterContext(patch('pp2.mcp_server.Nav')).return_value.__enter__.return_value
        self.nav.pid, self.nav.human, self.nav.base = 42, 1000, 4000
        self.nav.read_ptr.return_value = 123
        self.nav.read.return_value = bytes(8)
        self.nav.read_i32.return_value = 7
        self.session = '42:1000:123'

    def test_startup_respects_game_lock(self):
        with self.tools._operation(), patch('pp2.mcp_server.startup') as api:
            with self.assertRaisesRegex(RuntimeError, 'running'):
                self.tools.start_match('meri', 'winter', 'day', 15)
            self.assertFalse(api.mock_calls)

    def test_server_has_no_strategy_tools(self):
        import asyncio
        names = {tool.name for tool in asyncio.run(self.tools.mcp.list_tools())}
        self.assertTrue({'start_match', 'get_state', 'fish', 'equip'} <= names)
        self.assertTrue(names.isdisjoint({'plan', 'compete', 'launch_game'}))

    def test_stale_session_lan_wrong_hole_and_busy_controller_do_not_fish(self):
        with patch('pp2.mcp_server.fish_hole') as run:
            with self.assertRaisesRegex(RuntimeError, 'session changed'):
                self.tools.fish('old', 7)
            with self.assertRaisesRegex(RuntimeError, 'wrong hole'):
                self.tools.fish(self.session, 6)
            with self.tools._game():
                with self.assertRaisesRegex(RuntimeError, 'running'):
                    self.tools.fish(self.session, 7)
            self.nav.read.return_value = bytes([1]) + bytes(7)
            with self.assertRaisesRegex(RuntimeError, 'local games'):
                self.tools.fish(self.session, 7)
            run.assert_not_called()

    def test_no_drill_without_confirmation_and_no_unbounded_batch(self):
        with self.assertRaises(ValueError):
            self.tools.drill_here(self.session, False)
        with self.assertRaises(ValueError):
            self.tools.fish(self.session, 7, attempts=11)
        self.nav.read_ptr.assert_not_called()

    def test_relocation_requires_explicit_drill_request(self):
        with patch('pp2.mcp_server.move_from_hole') as move:
            self.tools.relocate(self.session, 7, 30, 40)
            move.assert_called_once_with(self.nav, 7, 30, 40, drill_after=False)

    def test_valid_session_passes_limits_to_fishing(self):
        with patch('pp2.mcp_server.fish_hole', return_value={'added_count': 1}) as run:
            self.assertEqual(self.tools.fish(self.session, 7, 3, 70, 45), {'added_count': 1})
            run.assert_called_once_with(self.nav, 3, min_score=70, bite_timeout_s=45, depth_cm=None, jig=False)
