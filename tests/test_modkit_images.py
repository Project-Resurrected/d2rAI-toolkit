"""Tests for modkit/images.py (run: python -m unittest discover tests). The digests are of the results of the plain
per-pixel loops these functions replaced (#722): the output must stay byte-identical."""
from __future__ import annotations

import hashlib
import random
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modkit import hd, images  # noqa: E402

W, H = 23, 14


def png(rnd: random.Random, ctype: int, rows: int = H, colours: int = 256, spare: int = 0) -> bytes:
    """Random filtered bytes, the five filters in turn: any bytes are a valid filtered row."""
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    stride = W * {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    raw = b"".join(bytes([y % 5]) + rnd.randbytes(stride) for y in range(rows))
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, ctype, 0, 0, 0))
    if ctype == 3:
        out += chunk(b"PLTE", rnd.randbytes(colours * 3 - spare)) + chunk(b"tRNS", rnd.randbytes(90))
    return out + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def picture(rnd: random.Random, w: int, h: int) -> images.Image:
    return w, h, b"".join(rnd.randbytes(3) + bytes([rnd.choice((0, 0, 255, 255, 7, 130))]) for _ in range(w * h))


def digest(*results: images.Image) -> str:
    return hashlib.sha256(b"".join(struct.pack("<2I", w, h) + rgba for w, h, rgba in results)).hexdigest()[:16]


class ImagesTests(unittest.TestCase):
    def read(self, data: bytes) -> images.Image:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "x.png")
            p.write_bytes(data)
            return images.read_png(p)

    def test_read_png_every_filter_and_colour_type(self) -> None:
        rnd = random.Random(1)
        self.assertEqual({c: digest(self.read(png(rnd, c))) for c in (0, 2, 3, 4, 6)}, READ)

    def test_read_png_refuses_damaged_data(self) -> None:
        for bad in (png(random.Random(1), 6, rows=H - 1), png(random.Random(1), 3, colours=10),
                    png(random.Random(1), 3, spare=2)):
            with self.assertRaises(ValueError):
                self.read(bad)

    def test_paste_clips_and_keeps_what_is_under_transparent_pixels(self) -> None:
        rnd = random.Random(3)
        dst, src = picture(rnd, 30, 20), picture(rnd, W, H)
        self.assertEqual(digest(*(images.paste(dst, src, x, y) for x, y in ((0, 0), (-5, -3), (15, 12), (40, 0)))), PASTE)

    def test_truncated_strip_is_refused(self) -> None:
        w, h, rgba = picture(random.Random(5), W, H)
        with tempfile.TemporaryDirectory() as d:  # an interrupted extraction leaves a file like this in the cache
            p = Path(d, "strip.sprite")
            images.write_sprite(p, (w, h, rgba), lowend=False)
            self.assertEqual(images.read_sprite(p)[0], (w, h, rgba))
            p.write_bytes(p.read_bytes()[:-len(rgba) // 2])
            with self.assertRaisesRegex(ValueError, "strip.sprite"):
                images.read_sprite(p)
        short, whole = (w, h, rgba[:len(rgba) // 2]), images.blank(w, h)
        for dst, src in ((whole, short), (short, whole)):
            with self.assertRaises(ValueError):
                images.paste(dst, src, 0, 0)
        with self.assertRaises(ValueError):
            hd.IconStrip(short, w, 1, None, None).append(whole)

    def test_pressed(self) -> None:
        self.assertEqual(digest(hd.pressed(picture(random.Random(4), W, H))), PRESSED)


READ = {0: "7ae9c97e40f5d0f0", 2: "d3ae1f2fb64df986", 3: "7279b477f239ceb9", 4: "edce5d2cf4dbc684", 6: "a83afdfcbb0d32ef"}
PASTE, PRESSED = "0b10c4e5ec7f19ce", "b55016c46d7432bc"

if __name__ == "__main__":
    unittest.main()
