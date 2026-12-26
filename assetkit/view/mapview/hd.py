"""The HD map: a map's preset (data/hd/env/preset/...json) drawn with assetkit's wgpu renderer in the game camera, on the
classic frame's pixels (frame.py), so a cell range shows the same ground in both renders.

Preset lookup (mod first for source mod): hd/env/preset/<preset_subdir>/<map>.json (when a build moves the mod's own maps
there; assetkit.site), then hd/env/preset/<map>.json, over the roots: a working copy's data folder, the built mod data
(MAPVIEW_MOD_DATA, else [mod] data of assetkit.toml), then CASC (the configured game folder, read-only, cached;
assetkit.view.casc).

Layers: terrain (the baked terrain.model, one biome layer projected from above: preset.py), walls (entities and prefab
placements with a WallTransparencyComponent), props (other model entities), prefabs (other prefab members), lights (the
preset's and its effects' lights, 32 per draw), objects (.ds1 object markers drawn as in the classic overlay). Placements
whose origin lies more than MARGIN cells outside the range are skipped (the terrain and lava or water that reaches in never).

Light (rig vis): the game's own (game_rig). The placed effects run on the
scene clock (effects.py). Not drawn: the biome's per-tile layer blend and
grass, physics, shadows.
"""
from __future__ import annotations

import math
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

from .. import camera, preset
from .frame import SCREEN_SCALE, Frame

HD_LAYERS = ("terrain", "decals", "walls", "props", "prefabs", "lights", "fx", "units", "objects", "grid")
DEFAULT_HD = {"terrain", "decals", "walls", "props", "prefabs", "lights", "fx", "units"}
MARGIN = 3          # cells beside and above a crop on the screen (select)
MARGIN_BELOW = 12   # cells below a crop on the screen: a tall wall or building standing there reaches up into the frame
# merged floor / paint models (sprite_scene.CHUNK_MODEL, maps_flat.CHUNK_MODEL): pivot at the chunk's first cell, art over the
# next 16 x 16 cells, so a crop keeps those whose pivot lies up to 16 cells before it
CHUNK_MODEL = re.compile(r"/(wallsprite/m/[^/]+/rock_|flat/[^/]+/paint_)[^/]*\.model$", re.I)
CHUNK_REACH = 16 * 10.0
SURFACE_MODEL = re.compile(r"water|river|lava|liquid|flow", re.I)   # may cover a room from a pivot in its corner: culled by its box
LIGHT_GAIN = 1.0 / 400.0      # preset power -> renderer colour scale with the old `game`/`default` rigs (uncalibrated)
VIS_LIGHT_GAIN = 0.01         # fx/context.scene's lights: preset light colour x power x this (calibrated on cathy3 4K captures)
WORLD_MASK = 1                # lightMask bit of the environment in the vis files (global key 9, fill/back 1; preset lights 1)
AMBIENT = 0.004               # world ambient (the IBL's share) per unit of the vis file's iblIntensity, grey (calibrated, cathy3)
_R = []                       # one wgpu Renderer per process (textures cached across renders)
_FS = {}


def parse_layers(spec):
    if not spec:
        return set(DEFAULT_HD)
    items = [s.strip() for s in spec.split(",") if s.strip()]
    out = set(DEFAULT_HD) if all(s[0] in "+-" for s in items) else set()
    for s in items:
        if s == "all":
            out |= set(HD_LAYERS)
        elif s.startswith("-"):
            out.discard(s[1:])
        else:
            n = s.lstrip("+")
            if n not in HD_LAYERS:
                raise ValueError("unknown HD layer %s (one of %s)" % (n, ", ".join(HD_LAYERS)))
            out.add(n)
    return out


def mod_data() -> Path | None:
    env = os.environ.get("MAPVIEW_MOD_DATA")
    if env:
        return Path(env)
    from assetkit import site
    m = site.adapter().mod_data()
    return Path(m) if m and (Path(m) / "hd" / "env" / "preset").is_dir() else None


def roots_for(source: str, work_data: Path | None = None, extra=None) -> list:
    specs = []
    if work_data:
        specs.append("work=%s" % work_data)
    if extra:
        specs += list(extra)
    else:
        if source == "mod":
            m = mod_data()
            if m:
                specs.append("mod=%s" % m)
        specs.append("casc")
    return specs


def fs_for(specs):
    from .. import vfs
    k = tuple(specs)
    if k not in _FS:
        _FS[k] = vfs.Layered(vfs.parse_roots(list(specs)))
    fs = _FS[k]
    return fs


def find_preset(fs, key: str, source: str, explicit: str | None = None) -> str | None:
    if explicit:
        return explicit
    from assetkit import site
    sub = getattr(site.adapter(), "preset_subdir", lambda: "")()
    cands = (["hd/env/preset/%s/%s.json" % (sub, key)] if source == "mod" and sub else []) + ["hd/env/preset/%s.json" % key]
    for c in cands:
        if fs.exists(c):
            return c
    return None


def renderer(msaa: int = 1):
    """msaa 1 by default: the game draws maps without MSAA, and 4x blends away sub-pixel cracks the game shows."""
    if not _R or _R[0].msaa != msaa:
        from ..gpu import Renderer
        _R[:] = [Renderer(msaa=msaa)]
    return _R[0]


def release():
    """Frees what renders keep between calls (the renderer's texture and skinning caches, the file systems' read caches):
    a process that renders many pictures in a row (maps_rounds) stays at the memory of one picture."""
    import gc
    if _R:
        _R[0]._tex.clear()
        _R[0]._tex_bytes = 0
        _R[0]._skinned.clear()
    _FS.clear()
    from .. import scene as scene_mod
    scene_mod._TEXTURES.clear()
    gc.collect()


def ground_box(fs, model: str):
    """[(x, z)] corners of a model's box on the ground, model space; None when it cannot be read."""
    from .. import scene as S
    try:
        pos = np.concatenate([m.pos for m in S._load_meshes(fs.read(S._model_path(fs, model, 0)))[0]])
    except (OSError, KeyError, ValueError):
        return None
    (x0, _y0, z0), (x1, _y1, z1) = pos.min(0), pos.max(0)
    return [(x, z) for x in (x0, x1) for z in (z0, z1)]


def select(sc, fr: Frame, layers: set, cull: bool = True, fs=None):
    """The placements of the layers that can show in the frame. Culled on the screen, not in a box of cells: a crop's
    rectangle on the screen covers cells far outside its own cell range (screen x follows x - y). A placement's ground
    point (a merged chunk: the corners of its 16 x 16 cells) must lie within the frame widened by MARGIN cells to the
    sides and above, and MARGIN_BELOW cells below (a tall wall standing below the frame reaches up into it). With `fs`, a
    lava or water model whose pivot lies outside is kept when its box reaches the frame."""
    keep, boxes = [], {}
    for p in sc.placements:
        if p.kind == "terrain":
            if "terrain" in layers:
                keep.append(p)
            continue
        lay = "walls" if p.wall else ("prefabs" if p.kind == "prefab" else "props")
        if p.kind == "object":
            lay = "objects"
        if lay not in layers:
            continue
        if cull:
            reach = CHUNK_REACH / 10.0 if CHUNK_MODEL.search(p.model or "") else 0.0   # a chunk reaches 16 cells on
            if not fr.near(float(p.matrix[0, 3]) / 10.0, float(p.matrix[2, 3]) / 10.0, MARGIN, MARGIN_BELOW, reach):
                if fs is None or not SURFACE_MODEL.search(p.model or "") or not p.model.lower().endswith(".model"):
                    continue
                if p.model not in boxes:
                    boxes[p.model] = ground_box(fs, p.model)
                M = p.matrix
                pts = [((M[0, 0] * x + M[0, 2] * z + M[0, 3]) / 10.0, (M[2, 0] * x + M[2, 2] * z + M[2, 3]) / 10.0)
                       for x, z in boxes[p.model] or ()]
                if not pts or not fr.near_points(pts, 0.0, 0.0):
                    continue
        keep.append(p)
    return keep


def preset_lights(fs, logical: str, gain: float = LIGHT_GAIN):
    """Point lights of a preset, and its spot lights as points (half way along the spot's axis, the transform's +Z as the
    game's spot matrix has it, radius its distance x tan(angle / 2) + half the distance): [{name, pos, radius, color, atten}] in the renderer's form."""
    d = preset._read_json(fs, logical)
    out = []
    for ent in d.get("entities", []):
        c = {k["type"]: k for k in ent.get("components", [])}
        pl = c.get("PointLightDefinitionComponent")
        sl = c.get("SpotLightDefinitionComponent")
        if not (pl or sl):
            continue
        M = preset.trs(c.get("TransformDefinitionComponent"))
        L = pl or sl
        col = L.get("color") or {}
        pw = float(L.get("power", 0.0)) * gain * float(L.get("diffuseContribution", 1.0))
        pos = M[:3, 3]
        if pl:
            rad = float(pl.get("radius", 10.0))
        else:
            fwd = M[:3, :3] @ np.array([0.0, 0.0, 1.0])     # the travel direction is +Z (view/shadow.spot_from_preset)
            fwd /= max(np.linalg.norm(fwd), 1e-9)
            dist = float(sl.get("distance", 20.0))
            pos = pos + fwd * dist * 0.5
            rad = dist * math.tan(math.radians(float(sl.get("angle", 45.0))) / 2.0) + dist * 0.5
        out.append({"name": ent.get("name", ""), "pos": tuple(float(v) for v in pos), "radius": rad,
                    "atten": float(L.get("attenuation", 2.0)), "spot": bool(sl),
                    "color": [pw * float(col.get(k, 1.0)) for k in "xyz"]})
    return out


def game_rig(fs, biome_logical: str, logical: str, player=None, fires=(), inside=False):
    """The game's light for a map (fx/lighting.GameLighting): the biome's day vis file and image light, the preset's point
    and spot lights and the placed effects' (`fires`), each with its own falloff, cone and specular weight, the player's
    light when `player` = (cell x, y), the game's exposure, bloom and post LUT. `inside`: the ambient fades away from the
    local lights (levels whose lvlprest rows say Outdoors 0), only with a player: a map alone keeps it everywhere."""
    from ...fx import lighting, scene_inputs
    biome = biome_logical.replace("\\", "/").split("env/biome/")[-1].removesuffix(".json")
    feet = None if player is None else (player[0] * 10.0, 0.0, player[1] * 10.0)
    L = lighting.for_biome(fs, biome, "day", feet, (scene_inputs.preset_lights(fs, logical) if logical else []) + list(fires))
    rg = L.rig(WORLD_MASK)
    pts = tuple({"name": p["name"], "pos": tuple(p["pos"]), "radius": float(p["radius"]), "color": list(p["color"]),
                 "atten": -abs(float(p["exp"])), "specular": float(p.get("specular", 1.0)),
                 **({"spot": p["spot"]} if "spot" in p else {})} for p in L.scene_points())
    # no shadow maps, no AO (20 s on the CPU for a room) and no unit value curve on the world's models
    g = rg.light.game
    return replace(rg, light=replace(rg.light, points=pts, shadow={}, game=dict(
        g, value={"on": False}, ao=False, ibl=dict(g.get("ibl") or {}, near_lights=bool(inside and player))))), L


def vignette(fs, size):
    """(H, W, 1): the game's screen vignette (ps_create_vignette_p samples this texture over the whole 16:9 screen): 1 in
    the middle, 0.26 in the corners, on the exposed scene before the post LUT."""
    from PIL import Image
    from ...formats import d2r_texture as T
    fmt, w, h, mips = T.parse_texture(fs.read("data/hd/global/textures/vignette/vignette.texture"))
    a = Image.fromarray(np.asarray(T.decode(fmt, w, h, mips[0]))[..., 0]).convert("F").resize(size, Image.BICUBIC)
    return np.clip(np.asarray(a) / 255.0, 0.0, 1.0)[..., None]


K_4K = 40.73          # px per world unit at 3840x2160 (camera.K_1600x900 x 2.4; the 4K capture calibration)


def texel_density(prep, cam) -> dict:
    """Screen pixels per albedo texel at 3840x2160, area-weighted over every textured triangle drawn (occlusion ignored):
    1 is the texture's full detail on screen, 3.6 is a 1x classic atlas (each classic pixel a 3.6 px block)."""
    import numpy as _np
    vals, wts = [], []
    r, u, _w = cam.basis()
    for d in prep.draws:
        if d.terrain or d.uv_tris is None or not len(d.uv_tris) or d.material.startswith("mapview:"):
            continue
        W = d.world
        P = _np.stack([W @ r, W @ u], -1) * K_4K
        sa = 0.5 * _np.abs((P[:, 1, 0] - P[:, 0, 0]) * (P[:, 2, 1] - P[:, 0, 1]) - (P[:, 2, 0] - P[:, 0, 0]) * (P[:, 1, 1] - P[:, 0, 1]))
        T = d.uv_tris
        ta = 0.5 * _np.abs((T[:, 1, 0] - T[:, 0, 0]) * (T[:, 2, 1] - T[:, 0, 1]) - (T[:, 2, 0] - T[:, 0, 0]) * (T[:, 1, 1] - T[:, 0, 1]))
        ok = (sa > 1e-3) & (ta > 1e-6)
        vals.append(_np.sqrt(sa[ok] / ta[ok]))
        wts.append(sa[ok])
    if not vals:
        return {}
    v, w = _np.concatenate(vals), _np.concatenate(wts)
    o = _np.argsort(v)
    c = _np.cumsum(w[o]) / w.sum()
    q = lambda f: float(v[o][min(len(v) - 1, _np.searchsorted(c, f))])   # noqa: E731
    return {"px_per_texel_4k_p50": round(q(0.5), 2), "p90": round(q(0.9), 2),
            "share_over_2px": round(float(w[v > 2.0].sum() / w.sum()), 3)}


def view_box(fr: Frame, cam, top: float = 40.0):
    """Pixel bbox of the frame's cells as boxes from the ground to `top` units, for orbit views."""
    xs = [fr.x0 * 10.0, (fr.x1 + 1) * 10.0]
    zs = [fr.y0 * 10.0, (fr.y1 + 1) * 10.0]
    P = np.array([[x, y, z] for x in xs for z in zs for y in (0.0, top)])
    px = cam.to_pixels(P, (0.0, 0.0))
    return px.min(0), px.max(0)


def render(src, fr: Frame, layers=None, preset_path=None, roots=None, work_data=None, el=None, az=None, rig="vis", ss=1,
           log=None, light_gain=None, player=None, pass_name="lit", msaa=1, t=0.0, frames=()):
    """-> (PIL RGBA image, info). Default angles: pixel-aligned with the classic frame; other angles (orbit): the frame's
    cells fitted into an image of about the same size. t: the scene clock in seconds (Prepared.time); frames: more times,
    drawn with the same camera over black into info["frames"] (RGBA arrays)."""
    from PIL import Image
    from .. import rig as rigmod
    t0 = time.time()
    layers = parse_layers(layers) if not isinstance(layers, set) else layers
    from .. import scene as scene_mod
    # a frame far below 1:1 needs none of the top mips: at scale s < 1 one classic pixel is s px, so floor(log2(1 / s))
    # levels are dropped (texels stay at or under one screen pixel even for 1x art); saves most of the memory of 4x atlases
    scene_mod.MIP_DROP = max(0, int(math.floor(math.log2(1.0 / fr.scale)))) if fr.scale < 1.0 else 0
    # and below 1:1 no texture side over 2048: a 4x atlas's texel is then still under half a screen pixel (moskvich whole
    # map at 0.4x: 9 GB with the full 4096 x 8192 atlases)
    scene_mod.MAX_TEX_SIDE = 2048 if fr.scale < 1.0 else None
    from .api import DEFAULT_OUT
    scene_mod.MESH_CACHE = DEFAULT_OUT / "_meshes"
    specs = roots_for(src.source, work_data, roots)
    fs = fs_for(specs)
    logical = find_preset(fs, src.key, src.source, preset_path)
    info = {"renderer": "hd", "map": src.key, "source": src.source, "roots": specs, "preset": logical,
            "layers": sorted(layers), "frame": fr.as_dict(), "mip_drop": scene_mod.MIP_DROP}
    if logical is None:
        raise FileNotFoundError("no HD preset for %s (looked for hd/env/preset/[<preset_subdir>/]%s.json in %s)"
                                % (src.key, src.key, specs))
    sc = preset.build_scene(fs, logical)
    pj = preset._read_json(fs, logical)
    pl = select(sc, fr, layers, fs=fs)
    terr = [p for p in pl if p.kind == "terrain"]
    pl = [p for p in pl if p.kind != "terrain"]
    sc2 = replace(sc, placements=pl, lights=[])
    R = renderer(msaa)
    default_view = el is None and az is None
    el = camera.GAME_EL if el is None else float(el)
    az = camera.GAME_AZ if az is None else float(az)
    k = camera.K_1600x900 * fr.hd_scale()
    cam = camera.OrthoCamera(el, az, k)
    if default_view:
        size, origin = fr.size, fr.hd_origin()
    else:
        lo, hi = view_box(fr, cam)
        W0, H0 = fr.size
        fit = min(W0 / max(hi[0] - lo[0], 1), H0 / max(hi[1] - lo[1], 1))
        cam = camera.OrthoCamera(el, az, k * fit)
        lo, hi = view_box(fr, cam)
        size = (int(math.ceil(hi[0] - lo[0])) + 8, int(math.ceil(hi[1] - lo[1])) + 8)
        origin = (-lo[0] + 4, -lo[1] + 4)
        info["orbit"] = {"el": el, "az": az, "note": "pixels do not line up with the classic frame at these angles"}
    prep = preset.prepare_scene(R, fs, sc2, cam, log=(log or (lambda s: None)))
    from . import ground as G, units as U
    from .. import scene as S_, gpu as gpu_
    gnd = None
    if "terrain" in layers:
        gnd = G.Ground(fs, pj, src.ds, sc.biome, terr[0].model if terr else None)
        arrays = gnd.arrays(R)
        p3, p4 = gnd.p3p4()
        if terr:
            for tp in terr:
                try:
                    unit = S_.load_unit(fs, tp.model)
                except (OSError, FileNotFoundError, KeyError, ValueError) as e:
                    info.setdefault("notes", []).append("terrain %s not loaded (%s)" % (tp.model, e))
                    continue
                for part in unit.parts:
                    for m in part.meshes:
                        P = m.pos @ tp.matrix[:3, :3].T + tp.matrix[:3, 3]
                        Nn = m.nrm @ tp.matrix[:3, :3].T
                        Nn /= np.maximum(np.linalg.norm(Nn, axis=1, keepdims=True), 1e-9)
                        prep.draws.append(R.terrain_draw(P, Nn, m.tan, m.uv, m.tris, arrays, p3, p4))
        else:
            x0, x1 = max(0, fr.x0 - MARGIN) * 10.0, min(src.ds.width, fr.x1 + 1 + MARGIN) * 10.0
            z0, z1 = max(0, fr.y0 - MARGIN) * 10.0, min(src.ds.height, fr.y1 + 1 + MARGIN) * 10.0
            P = np.array([[x0, 0, z0], [x1, 0, z0], [x1, 0, z1], [x0, 0, z1]], float)
            Nn = np.tile([0.0, 1.0, 0.0], (4, 1))
            Tn = np.tile([1.0, 0.0, 0.0, 1.0], (4, 1))
            prep.draws.append(R.terrain_draw(P, Nn, Tn, np.zeros((4, 2)), np.array([[0, 1, 2], [0, 2, 3]]), arrays, p3, p4,
                                             "ground plane"))
        info["ground"] = gnd.info()
    if "decals" in layers:
        dus, dn = G.decal_units(fs, pj, fr)
        for unit in dus:
            prep.draws += R.prepare(unit, None, 0.0, 0.0, cam, light_class="world").draws
        info["decals"] = dict(dn, drawn=len(dus))
    extra_pts, placed = [], []
    if "fx" in layers or "units" in layers:
        ux = U.scene_extras(fs, logical, src, fr, R, cam, fx="fx" in layers, objects="units" in layers, log=log)
        prep.draws += ux["draws"]
        extra_pts, placed = ux["lights"], ux["effects"]
        info["units"] = ux["info"]
    info["texel_density"] = texel_density(prep, cam)
    if rig == "vis":
        biome = gnd.ground_biome if gnd else (G._biome_path(sc.biome) if sc.biome else None)
        try:
            rg, L = game_rig(fs, biome, logical if "lights" in layers else None, player, extra_pts if "lights" in layers else (),
                             all(r.get("Outdoors") == "0" for r, _l, _m in rows) if (rows := src.tables.usage(src.key)) else False)
            info["vis"] = L.sources["vis"][0]
            info["lights"] = {"local": len(rg.light.points), "from_effects": len(extra_pts), "per_draw_max": gpu_.MAX_POINTS}
        except (OSError, KeyError, ValueError, AttributeError) as e:
            rig = "game"
            info.setdefault("notes", []).append("no vis file for the biome (%s): the generic game rig" % e)
    if rig != "vis":
        rg = rigmod.resolve(rig)
        pts = preset_lights(fs, logical, LIGHT_GAIN if light_gain is None else light_gain) if "lights" in layers else []
        info["lights"] = {"preset_lights": len(pts), "per_draw_max": gpu_.MAX_POINTS}
        rg = replace(rg, light=replace(rg.light, points=tuple(rg.light.points) + tuple(pts)))
    rg = replace(rg, light=replace(rg.light, floor_clip=0.0))

    if rg.game_bloom():         # its glow is so many pixels wide at the game's zoom: keep that reach on a smaller map
        rg = replace(rg, post=dict(rg.post, bloom=dict(rg.post["bloom"], shrink=round(math.log2(max(SCREEN_SCALE / fr.scale, 1.0))))))
    if fr.screen:
        try:
            rg = replace(rg, post=dict(rg.post, vignette=vignette(fs, size)))
        except (OSError, FileNotFoundError, ValueError) as e:
            info.setdefault("notes", []).append("no vignette (%s)" % e)
    lit = rg if pass_name == "lit" else None
    prep.still = True

    mfx = None
    if lit is not None:
        from .effects import MapEffects, water_draws
        water = water_draws(prep)
        if placed or water:
            mfx = MapEffects(R, fs, cam, rg, placed, water)
            info["effects"] = {"placed": len(placed), "drawn": mfx.drawn, "water": len(water)}

    def draw(at):
        prep.time = float(at)
        return R.render(prep, cam, size, origin, pass_name, None, lit is not None, ss, rig=lit, linear=True,
                        overlay=mfx.overlay(at) if mfx else None)

    def encode(a, over_black):
        """8-bit RGBA; what the map does not cover stays black (no bloom halo there), transparent unless `over_black`."""
        cover = np.round(np.clip(a[..., 3], 0.0, 1.0) * 255.0).astype(np.uint8)
        a[..., 3] = 1.0
        out = gpu_.to_uint8(a, pass_name, None, lit and lit.encode)
        out[cover == 0] = 0
        out[..., 3] = 255 if over_black else cover
        return out

    def shots(times, over_black=False):
        """RGBA frames; the encode (bloom, post LUT) takes far longer than the draw, so it runs on a few threads."""
        if not prep.draws and mfx is None:
            return [np.zeros((size[1], size[0], 4), np.uint8) for _ in times]
        n, out = max(1, min(4, (os.cpu_count() or 2) // 2)), []
        with ThreadPoolExecutor(n) as ex:
            for k in range(0, len(times), n):
                out += ex.map(lambda a: encode(a, over_black), [draw(x) for x in times[k:k + n]])
        return out
    arr = shots([t])[0]
    if frames:
        info["frames"] = shots(list(frames), True)
    img = Image.fromarray(arr, "RGBA")
    if "objects" in layers or "grid" in layers:
        if default_view:
            from . import classic
            opt = classic.Options(layers=({"objects", "labels"} if "objects" in layers else set()) |
                                  ({"grid"} if "grid" in layers else set()))
            classic.overlay(img, src, fr, opt)
        else:
            info.setdefault("notes", []).append("object / grid overlays are drawn only at the game angles")
    info.update({"time": float(t), "size": list(size), "origin_px": list(origin), "camera": {"el": el, "az": az, "k": cam.k},
                 "placements": len(pl), "placements_in_preset": len(sc.placements), "draws": len(prep.draws),
                 "skipped_components": sc.skipped, "biome": sc.biome,
                 "notes": info.get("notes", []) + list(prep.notes[:20]) + (sorted(set(mfx.notes + mfx.fxr.notes))[:20] if mfx else []) +
                 ["approximate: ground splat (no path masks, grass, clutter), decals flat on the ground, "
                  "no shadows; light rig %s" % rig],
                 "seconds": round(time.time() - t0, 2), "adapter": dict(getattr(R.adapter, "info", {}) or {})})
    if log:
        log("hd %s: %dx%d px, %d placements, %.1f s" % (src.key, size[0], size[1], len(pl), info["seconds"]))
    return img, info


def entities_near(fs, logical: str, cx: float, cy: float, near: float = 0.0) -> list:
    """Preset entities whose origin lies on cell (cx, cy) (or within `near` cells of it): index, name, components,
    model, prefab, transform."""
    d = preset._read_json(fs, logical)
    out = []
    lo_x, hi_x = (cx - near) * 10.0, (cx + 1 + near) * 10.0
    lo_z, hi_z = (cy - near) * 10.0, (cy + 1 + near) * 10.0
    for i, ent in enumerate(d.get("entities", [])):
        c = {k["type"]: k for k in ent.get("components", [])}
        td = c.get("TransformDefinitionComponent")
        if not td:
            continue
        p = td.get("position") or {}
        x, z = float(p.get("x", 0)), float(p.get("z", 0))
        if not (lo_x <= x < hi_x and lo_z <= z < hi_z):
            continue
        e = {"index": i, "name": ent.get("name"), "id": ent.get("id"), "components": sorted(c),
             "position": [x, float(p.get("y", 0)), z], "cell": [x / 10.0, z / 10.0],
             "orientation": td.get("orientation"), "scale": td.get("scale")}
        if "ModelDefinitionComponent" in c:
            e["model"] = c["ModelDefinitionComponent"].get("filename")
        if "PrefabPlacementDefinitionComponent" in c:
            e["prefab"] = c["PrefabPlacementDefinitionComponent"].get("prefab")
        if "WallTransparencyComponent" in c:
            e["wall"] = True
        for lt in ("PointLightDefinitionComponent", "SpotLightDefinitionComponent"):
            if lt in c:
                e["light"] = {k: v for k, v in c[lt].items() if k not in ("type", "name")}
        out.append(e)
    return out
