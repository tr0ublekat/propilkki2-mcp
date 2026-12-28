import copy
import struct
import unittest

from tests import test_pp2_equipment as fixtures
from pp2.equipment import equipment_state, resolve_tackle, select_stowed_rod


PROPOSAL = {'rod_guide_number': 3, 'lure_name_fi': 'Punainen lusikka',
            'bait': 'shrimp', 'drill_inches': 6}


class TackleCheckTests(unittest.TestCase):
    def equipment(self):
        n = fixtures.EquipmentTests().nav()
        struct.pack_into('<5i', n.memory[0x123000], 0x238, 0, 0, 1, 1, 0)
        return equipment_state(n)

    def test_resolves_native_ids_without_changing_snapshot(self):
        state = self.equipment(); old = copy.deepcopy(state)
        result = resolve_tackle(PROPOSAL, state)
        self.assertTrue(result['inventory_ok'])
        self.assertEqual(result['resolved'], {'rod_slot': 2, 'lure_id': 35,
                                              'bait_slot': 5, 'drill_slot': 1})
        self.assertEqual(set(result['changes']), {'rod', 'lure', 'drill'})
        self.assertFalse(result['automatic_execution'])
        self.assertEqual(state, old)

    def test_unavailable_parts_and_incompatible_bait_are_reported(self):
        for kind, field, value in (('rods', 'guide_number', 3), ('lures', 'id', 35),
                                    ('drills', 'diameter_inches', 6)):
            state = self.equipment()
            next(i for i in state[kind] if i[field] == value)['available'] = False
            with self.subTest(kind=kind):
                self.assertFalse(resolve_tackle(PROPOSAL, state)['inventory_ok'])
        state = self.equipment()
        next(l for l in state['lures'] if l['id'] == 35)['compatible_bait_groups'] = ['maggot']
        self.assertIn('bait group incompatible with lure', resolve_tackle(PROPOSAL, state)['issues'])

    def test_mounted_bait_can_be_reused_but_empty_stock_is_not_invented(self):
        state = self.equipment(); state['baits'][5]['stock_remaining'] = 0
        self.assertTrue(resolve_tackle(PROPOSAL, state)['inventory_ok'])
        next(l for l in state['lures'] if l['id'] == 35)['bait_condition_raw'] = 0
        self.assertFalse(resolve_tackle(PROPOSAL, state)['inventory_ok'])

    def test_bait_action_depends_on_target_lure_not_current_rod(self):
        state = self.equipment()
        state['current']['bait'] = dict(state['baits'][5], on_hook_active=True)
        target = next(l for l in state['lures'] if l['id'] == 35)
        target['bait_slot'] = None
        target['bait_condition_raw'] = 0
        result = resolve_tackle(PROPOSAL, state)
        self.assertIn('bait', result['changes'])
        target['bait_slot'] = 5
        target['bait_condition_raw'] = 5
        state['current']['bait'] = None
        self.assertNotIn('bait', resolve_tackle(PROPOSAL, state)['changes'])

    def test_generic_maggot_and_no_bait_resolve_without_guessing_keys(self):
        state = self.equipment()
        proposal = dict(PROPOSAL, lure_name_fi='Kuparipysty', bait='maggot')
        self.assertEqual(resolve_tackle(proposal, state)['resolved']['bait_slot'], 0)
        proposal = dict(PROPOSAL, lure_name_fi='Ahven tasapaino', bait=None)
        self.assertEqual(resolve_tackle(proposal, state)['resolved']['bait_slot'], 10)
        self.assertTrue(resolve_tackle(proposal, state)['inventory_ok'])

    def test_bad_requests_do_not_become_no_bait_or_default_equipment(self):
        for updates in ({'rod_guide_number': True}, {'rod_guide_number': 0},
                        {'drill_inches': 5}, {'lure_name_fi': None}, {'bait': []}, {'bait': 'typo'}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                resolve_tackle(dict(PROPOSAL, **updates), self.equipment())
        with self.assertRaises(ValueError): resolve_tackle({}, self.equipment())
        with self.assertRaises(ValueError): resolve_tackle(PROPOSAL, {})


class DisabledStowedRodTests(unittest.TestCase):
    def test_unverified_selection_never_reads_or_writes(self):
        from unittest.mock import Mock
        nav = Mock()
        for number in (1, 2, 3, 4):
            with self.assertRaisesRegex(RuntimeError, 'selection disabled'):
                select_stowed_rod(nav, number)
        self.assertEqual(nav.mock_calls, [])

    def test_invalid_numbers_are_still_rejected_without_side_effects(self):
        from unittest.mock import Mock
        nav = Mock()
        for number in (True, 0, 5, '3'):
            with self.assertRaises(ValueError):
                select_stowed_rod(nav, number)
        self.assertEqual(nav.mock_calls, [])


if __name__ == '__main__':
    unittest.main()
