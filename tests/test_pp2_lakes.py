import contextlib
import io
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from pp2.lakes import HDR, current_lake, deep_spots, depth_of, dropoffs, main, pcx_pixels, sections


class DepthMapTests(unittest.TestCase):
    def test_all_byte_flags(self):
        for v in range(256):
            with self.subTest(v=v):
                self.assertEqual(depth_of(v), None if v & 0x10 else v & 15)

    def test_observed_kolmisoppi_points(self):
        # User-confirmed ice at (72.68,304.43)m; forest at the other points.
        self.assertEqual(depth_of(0x24), 4)
        for v in (0x32, 0x34, 0x36):
            self.assertIsNone(depth_of(v))

    def test_deep_spots_exclude_land(self):
        rows = [bytes([0x3f, 0x28, 0x28]), bytes([0x3f, 0x28, 0x28])]
        table = list(range(0, 1700, 100))
        self.assertEqual(deep_spots(rows, 3, 2, table), [(8.0, 6.0, 0.0, 4)])

    def test_dropoffs_exclude_land(self):
        self.assertEqual(dropoffs([bytes([0x3f, 0x20])], 2, 1), [])
        self.assertEqual(dropoffs([bytes([0x20, 0x28])], 2, 1), [((0, 0), 2)])

    def test_zone_center_cannot_point_to_land(self):
        rows = [bytes([0x29, 0x3f, 0x29]), bytes([0x29, 0x3f, 0x29]),
                bytes([0x29, 0x29, 0x29])]
        table = list(range(0, 1700, 100))
        depth, x, y, count = deep_spots(rows, 3, 3, table)[0]
        self.assertEqual(count, 7)
        self.assertEqual(depth_of(rows[int(y/6)][int(x/6)]), 9)
        self.assertEqual(depth, table[9]/100)


class ParserTests(unittest.TestCase):
    def test_current_lake_requires_unique_full_match_and_stable_session(self):
        nav = Mock(human=1)
        nav.read_ptr.return_value = 100
        header = struct.pack('<Iii', 500, 2, 2)
        pixels = bytes([1, 2, 3, 4])
        table = bytes(68)
        nav.read.side_effect = lambda addr, size: {12: header, 4: pixels, 68: table}[size]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'Lake.ves'
            def lake(data):
                return (HDR + b'<DEPTH_TABLE>' + struct.pack('<I', 68) + table + bytes(4)
                        + b'<DEPTHMAP>' + struct.pack('<I', len(data)) + data + bytes(8))
            path.write_bytes(lake(self.pcx(pixels[::-1])))
            with self.assertRaisesRegex(RuntimeError, 'found 0'):
                current_lake(nav, folder)
            path.write_bytes(lake(self.pcx(pixels)))
            nav.lakes_dir = Path(folder)
            self.assertEqual(current_lake(nav), 'lake')
            self.assertEqual(current_lake(nav, folder), 'lake')
            (Path(folder) / 'copy.ves').write_bytes(path.read_bytes())
            with self.assertRaisesRegex(RuntimeError, 'found 2'):
                current_lake(nav, folder)
            nav.read_ptr.side_effect = [100, 200, 300, 101, 200, 300]
            with self.assertRaisesRegex(RuntimeError, 'restarted'):
                current_lake(nav, folder)

    def pcx(self, data, width=2):
        header = bytearray(128)
        header[:4] = bytes([10, 5, 1, 8])
        struct.pack_into('<4H', header, 4, 0, 0, width-1, 1)
        header[65] = 1
        struct.pack_into('<H', header, 66, 2)
        return bytes(header) + data + b'\x0c' + bytes(768)

    def test_pcx_runs_and_row_padding(self):
        w, h, rows = pcx_pixels(self.pcx(b'\xc2\x24\x21\x22'))
        self.assertEqual((w, h), (2, 2))
        self.assertEqual(rows, [b'\x24\x24', b'\x21\x22'])
        self.assertEqual(pcx_pixels(self.pcx(b'\x24\x00\x28\x00', width=1))[2],
                         [b'\x24', b'\x28'])

    def test_malformed_pcx_is_rejected(self):
        for data in (b'\x24', b'\xc1', b'\xc0\x24', b'\xc5\x24'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                pcx_pixels(self.pcx(data))
        with self.assertRaises(ValueError):
            pcx_pixels(b'not a PCX')

    def test_sections_validate_header_and_lengths(self):
        valid = HDR + b'<TEST>' + struct.pack('<I', 3) + b'abc' + bytes(8)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'test.ves'
            path.write_bytes(valid)
            self.assertEqual(sections(path), {'<TEST>': b'abc'})
            for invalid in (b'bad header', HDR + b'<TEST',
                            HDR + b'<TEST>' + struct.pack('<I', 100) + bytes(8)):
                path.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    sections(path)

    def test_report_errors_return_failure_status(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory)/"bad.ves").write_bytes(b"invalid lake")
            output = io.StringIO()
            with patch("pp2.lakes.sys.argv", ["pp2.lakes.py", directory]), \
                 contextlib.redirect_stdout(output):
                self.assertEqual(main(), 1)
            self.assertIn("bad.ves: ERROR", output.getvalue())


if __name__ == "__main__":
    unittest.main()
