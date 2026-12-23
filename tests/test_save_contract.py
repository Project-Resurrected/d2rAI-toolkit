"""The names of the save tools that other repositories call. A rename, a changed signature or a changed result shape
breaks them, so edit this test only on purpose and name the change in the pull request."""
import inspect
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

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
LOADOUT = {"class": "Tester", "name": "Contract", "level": 3, "skills": {"Fire Blast": 2}, "mercenary": {
    "hireling": "Spearman", "type": "Guard", "difficulty": "Hell", "level": 3, "items": []}, "items": [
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
        self.assertEqual(si.SLOTS, {"head": 1, "neck": 2, "torso": 3, "right_hand": 4, "left_hand": 5, "right_ring": 6,
                                    "left_ring": 7, "belt": 8, "feet": 9, "gloves": 10})
        for keys in (si.UNIQUE_KEYS, si.SET_KEYS, si.RUNE_KEYS, si.AFFIX_KEYS):
            self.assertEqual({len(k) for k in keys}, {4})
        self.assertEqual(char_sheet.QUALITY[7], "unique")

    def test_only_these_modules_are_loaded(self):
        """A consumer may install just these files."""
        code = ("import sys; from modkit import char_sheet; "
                "print(*sorted(m for m in sys.modules if m.startswith('modkit')))")
        out = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], capture_output=True,
                             text=True, check=True).stdout
        self.assertEqual(out.split(), ["modkit", "modkit.char_sheet", "modkit.save_items", "modkit.saves", "modkit.tsv"])

    def test_tables(self):
        t = self.t
        self.assertEqual(t.dir, self.path.parent)
        self.assertEqual((t.stats[80]["Stat"], t.stats[80]["Save Bits"], t.stats[12]["CSvBits"]),
                         ("item_magicbonus", "9", "7"))
        self.assertEqual((t.stat_ids["level"], t.stat_ids["experience"], t.stat_ids["item_magicbonus"]), (12, 13, 80))
        self.assertEqual([(c["class"], c["Code"]) for c in t.classes], [("Tester", "tst"), ("Other", "oth")])
        self.assertEqual((t.class_id("Tester"), t.class_id("oth")), (0, 1))
        self.assertEqual([(k["skill"], k["*Id"], k["charclass"]) for k in t.skills],
                         [("Fire Blast", "0", "tst"), ("Big Blast", "1", "tst"), ("Other Hit", "2", "oth")])
        self.assertEqual(t.skill_id("big blast"), 1)
        self.assertEqual(t.props["mag%"]["stat1"], "item_magicbonus")
        self.assertEqual({c: (t.items[c][0], t.items[c][1]["name"]) for c in ("tcp", "tsp", "r01")},
                         {"tcp": ("armor", "Test Cap"), "tsp": ("weapons", "Test Spear"), "r01": ("misc", "Alpha Rune")})
        self.assertEqual((t.base("Test Cap"), t.base("alpha rune")), ("tcp", "r01"))
        # rows() leaves the Expansion row out; table().rows and raw_affixes keep it, because a saved affix id counts it
        self.assertEqual([r["Id"] for r in t.rows("monstats")], ["dummy", "spearhire"])
        for name in ("magicprefix", "magicsuffix"):
            (t.dir / f"{name}.txt").write_text(f"Name\tlevelreq\n{name}\t5\nExpansion\t\n", "latin-1")
        table = t.table("magicprefix")
        rows = [table.as_dict(r, False) for r in table.rows]
        self.assertEqual(rows, [{"Name": "magicprefix", "levelreq": "5"}, {"Name": "Expansion", "levelreq": ""}])
        self.assertEqual([[r["Name"] for r in side] for side in t.raw_affixes],
                         [["magicprefix", "Expansion"], ["magicsuffix", "Expansion"]])

    def test_table_results(self):
        t = self.t
        self.assertEqual(si.item_types(t, t.items["tcp"][1]), {"helm", "armo"})
        self.assertEqual(si.item_types(SimpleNamespace(rows=t.rows), t.items["tcp"][1]), {"helm", "armo"})  # rows() only
        unique = t.rows("uniqueitems")[0]
        entries = si.prop_entries(unique, si.UNIQUE_KEYS)
        self.assertEqual(entries[0], ("mag%", "", "20", "50"))
        self.assertEqual(si.prop_stats(t, *entries[0], None, 0, {}), [(80, 0, 50)])
        self.assertEqual(si.prop_stats(t, "randclassskill", "", "0", "0", "Tester", 0, {}), [(83, 0, 2)])
        self.assertEqual(si.prop_stats(t, "tst-skill-rand-ctc", "2", "3", "10", "Big Blast", 0, {}),
                         [(107, 1, 2), (198, 1 << 6 | 10, 3)])
        self.assertEqual(si.prop_stats(t, "not-a-property", "", "1", "1", None, 0, {}), [])
        effects = {}
        si.prop_stats(t, "sock", "", "1", "3", 2, 0, effects)
        self.assertEqual(effects, {"sockets": 2})
        rune = si.simple_item(t, "r01", 6, 0, random.Random(1))
        self.assertEqual((rune["code"], rune["location"], rune["x"], rune["children"]), ("r01", 6, 0, []))
        self.assertIsInstance(rune["guid"], int)
        self.assertNotIn("quality", rune)
        self.assertEqual(char_sheet.gem_stats(t, rune, t.items["tcp"][1], 0, []), [(105, 0, 5)])
        self.assertEqual(char_sheet.gem_stats(t, {"code": "cm1"}, t.items["tcp"][1], 0, []), [])

    def test_item_fields_in_saved_order(self):
        cap, charm = si.Sections(self.t, self.data).items
        names = []
        si.item_layout(self.t, cap, lambda name, bits: names.append(name), lambda name, bits: None)
        start = names.index("defense")
        self.assertEqual(names[start:start + 5], ["defense", "max_dur", "dur", "qty_flag", "sockets"])
        self.assertEqual({k: cap[k] for k in ("code", "quality", "qid", "location", "equip", "x", "y", "page", "filled",
                                              "sockets", "defense", "max_dur", "dur", "qty_flag")},
                         {"code": "tcp", "quality": 7, "qid": 0, "location": 1, "equip": 1, "x": 1, "y": 0, "page": 0,
                          "filled": 1, "sockets": 1, "defense": 15, "max_dur": 12, "dur": 12, "qty_flag": 0})
        self.assertEqual(cap["flags"] & (si.SOCKETED | si.ETHEREAL | si.RUNEWORD), si.SOCKETED)
        self.assertEqual((type(cap["guid"]), type(cap["ilvl"]), type(cap["class_info"])), (int, int, type(None)))
        self.assertIn([80, None, 50], cap["props"])
        self.assertIn([361, None, 32], cap["props"])
        self.assertEqual([c["code"] for c in cap["children"]], ["r01"])
        record = si.encode_item(self.t, charm)
        again, size = si.decode_item(self.t, record)
        self.assertEqual((size, again), (len(record), {k: v for k, v in charm.items() if k != "children"}))

    def test_item_fields_by_quality(self):
        cap = si.Sections(self.t, self.data).items[0]
        for change, fields in (
                ({"quality": 4}, {"prefix": 1, "suffix": 2}),
                ({"quality": 6}, {"rare_name1": 1, "rare_name2": 2, **{f"affix{i}": i or None for i in range(8)}}),
                ({"quality": 5, "set_mask": 31}, {"qid": 3, **{f"set_props{i}": [[80, None, i]] for i in range(5)}}),
                ({"quality": 2, "flags": cap["flags"] | si.RUNEWORD}, {"runeword": 27, "rw_props": [[80, None, 3]]}),
                ({"quality": 2, "class_info": 7, "guid": None}, {"class_info": 7, "guid": None})):
            with self.subTest(change):
                it = {**cap, **change, **fields}
                again = si.decode_item(self.t, si.encode_item(self.t, it))[0]
                self.assertEqual({k: again[k] for k in fields}, fields)
        stack = {**si.simple_item(self.t, "r01", 0, 0, random.Random(1)), "quantity": 40}
        self.t.items["r01"][1]["AdvancedStashStackable"] = "1"
        self.assertEqual(si.decode_item(self.t, si.encode_item(self.t, stack))[0]["quantity"], 40)

    def test_sections(self):
        s = si.Sections(self.t, self.data)
        self.assertEqual((s.stats[self.t.stat_ids["level"]], s.stats[self.t.stat_ids["experience"]]), (3, 1500))
        self.assertEqual(list(s.skills()), [2, 0])  # one byte for each skill of the class
        self.assertEqual((self.data[s.gf:s.gf + 2], self.data[s.if_pos:s.if_pos + 2]), (b"gf", b"if"))
        w = saves.BitWriter()
        for sid, value in s.stats.items():
            w.write(sid, 16)
            w.write(value, int(self.t.stats[sid]["CSvBits"]))
        w.write(0xFFFF, 16)
        self.assertEqual(w.bytes(), self.data[s.gf + 2:s.if_pos])
        self.assertEqual(self.path.name, "Contract.d2s")
        self.assertTrue(self.path.with_suffix(".d2rl").is_file())

    def test_mercenary(self):
        type_id, exp = struct.unpack_from("<HI", self.data, 0xA9)
        rows = si.merc_rows(self.t, type_id)
        self.assertEqual([(r["Hireling"], r["Level"]) for r in rows], [("Spearman", "3")])
        self.assertEqual((si.merc_level(rows, exp), si.merc_level(rows, exp - 1)), (3, 0))
        self.assertEqual(si.merc_rows(self.t, 99), [])

    def test_corpse_items(self):
        s = si.Sections(self.t, self.data)
        self.assertEqual(s.corpse_items, [])
        records = [si.encode_tree(self.t, it) for it in s.items]
        corpses = b"JM" + struct.pack("<H", 2) + b"".join(
            bytes(12) + b"JM" + struct.pack("<H", 1) + r for r in records)  # two corpses with one item each
        s = si.Sections(self.t, self.data[:s.items_end] + corpses + self.data[s.items_end + 4:])
        self.assertEqual([si.encode_tree(self.t, it) for it in s.corpse_items], records)
        self.assertEqual((len(s.items), s.merc_items), (2, []))

    def test_progress(self):
        p = si.read_progress(self.data)
        self.assertEqual((p["progression"], p["waypoints"]), (15, [(1 << 39) - 1] * 3))
        self.assertEqual([len(q) for q in p["quests"]], [48] * 3)
        data = bytearray(self.data)
        si.write_progress(data, {**p, "progression": 5, "waypoints": [7, 3, 1]})
        self.assertEqual(si.read_progress(data), {**p, "progression": 5, "waypoints": [7, 3, 1]})

    def test_sheet(self):
        records = {f"TS{mode}HTH": (14, 256) for mode in ("SC", "GH", "BL", "A1")}
        anim = char_sheet.animdata(save_fixture.animdata(records))
        self.assertEqual(anim, records)
        sheet = char_sheet.sheet(self.t, self.data, "contract", anim)
        self.assertEqual(sheet["schema"], "modkit.char_sheet/1")
        self.assertEqual((sheet["life"]["total"], sheet["mana"]["total"]), (119, 13))
        self.assertEqual({k: v["total"] for k, v in sheet["attributes"].items()},
                         {"strength": 20, "dexterity": 15, "vitality": 25, "energy": 10})
        self.assertEqual([(k["name"], k["hard"], k["level"]) for k in sheet["skills"]],
                         [("Fire Blast", 2, 6), ("Big Blast", 0, 0)])
        self.assertEqual({k: sheet["rates"][k] for k in ("fcr", "ias", "fhr", "fbr", "frw", "mf")},
                         {"fcr": 5, "ias": 0, "fhr": 0, "fbr": 0, "frw": 0, "mf": 50})
        self.assertEqual({k: sheet["resists"][k]["hell"] for k in ("fire", "cold", "lightning", "poison")},
                         dict.fromkeys(("fire", "cold", "lightning", "poison"), -70))
        self.assertEqual({k: [sheet["breakpoints"][k][f] for f in ("frames", "current", "next")]
                          for k in ("fcr", "fhr", "block", "ias")},
                         {"fcr": [13, 0, 9], "fhr": [27, 0, 3], "block": [27, 0, 3], "ias": [13, 0, 9]})

    def test_fixture(self):
        self.assertIs(save_fixture.si, si)
        self.assertIs(save_fixture.saves, saves)
        self.assertLessEqual({"gems", "sets", "skilldesc", "elemtypes", "difficultylevels"},
                             set(save_fixture.SHEET_TABLES))
        self.assertLessEqual({"charstats", "skills", "playerclass", "experience", "armor", "weapons", "misc",
                              "uniqueitems"}, set(save_fixture.TABLES))
        for table, names in (("armor", ("Test Cap", "Test Sash")), ("uniqueitems", ("Testing Cap",)),
                             ("weapons", ("Test Spear", "Test Blade", "Test Bastard", "Test Thrower")),
                             ("misc", ("Alpha Rune", "Small Charm", "Test Rejuv"))):
            for name in names:
                self.assertIn(name, save_fixture.TABLES[table])
        template = save_fixture.synthetic_template(cls=1, skills=3)
        self.assertEqual((template[0x18], si.Sections(self.t, template).skills()), (1, bytes(3)))


if __name__ == "__main__":
    unittest.main()
