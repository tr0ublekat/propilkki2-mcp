import struct
import unittest
from unittest.mock import Mock

from pp2.equipment import CATALOG, _stock, equipment_state


def encode_stock(value):
    return ((value + 0x39DF) & 0xFFFFFFFF) ^ 0xFEEF


class EquipmentTests(unittest.TestCase):
    def nav(self):
        n = Mock(); n.human = 0x1000; n._wh = None
        n.revalidate.return_value = True
        n.read_ptr.return_value = 0x2000
        n.memory = {0x2000: bytearray(0x168)}
        header = n.memory[0x2000]
        def pointer(offset, address):
            struct.pack_into('<I', header, offset, address)
        for slot in range(11):
            p = 0x200000 + slot * 0x100
            pointer(0x100 + slot * 4, p)
            kind = (0, 0, 0, 0, 1, 2, 3, 3, 3, 4, -1)[slot]
            remaining = 38 if slot == 0 else 15 if slot == 5 else 1
            initial = 40 if slot == 0 else 16 if slot == 5 else 1
            n.memory[p] = bytearray(struct.pack('<4i2I', kind, 0, slot, -1,
                                                encode_stock(remaining), encode_stock(initial)))
        for slot in (0, 16, 35, 40, 48):
            p = 0x100000 + slot * 0x1000
            pointer(slot * 4, p)
            raw = n.memory[p] = bytearray(0x2A0)
            struct.pack_into('<3iB', raw, 8, slot, slot // 16, slot % 16, slot != 48)
            struct.pack_into('<5i', raw, 0x238, 1, 1, 0, 0, 0)
            bait_slot = 5 if slot == 35 else 10 if slot == 16 else 0
            struct.pack_into('<Ii', raw, 0x28C, 0x200000 + bait_slot * 0x100,
                             0 if slot == 16 else 5)
        for slot, lure in enumerate((40, 0, 35, 16)):
            p = 0x300000 + slot * 0x100
            pointer(0x13C + slot * 4, p)
            n.memory[p] = bytearray(struct.pack('<4iI', (7, 4, 5, 6)[slot], (slot+1)*10,
                                                1, slot, 0x100000 + lure * 0x1000))
        for slot in range(2):
            p = 0x400000 + slot * 0x100
            pointer(0x15C + slot * 4, p)
            n.memory[p] = bytearray(struct.pack('<4i', 1, slot, 2, slot))
        struct.pack_into('<i', header, 0x158, 1)
        struct.pack_into('<i', header, 0x164, 0)
        def read(address, size):
            for start, raw in n.memory.items():
                if start <= address and address + size <= start + len(raw):
                    return bytes(raw[address-start:address-start+size])
            raise RuntimeError('read fail')
        n.read.side_effect = read
        return n

    def test_selected_tackle_and_stock_are_read_without_writes(self):
        n = self.nav(); state = equipment_state(n); current = state['current']
        self.assertEqual(current['rod']['guide_number'], 2)
        self.assertEqual(current['lure']['id'], 0)
        self.assertEqual(current['lure']['name_en'], 'Vertical, copper')
        self.assertEqual(current['bait']['key'], 'red_maggot')
        self.assertEqual(current['bait']['stock_remaining'], 38)
        self.assertEqual(current['bait']['initial_stock'], 40)
        self.assertEqual(current['bait']['condition_raw'], 5)
        self.assertTrue(current['bait']['on_hook_active'])
        self.assertEqual(current['drill']['diameter_inches'], 4)
        self.assertEqual(current['drill']['calibration_seconds'], 2)
        self.assertEqual(len(state['rods']), 4)
        self.assertEqual(len(state['baits']), 10)
        self.assertEqual(sum(l['available'] for l in state['lures']), 4)
        n._write.assert_not_called()
        self.assertIsNone(n._wh)

    def test_stock_encoding_and_invalid_signed_values(self):
        for count in (0, 1, 38, 500, 0x7FFFFFFF):
            self.assertEqual(_stock(encode_stock(count)), count)
        with self.assertRaisesRegex(RuntimeError, 'invalid bait stock'):
            _stock(encode_stock(-1))

    def test_no_bait_sentinel_is_not_reported_as_stock(self):
        n = self.nav(); struct.pack_into('<i', n.memory[0x2000], 0x158, 3)
        state = equipment_state(n)
        self.assertIsNone(state['current']['bait'])
        self.assertIsNone(state['current']['lure']['bait_slot'])
        self.assertNotIn(10, [b['slot'] for b in state['baits']])

    def test_empty_mount_and_no_selected_rod_are_valid_states(self):
        n = self.nav(); struct.pack_into('<I', n.memory[0x300100], 0x10, 0)
        state = equipment_state(n)
        self.assertIsNone(state['current']['lure'])
        self.assertIsNone(state['current']['bait'])
        struct.pack_into('<i', n.memory[0x2000], 0x158, -1)
        self.assertIsNone(equipment_state(n)['current']['rod'])

    def test_depleted_bait_does_not_look_fresh(self):
        n = self.nav(); struct.pack_into('<i', n.memory[0x100000], 0x290, 0)
        self.assertFalse(equipment_state(n)['current']['bait']['on_hook_active'])

    def test_unavailable_items_are_not_mistaken_for_available(self):
        n = self.nav()
        n.memory[0x100000][0x14] = 0
        struct.pack_into('<i', n.memory[0x300100], 8, 0)
        struct.pack_into('<i', n.memory[0x400100], 0, 0)
        state = equipment_state(n)
        self.assertFalse(state['current']['lure']['available'])
        self.assertFalse(state['current']['rod']['available'])
        self.assertFalse(state['drills'][1]['available'])

    def test_bad_indices_and_foreign_item_pointers_are_rejected(self):
        for offset, value in ((0x158, -2), (0x158, 7), (0x164, -1), (0x164, 2)):
            n = self.nav(); struct.pack_into('<i', n.memory[0x2000], offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaisesRegex(RuntimeError, 'index'):
                equipment_state(n)
            n._write.assert_not_called()
        n = self.nav(); struct.pack_into('<I', n.memory[0x300100], 0x10, 0xDEADBEEF)
        with self.assertRaisesRegex(RuntimeError, 'rod inventory metadata'):
            equipment_state(n)
        n = self.nav(); struct.pack_into('<I', n.memory[0x100000], 0x28C, 0xDEADBEEF)
        with self.assertRaisesRegex(RuntimeError, 'bait is outside'):
            equipment_state(n)

    def test_metadata_and_negative_stock_are_validated(self):
        for start, offset, value in ((0x200000, 8, 9), (0x100000, 8, 3),
                                     (0x400000, 4, 9), (0x300100, 12, 4)):
            n = self.nav(); struct.pack_into('<i', n.memory[start], offset, value)
            with self.subTest(start=start), self.assertRaisesRegex(RuntimeError, 'metadata mismatch'):
                equipment_state(n)
        n = self.nav(); struct.pack_into('<I', n.memory[0x200000], 16, encode_stock(-1))
        with self.assertRaisesRegex(RuntimeError, 'invalid bait stock'):
            equipment_state(n)

    def test_restart_or_inventory_replacement_aborts_read(self):
        n = self.nav(); n.revalidate.side_effect = [True, False]
        with self.assertRaisesRegex(RuntimeError, 'player/inventory changed'):
            equipment_state(n)
        n = self.nav(); n.read_ptr.side_effect = [0x2000, 0x9000]
        with self.assertRaisesRegex(RuntimeError, 'player/inventory changed'):
            equipment_state(n)
        n._write.assert_not_called()

    def test_selection_or_stock_change_between_snapshots_is_rejected(self):
        for kind in ('selection', 'stock'):
            n = self.nav(); original = n.read.side_effect; snapshots = 0
            def read(address, size):
                nonlocal snapshots
                if address == 0x2000:
                    snapshots += 1
                    if snapshots == 2:
                        if kind == 'selection':
                            struct.pack_into('<i', n.memory[0x2000], 0x158, 2)
                        else:
                            struct.pack_into('<I', n.memory[0x200000], 16, encode_stock(37))
                return original(address, size)
            n.read.side_effect = read
            with self.subTest(kind=kind), self.assertRaisesRegex(RuntimeError, 'equipment changed'):
                equipment_state(n)
            n._write.assert_not_called()

    def test_missing_inventory_and_read_errors_are_not_hidden(self):
        n = self.nav(); n.revalidate.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'player unavailable'): equipment_state(n)
        n.read.assert_not_called()
        n = self.nav(); n.read_ptr.return_value = 0
        with self.assertRaisesRegex(RuntimeError, 'inventory unavailable'): equipment_state(n)
        n = self.nav(); n.read.side_effect = RuntimeError('read fail')
        with self.assertRaisesRegex(RuntimeError, 'read fail'): equipment_state(n)

    def test_missing_selected_items_and_duplicate_pointers_are_rejected(self):
        for offset, value, message in ((0x140, 0, 'selected rod'),
                                       (0x15C, 0, 'selected drill'),
                                       (0x100, 0, 'missing bait'),
                                       (4, 0x100000, 'duplicate inventory')):
            n = self.nav(); struct.pack_into('<I', n.memory[0x2000], offset, value)
            with self.subTest(offset=offset), self.assertRaisesRegex(RuntimeError, message):
                equipment_state(n)
        n = self.nav(); n.revalidate.side_effect = [True, True, False]
        with self.assertRaisesRegex(RuntimeError, 'player/inventory changed'):
            equipment_state(n)

    def test_repeated_calls_read_fresh_counts_and_do_not_mutate_catalogue(self):
        n = self.nav(); first = equipment_state(n)
        first['current']['rod']['name_en'] = 'changed'
        struct.pack_into('<I', n.memory[0x200000], 16, encode_stock(37))
        second = equipment_state(n)
        self.assertEqual(second['current']['bait']['stock_remaining'], 37)
        self.assertEqual(second['current']['rod']['name_en'], 'Standard rod (2)')
        n._write.assert_not_called()

if __name__ == '__main__':
    unittest.main()
