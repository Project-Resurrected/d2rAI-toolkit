"""Tests for shared/classic_import/mpq.py (run: python -m unittest discover tests). No game files needed."""
from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared.classic_import import mpq  # noqa: E402


class MpqTests(unittest.TestCase):
    def test_table_keys(self):
        # the well-known keys every MPQ reader uses for its hash and block tables
        self.assertEqual(mpq.hash_string("(hash table)", 3), 0xC3AF3770)
        self.assertEqual(mpq.hash_string("(block table)", 3), 0xEC83B3A3)

    def test_explode(self):
        # the test vector from zlib's contrib/blast
        self.assertEqual(mpq.explode(bytes.fromhex("00048224258f807f")), b"AIAIAIAIAIAIA")

    def test_explode_copies_and_coded_literals(self):
        # raw and coded literals, copies near and far, overlapping ones and the longest; lengths and digests as the
        # bit-by-bit decoder gave them
        for stream, length, digest in (
                ("000488a4092386cddb761f223e0124dd00fc030cf0973485fbbc04fc03",
                 869, "5981e8a894dafee4"),
                ("010642cb619afa761f88f8104072079200002011e01f95d4faf242c03f",
                 869, "5981e8a894dafee4"),
        ):
            data = bytes.fromhex(stream)
            out = mpq.explode(data)
            self.assertEqual((len(out), hashlib.sha256(out).hexdigest()[:16]), (length, digest))
            for n in range(len(data) - 1):  # cut short anywhere before the end marker's last byte
                with self.assertRaises(ValueError):
                    mpq.explode(data[:n])

    def test_explode_refuses_a_copy_from_before_the_start(self):
        with self.assertRaises(ValueError):
            mpq.explode(bytes.fromhex("000401") + bytes(8))


if __name__ == "__main__":
    unittest.main()
