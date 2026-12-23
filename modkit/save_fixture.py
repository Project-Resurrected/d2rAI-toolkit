"""Synthetic save fixture for tests, here and in other repositories: authored tables, a template save and its
sidecar. Invented names and numbers, shaped like a mod's tables; no game files.

Write TABLES (or SHEET_TABLES, for char_sheet) as latin-1 <name>.txt files into a folder and open it with
save_items.Tables; synthetic_template() with sidecar() next to it is a template for save_items.write_character.
"""
from __future__ import annotations

import hashlib
import struct

from . import save_items as si
from . import saves


def sidecar(d2s: bytes) -> bytes:
    """A minimal D2RL sidecar for a save (real ones name local plugins)."""
    side = bytearray(b"D2RL" + bytes(0x60))
    struct.pack_into("<I", side, 0x38, len(d2s))
    side[0x3C:0x5C] = hashlib.sha256(d2s).digest()
    return bytes(side)


def _tsv(header: str, *rows: str) -> str:
    return "\r\n".join([header.replace(" | ", "\t")] + [r.replace(" | ", "\t") for r in rows]) + "\r\n"


ITEM = "code | name | type | type2 | stackable | nodurability | durability | maxac | gemsockets | invwidth | invheight"
TABLES = {
    "itemstatcost": _tsv("Stat | *ID | Signed | Save Bits | Save Add | Save Param Bits | CSvBits",
                         *[f"{n} | {i} |  |  |  |  | {b}" for i, (n, b) in enumerate(
                             [("strength", 10), ("energy", 10), ("dexterity", 10), ("vitality", 10), ("statpts", 10),
                              ("newskills", 8), ("hitpoints", 21), ("maxhp", 21), ("mana", 21), ("maxmana", 21),
                              ("stamina", 21), ("maxstamina", 21), ("level", 7), ("experience", 32), ("gold", 25),
                              ("goldbank", 25)])],
                         "armorclass | 31 |  | 11 | 10 |  | ",
                         *[f"{n} | {i} |  | {b} | {a} |  | " for n, i, b, a in (
                             ("mindamage", 21, 11, 300), ("maxdamage", 22, 11, 300), ("secondary_mindamage", 23, 11, 300),
                             ("secondary_maxdamage", 24, 11, 300), ("item_throw_mindamage", 159, 8, 50),
                             ("item_throw_maxdamage", 160, 8, 50))],
                         "item_magicbonus | 80 |  | 9 | 100 |  | ",
                         "item_addclassskills | 83 |  | 3 |  | 3 | ", "item_fastercastrate | 105 |  | 7 |  |  | ",
                         "item_singleskill | 107 |  | 3 |  | 9 | ", "item_addskill_tab | 188 |  | 3 |  | 16 | ",
                         "item_numsockets | 194 |  | 4 |  |  | ",
                         "item_skillondeath | 196 |  | 7 |  | 16 | ", "item_skilloncast | 198 |  | 7 |  | 16 | ",
                         "corrupted | 361 |  | 8 |  |  | ", "corruptor | 362 |  | 12 |  |  | "),
    "properties": _tsv("code | func1 | stat1 | val1", "mag% | 1 | item_magicbonus | ", "cast1 | 1 | item_fastercastrate | ",
                       "death-skill | 11 | item_skillondeath | ", "tst-skill-rand-ctc | 26 |  | ",
                       "randclassskill | 36 | item_addclassskills | 2", "skilltab | 10 | item_addskill_tab | ",
                       "sock | 14 | item_numsockets | ",
                       "dmg-min | 5 |  | ", "dmg-max | 6 |  | ",
                       "corrupt | 1 | corrupted | ", "corruptnum | 1 | corruptor | "),
    "armor": _tsv(ITEM + " | belt", "tcp | Test Cap | helm |  | 0 | 0 | 12 | 5 | 2 | 2 | 2 | ",
                  "tsh | Test Sash | belt |  | 0 | 0 | 12 | 2 | 0 | 2 | 1 | 1"),
    "weapons": _tsv(ITEM + " | 2handed | mindam | maxdam | 2handmindam | 2handmaxdam | minmisdam | maxmisdam",
                    "tsp | Test Spear | spea |  | 0 | 0 | 50 |  | 0 | 2 | 4 | 1 |  |  | 9 | 15 |  | ",
                    "tbl | Test Blade | spea |  | 0 | 0 | 50 |  | 0 | 1 | 3 |  | 39 | 44 |  |  |  | ",
                    "tbs | Test Bastard | spea |  | 0 | 0 | 50 |  | 0 | 1 | 3 | 1 | 7 | 19 | 20 | 28 |  | ",
                    "tax | Test Thrower | spea |  | 0 | 0 | 50 |  | 0 | 1 | 3 |  | 4 | 7 |  |  | 7 | 8"),
    "misc": _tsv(ITEM, "r01 | Alpha Rune | rune |  | 0 | 1 |  |  |  | 1 | 1",
                 "cm1 | Small Charm | scha |  | 0 | 1 |  |  |  | 1 | 1",
                 "rvl | Test Rejuv | rpot |  | 0 | 1 |  |  |  | 1 | 1"),
    "itemtypes": _tsv("Code | Equiv1 | Equiv2 | BodyLoc1 | BodyLoc2 | Beltable", "helm | armo |  | head | head | ",
                      "armo |  |  |  |  | ", "rune | misc |  |  |  | ", "scha | misc |  |  |  | ",
                      "spea | weap |  | rarm | larm | ", "weap |  |  |  |  | ", "belt | armo |  | belt | belt | ",
                      "rpot | poti |  |  |  | ", "poti | misc |  |  |  | 1"),
    "hireling": _tsv("Hireling | *SubType | Version | Id | Class | Act | Difficulty | Level | NameFirst | NameLast | "
                     "Exp/Lvl | Skill1 | Skill2",
                     "Spearman | Guard-Hell | 0 | 7 | 1 | 2 | 3 | 1 | merc01 | merc05 | 90 | Jab | ",
                     "Spearman | Guard-Hell | 100 | 7 | 1 | 2 | 3 | 3 | merc01 | merc05 | 100 | Jab | Big Blast",
                     "Spearman | Fury-Hell | 100 | 8 | 1 | 2 | 3 | 3 | merc01 | merc05 | 100 | Jab | Fire Blast",
                     "Spearman | Fury-Normal | 100 | 9 | 1 | 2 | 1 | 1 | merc01 | merc05 | 100 | Jab | Fire Blast",
                     "Spearman | Off-Hell | 100 | 10 | 1 | 0 | 3 | 3 | merc01 | merc05 | 100 | Jab | "),  # act 0: not hirable
    "monstats": _tsv("Id | *hcIdx | rightArmItemType | leftArmItemType | canNotUseTwoHandedItems", "dummy | 0 |  |  | ",
                     "Expansion |  |  |  | ", "spearhire | 1 | spea | none | "),
    "uniqueitems": _tsv("index | code | spawnable | prop1 | par1 | min1 | max1 | prop2 | par2 | min2 | max2 | "
                        "prop3 | par3 | min3 | max3 | prop4 | par4 | min4 | max4 | prop5 | par5 | min5 | max5",
                        "Testing Cap | tcp | 1 | mag% |  | 20 | 50 | death-skill | Fire Blast | 100 | 20 | "
                        "tst-skill-rand-ctc | 2 | 3 | 10 | randclassskill |  | 0 | 0 | skilltab | 4 | 1 | 1"),
    "setitems": _tsv("index | item"),
    "runes": _tsv("Name | *Rune Name"),
    "magicprefix": _tsv("Name"),
    "magicsuffix": _tsv("Name"),
    "cubemain": _tsv("description | input 1 | mod 1 | mod 1 param | mod 1 min | mod 1 max | mod 2 | mod 2 param | "
                     "mod 2 min | mod 2 max | mod 3 | mod 3 param | mod 3 min | mod 3 max",
                     "corrupt: sockets | helm | corrupt |  | 32 | 32 | corruptnum |  | 1001 | 1001 | sock |  | 1 | 3",
                     "corrupt: cast | helm | corrupt |  | 5 | 5 | corruptnum |  | 1001 | 1001 | cast1 |  | 10 | 20"),
    "skills": _tsv("skill | *Id | charclass | reqlevel | reqskill1 | reqskill2 | reqskill3 | maxlvl",
                   "Fire Blast | 0 | tst | 1 |  |  |  | 20", "Big Blast | 1 | tst | 3 | Fire Blast |  |  | 20",
                   "Other Hit | 2 | oth | 1 |  |  |  | 20"),
    "charstats": _tsv("class | str | dex | int | vit | stamina | hpadd | LifePerLevel | StaminaPerLevel | ManaPerLevel | "
                      "LifePerVitality | StaminaPerVitality | ManaPerMagic | StatPerLevel | SkillsPerLevel",
                      "Tester | 20 | 15 | 10 | 25 | 80 | 30 | 8 | 4 | 6 | 12 | 4 | 8 | 5 | 1",
                      "Other | 30 | 20 | 10 | 25 | 90 | 30 | 8 | 4 | 6 | 12 | 4 | 8 | 5 | 1"),
    "playerclass": _tsv("Player Class | Code", "Tester | tst", "Other | oth"),
    "experience": _tsv("Level | Tester | Other", "0 | 0 | 0", "1 | 500 | 500", "2 | 1500 | 1500", "3 | 3750 | 3750"),
}


def synthetic_template(cls: int = 0, skills: int = 2) -> bytes:
    """A version-6 save as the codec sees it: header, gf stats, if skills, an empty JM list, the corpse list."""
    head = bytearray(0x341)  # the game's gf offset; the quests and waypoints are a new character's
    struct.pack_into("<II", head, 0, 0xAA55AA55, si.SAVE_VERSIONS[0])
    head[si.QUESTS:si.QUESTS + 10] = si.QUEST_HEAD
    for k in range(3):
        head[si.WAYPOINTS + 8 + 24 * k:si.WAYPOINTS + 11 + 24 * k] = b"\2\1\1"
    head[si.WAYPOINTS:si.WAYPOINTS + 8] = si.WAYPOINT_HEAD
    head[0x18], head[0x1B] = cls, 1
    head[0x12B:0x12F] = b"Tmpl"
    w = saves.BitWriter()
    for sid, n, v in ((0, 10, 20), (1, 10, 10), (2, 10, 15), (3, 10, 25), (12, 7, 1)):
        w.write(sid, 16)
        w.write(v, n)
    w.write(0xFFFF, 16)
    # the player's list, the corpse list, then no mercenary ("jf"), the golem and the trailer as the game writes them
    return bytes(head) + b"gf" + w.bytes() + b"if" + bytes(skills) + b"JM\0\0" + b"JM\0\0" + b"jfkf\0\1\0lf\0\0"


# the tables above plus the ones char_sheet reads
SHEET_TABLES = {
    **TABLES,
    "itemstatcost": TABLES["itemstatcost"] + _tsv(
        "Stat | *ID | Signed | Save Bits | Save Add | Save Param Bits | CSvBits",
        "fireresist | 39 |  | 8 | 50 |  | ", "maxfireresist | 40 |  | 5 |  |  | ",
        "item_allskills | 127 |  | 3 |  |  | ", "item_addskill_tab | 188 |  | 3 |  | 16 | ").split("\r\n", 1)[1],
    "properties": TABLES["properties"] + _tsv("code | func1 | stat1 | val1", "res-fire | 1 | fireresist | ",
                                              "allskills | 1 | item_allskills | ",
                                              "skilltab | 10 | item_addskill_tab | ").split("\r\n", 1)[1],
    "itemtypes": _tsv("Code | Equiv1 | Equiv2", "helm | armo | ", "armo |  | ", "rune | misc | ",
                      "scha | char | ", "char | misc | "),
    "armor": _tsv(ITEM + " | gemapplytype", "tcp | Test Cap | helm |  | 0 | 0 | 12 | 5 | 2 | 2 | 2 | 1"),
    "gems": _tsv("code | helmMod1Code | helmMod1Param | helmMod1Min | helmMod1Max", "r01 | cast1 |  | 5 | 5"),
    "sets": _tsv("index | PCode2a | PMin2a | PMax2a"),
    "skills": _tsv("skill | *Id | charclass | reqlevel | reqskill1 | reqskill2 | reqskill3 | maxlvl | skilldesc",
                   "Fire Blast | 0 | tst | 1 |  |  |  | 20 | ", "Big Blast | 1 | tst | 3 | Fire Blast |  |  | 20 | ",
                   "Other Hit | 2 | oth | 1 |  |  |  | 20 | otherhit"),
    "skilldesc": _tsv("skilldesc | SkillPage", "otherhit | 2"),
    "elemtypes": _tsv("Elemental Type | Code", "None | ", "Fire | fire"),
    "difficultylevels": _tsv("Name | ResistPenalty", "Normal | 0", "Nightmare | -40", "Hell | -100"),
    "plrtype": _tsv("Name | Token", "Tester | TS", "Other | OT"),
}


def animdata(recs: dict) -> bytes:
    """An animdata.d2 with the records in bucket 0."""
    body = b"".join(name.encode().ljust(8, b"\0") + struct.pack("<II", f, s) + bytes(144)
                    for name, (f, s) in recs.items())
    return struct.pack("<I", len(recs)) + body + bytes(4 * 255)
