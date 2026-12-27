"""game_ctl cursor probe: a synthetic 1920x1080 inventory (dark cells 19, grid lines 60, as measured in game)."""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "testing"))

import game_ctl  # noqa: E402
import testing_config  # noqa: E402
from game_ctl import Image  # noqa: E402

W, H = 1920, 1080
L, T, R, B = Image(W, H, bytes(3 * W * H)).box(*game_ctl.GRID_FULL)
CW, CH = (R - L) / 10, (B - T) / 8


def inventory(items=(), ghost=None, open_=True, W=W, H=H, row_height=1):
    """items: (col,row,cols,rows) filled with item art; ghost: same shape, drawn as the green placement preview.
    W, H: the window; row_height: how many measured rows one drawn row covers (another mod's grid)."""
    L, T, R, B = Image(W, H, bytes(3 * W * H)).box(*game_ctl.GRID_FULL)
    CW, CH = (R - L) / 10, (B - T) / 8
    px = bytearray(bytes((30, 40, 30)) * (W * H))  # the world behind
    if open_:
        for y in range(T, B):
            for x in range(L, R):
                line = int((x - L) % CW) < 2 or int((y - T) % (CH * row_height)) < 2
                px[(y * W + x) * 3:(y * W + x) * 3 + 3] = bytes((60,) * 3 if line else (19,) * 3)

    def fill(c, r, cols, rows, rgb):
        for y in range(int(T + r * CH) + 3, int(T + (r + rows) * CH)):
            for x in range(int(L + c * CW) + 3, int(L + (c + cols) * CW)):
                px[(y * W + x) * 3:(y * W + x) * 3 + 3] = bytes(rgb)
    for it in items:
        fill(*it, (200, 160, 60))
    if ghost:
        fill(*ghost, (17, 48, 15))
    return Image(W, H, bytes(px))


class Probe(unittest.TestCase):
    def test_free_block_found_in_open_inventory(self):
        self.assertIsNotNone(game_ctl.empty_block(inventory(items=[(0, 0, 3, 3)])))

    def test_closed_inventory_has_no_block(self):
        self.assertIsNone(game_ctl.empty_block(inventory(open_=False)))

    def test_full_inventory_has_no_block(self):
        self.assertIsNone(game_ctl.empty_block(inventory(items=[(c, 0, 1, 8) for c in range(0, 10, 1)])))

    def test_default_slot_window_is_supported(self):
        w, h = testing_config.DEFAULTS["game"]["client_size"]
        self.assertIsNotNone(game_ctl.empty_block(inventory(items=[(0, 0, 3, 3)], W=w, H=h)))

    def test_no_block_in_a_window_of_another_shape(self):
        """The panel sits elsewhere there, so cells that happen to match prove nothing, and the reason names the window."""
        img = inventory(W=1280, H=540)
        self.assertIsNone(game_ctl.empty_block(img))
        self.assertIn("1280 x 540", game_ctl.no_block_reason(img))
        self.assertIn("1280 x 540", game_ctl.cursor_report(img))

    def test_no_block_in_a_grid_with_other_rows(self):
        """Cells twice as high: a 2 x 4 item would not fit, so its missing preview would not prove an empty cursor."""
        img = inventory(row_height=2)
        self.assertIsNone(game_ctl.empty_block(img))
        self.assertIn("closed or full", game_ctl.no_block_reason(img))

    def test_empty_cursor_shows_no_ghost(self):
        self.assertFalse(game_ctl.probe_cursor(inventory(items=[(0, 0, 2, 4)])))

    def test_held_item_shows_green_ghost_on_the_probe_block(self):
        img = inventory(items=[(0, 0, 2, 4)])
        fx, fy = game_ctl.empty_block(img)
        c, r = int(fx * W - L) / CW - 1, int(fy * H - T) / CH - 2
        held = inventory(items=[(0, 0, 2, 4)], ghost=(int(c), int(r), 2, 4))
        self.assertTrue(game_ctl.probe_cursor(held))

    def test_shot_line_never_claims_empty(self):
        self.assertNotIn("empty", game_ctl.cursor_report(inventory()))
        self.assertIn("possibly held", game_ctl.cursor_report(inventory(ghost=(5, 3, 2, 4))))

    def test_gold_item_art_is_not_green(self):
        self.assertFalse(game_ctl.probe_cursor(inventory(items=[(2, 2, 2, 4)])))

    def cursor_command(self, *shots):
        """What `game_ctl cursor` prints for these screenshots, and the game double it ran on."""
        g, out = mock.Mock(**{"screenshot.side_effect": shots}), io.StringIO()
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(out), \
                mock.patch.object(game_ctl, "run_screens_dir", return_value=folder):
            game_ctl._run(g, mock.Mock(cmd="cursor", args=[]))
        return out.getvalue(), g

    def test_command_leaves_the_cursor_alone_when_it_cannot_tell(self):
        for shot in (inventory(W=1280, H=540), inventory(open_=False)):
            out, g = self.cursor_command(shot)
            self.assertIn(f"cursor: unknown ({game_ctl.no_block_reason(shot)})", out)
            g.click.assert_not_called()

    def test_command_parks_on_the_free_block_and_reads_the_second_shot(self):
        for ghost, line in ((None, "cursor: empty"), ((8, 4, 2, 4), "cursor: ITEM HELD")):
            out, g = self.cursor_command(inventory(), inventory(ghost=ghost))
            self.assertIn(line, out)
            g.click.assert_called_once_with(*game_ctl.empty_block(inventory()), move_only=True)


if __name__ == "__main__":
    unittest.main()
