"""Things on an HD map that are not preset models: the .ds1's objects as their HD units, and the preset's effects.

* Objects (`.ds1` type 2): (act, id) -> ObjPreset ObjectClass -> objects.txt row -> D2R's `data/hd/objects/objects.json`
  (its keys follow objects.txt's rows in order: row 37 TikiTorch1 = "tiki_torch_1") -> `data/hd/objects/<asset_path>/
  <key>.json`, drawn in its rest pose at sub-tile (x, y) x 2 world units, turned by the unit's rotationOverride.
* Effects (VfxDefinitionComponent of the preset, its prefabs and the objects): listed with their places for effects.py, which
  runs and draws them. Every effect gives the lights of its own light renderers (effect_lights).
* Monsters and NPCs (`.ds1` type 1) are not drawn in HD (the classic overlay marks them).
"""
from __future__ import annotations

import json

import numpy as np


def effect_lights(fs, path: str, M, cache: dict) -> list:
    """The lights of a placed effect in the game's form (fx/scene_inputs.vfx_lights: its own light renderers), run once per
    effect file at the origin and moved to `M`."""
    from ...fx import scene_inputs
    if path not in cache:
        cache[path] = scene_inputs.vfx_lights(fs, path, np.eye(4)) if fs.exists(path) else []
    return [dict(x, pos=(M[:3, :3] @ x["pos"] + M[:3, 3]).tolist()) for x in cache[path]]


_OBJ_INDEX = {}


def hd_object_units(fs) -> list:
    """[(key, asset_path)] of D2R's objects.json in file order (= objects.txt rows)."""
    if "x" not in _OBJ_INDEX:
        try:
            d = json.loads(fs.read("data/hd/objects/objects.json").decode("utf-8-sig"))
            _OBJ_INDEX["x"] = [(k, (v or {}).get("asset_path", "")) for k, v in d.items()]
        except (OSError, FileNotFoundError, ValueError):
            _OBJ_INDEX["x"] = []
    return _OBJ_INDEX["x"]


_D2R_ROWS = {}


def d2r_object_rows(roots) -> dict:
    """objects.txt Class (lower case) -> row, from D2R's own table (a classic mod's objects.txt may have no Class
    column; mods that keep D2R's 574 rows in place resolve by row)."""
    if "x" not in _D2R_ROWS:
        from . import world
        out = {}
        try:
            for i, r in enumerate(world.read_table(roots.tables("d2r") / "objects.txt")):
                out.setdefault((r.get("Class") or "").strip().lower(), i)
        except (OSError, FileNotFoundError, AttributeError):
            pass
        _D2R_ROWS["x"] = out
    return _D2R_ROWS["x"]


def object_unit_path(fs, tables, act: int, ident: int, roots=None) -> str | None:
    cls = tables.objpreset.get((act, ident))
    if cls is None:
        return None
    row = tables.object_row.get(cls.strip().lower())
    if row is None and roots is not None:
        row = d2r_object_rows(roots).get(cls.strip().lower())
    idx = hd_object_units(fs)
    if row is None or row >= len(idx):
        return None
    key, folder = idx[row]
    if not folder or folder == "dummy":
        return None
    p = "data/hd/objects/%s/%s.json" % (folder, key)
    return p if fs.exists(p) else None


def scene_extras(fs, logical: str, src, fr, R, cam, fx=True, objects=True, log=None, margin=3):
    """-> {"draws", "lights", "effects": [(path, 4x4)], "info"} for the range of frame `fr`."""
    from .. import scene as S
    from ..preset import quat_matrix
    from ...fx import scene_inputs
    draws, lights, effects = [], [], []
    info = {"objects_drawn": 0, "objects_without_hd_unit": 0, "object_errors": []}
    ran = {}

    def place(path, M):
        effects.append((path, M))
        lights.extend(effect_lights(fs, path, M, ran))
    if fx:
        for _name, path, M in scene_inputs.preset_vfx(fs, logical):
            if fr.near(M[0, 3] / 10.0, M[2, 3] / 10.0, margin, 12.0):      # on the screen (Frame.near), not a box of cells
                place(path, M)
    if objects:
        cache = {}
        act = src.ds.act + 1
        for o in src.ds.objects:
            if o.type != 2:
                continue
            x, z = o.x * 2.0, o.y * 2.0
            if not fr.near(x / 10.0, z / 10.0, margin, 12.0):
                continue
            path = object_unit_path(fs, src.tables, act, o.id, src.roots)
            if path is None:
                info["objects_without_hd_unit"] += 1
                continue
            if "skeleton_spawn" in path:             # lies hidden until its monster rises
                continue
            if path not in cache:
                try:
                    cache[path] = S.load_unit(fs, path)
                except Exception as e:  # noqa: BLE001 (any unit that does not load is listed, not fatal)
                    cache[path] = None
                    info["object_errors"].append("%s: %s" % (path, repr(e)[:120]))
            unit = cache[path]
            if unit is None:
                continue
            M = np.eye(4)
            M[:3, :3] = quat_matrix(unit.rotation_override)
            M[:3, 3] = (x, 0.0, z)
            try:
                ud = R.prepare(unit, None, 0.0, 0.0, cam, place=M, light_class="world").draws
                draws += ud
            except Exception as e:  # noqa: BLE001
                info["object_errors"].append("%s: %s" % (path, repr(e)[:120]))
                continue
            info["objects_drawn"] += 1
            burns = fx and "waypoint" not in path        # a waypoint's flames belong to an activated one (capture, 95032)
            for _name, vfx, local in scene_inputs.preset_vfx(fs, path) if burns else ():
                place(vfx, M @ local)
    info["object_errors"] = info["object_errors"][:10]
    return {"draws": draws, "lights": lights, "effects": effects, "info": info}
