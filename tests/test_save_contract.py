"""The names of the save tools that other repositories call. A rename, a changed signature or a changed result shape
breaks them, so edit this test only on purpose and name the change in the pull request."""
import inspect
import random
import struct
import tempfile
import unittest
from pathlib import Path

from modkit import char_sheet, save_fixture, saves
from modkit import save_items as si

SIGNATURES = {
    si: ("Tables(excel)", "Sections(t, data, name='save')", "decode_item(t, data, pos=0)", "encode_item(t, it)",
         "encode_tree(t, it)", "item_layout(t, it, f, flag)", "item_types(t, row)", "prop_entries(row, keys)",
         "prop_stats(t, code, par, lo, hi, roll, cls, fx)", "simple_item(t, code, loc, x, rng)",
         "build_item(t, spec, cls, rng, where=None)", "merc_rows(t, type_id)", "merc_level(rows, exp)",
         "read_progress(data)", "write_progress(data, p)",
         "write_character(t, loadout, template, out_dir, rng=None)"),
    char_sheet: ("gem_stats(t, child, parent_row, cls, notes)", "animdata(data)",
                 "sheet(t, data, name='save', anim=None)",
                 "breakpoints(f, speed, value, base, cap=None, minus=0, top=1000)",
                 "frames(f, speed, pct, base, cap=None, minus=0)"),
    saves: ("BitWriter()",),
    save_fixture: ("sidecar(d2s)", "synthetic_template(cls=0, skills=2)", "animdata(recs)"),
}
LOADOUT = {"class": "Tester", "name": "Contract", "level": 3, "items": [
    {"unique": "Testing Cap", "slot": "head", "rolls": {"death-skill": "Fire Blast", "tst-skill-rand-ctc": "Fire Blast"},
     "corrupted": {"sockets": 1}, "sockets": ["Alpha Rune"]}, {"normal": "Small Charm", "at": [0, 0]}]}


class SaveContract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name, text in save_fixture.SHEET_TABLES.items():
            (root / f"{name}.txt").write_bytes(text.encode("latin-1"))
        self.t = si.Tables(root)
        template = root / "Tmpl.d2s"
        template.write_bytes(save_fixture.synthetic_template())
        template.with_suffix(".d2rl").write_bytes(save_fixture.sidecar(template.read_bytes()))
        self.path = si.write_character(self.t, LOADOUT, template, root, random.Random(1))
        self.data = self.path.read_bytes()

    def test_names_and_signatures(self):
        for module, wanted in SIGNATURES.items():
            for want in wanted:
                name = want.split("(")[0]
                sig = inspect.signature(getattr(module, name))
                bare = [p.replace(annotation=p.empty) for p in sig.parameters.values()]
                with self.subTest(f"{module.__name__}.{name}"):
                    self.assertEqual(f"{name}{inspect.Signature(bare)}", want)

    def test_constants(self):
        self.assertEqual((si.SOCKETED, si.ETHEREAL, si.RUNEWORD), (1 << 11, 1 << 22, 1 << 26))
        self.assertEqual([si.SLOTS[n] for n in ("head", "right_hand", "belt")], [1, 4, 8])
        for keys in (si.UNIQUE_KEYS, si.SET_KEYS, si.RUNE_KEYS, si.AFFIX_KEYS):
            self.assertEqual({len(k) for k in keys}, {4})
        self.assertEqual(char_sheet.QUALITY[7], "unique")

    def test_table_results(self):
        t = self.t
        self.assertEqual(si.item_types(t, t.items["tcp"][1]), {"helm", "armo"})
        unique = t.rows("uniqueitems")[0]
        entries = si.prop_entries(unique, si.UNIQUE_KEYS)
        self.assertEqual(entries[0], ("mag%", "", "20", "50"))
        self.assertEqual(si.prop_stats(t, *entries[0], None, 0, {}), [(80, 0, 50)])
        effects = {}
        si.prop_stats(t, "sock", "", "1", "3", 2, 0, effects)
        self.assertEqual(effects, {"sockets": 2})
        rune = si.simple_item(t, "r01", 6, 0, random.Random(1))
        self.assertEqual((rune["code"], rune["location"], rune["x"], rune["children"]), ("r01", 6, 0, []))
        self.assertEqual(char_sheet.gem_stats(t, rune, t.items["tcp"][1], 0, []), [(105, 0, 5)])
        self.assertEqual(char_sheet.gem_stats(t, {"code": "cm1"}, t.items["tcp"][1], 0, []), [])

    def test_item_fields_in_saved_order(self):
        cap, charm = si.Sections(self.t, self.data).items
        names = []
        si.item_layout(self.t, cap, lambda name, bits: names.append(name), lambda name, bits: None)
        start = names.index("defense")
        self.assertEqual(names[start:start + 5], ["defense", "max_dur", "dur", "qty_flag", "sockets"])
        self.assertLessEqual({"code", "flags", "quality", "qid", "location", "equip", "x", "y", "page", "props",
                              "children"}, set(cap))
        self.assertEqual({len(p) for p in cap["props"]}, {3})
        self.assertEqual([c["code"] for c in cap["children"]], ["r01"])
        record = si.encode_item(self.t, charm)
        again, size = si.decode_item(self.t, record)
        self.assertEqual((size, again), (len(record), {k: v for k, v in charm.items() if k != "children"}))

    def test_corpse_items(self):
        s = si.Sections(self.t, self.data)
        self.assertEqual(s.corpse_items, [])
        records = [si.encode_tree(self.t, it) for it in s.items]
        corpses = b"JM" + struct.pack("<H", 2) + b"".join(
            bytes(12) + b"JM" + struct.pack("<H", 1) + r for r in records)  # two corpses with one item each
        s = si.Sections(self.t, self.data[:s.items_end] + corpses + self.data[s.items_end + 4:])
        self.assertEqual([si.encode_tree(self.t, it) for it in s.corpse_items], records)
        self.assertEqual((len(s.items), s.merc_items), (2, []))

    def test_progress_and_sheet(self):
        self.assertLessEqual({"progression", "waypoints", "quests"}, set(si.read_progress(self.data)))
        anim = char_sheet.animdata(save_fixture.animdata({"TSSCHTH": (14, 256)}))
        self.assertEqual(anim["TSSCHTH"], (14, 256))
        sheet = char_sheet.sheet(self.t, self.data, "contract", anim)
        self.assertEqual(sheet["schema"], "modkit.char_sheet/1")


if __name__ == "__main__":
    unittest.main()
