"""A map's placed particle effects (VfxDefinitionComponent of the preset, its prefabs and its objects), run by the effects
VM (fx/sim.py) and drawn by the effects renderer (fx/render.py) over the finished map.

A lava room places over 200 copies of two effects, so a copy does not get its own simulation: each effect file (per
rotation) runs under up to SEEDS seeds (fewer for one of many renderers) and the copies share them, moved to their places and merged into one draw per
renderer. Water surfaces go the same way. The effects have run WARM seconds (large ones 3) when the scene clock is 0:
a splash waits up to 10 s before its first drop.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np

SEEDS, WARM = 12, 14.0
REACH = 40.0            # world units around a placement kept inside the depth range


def merge(cam, parts) -> list:
    """One FxDraw per (renderer, mesh) out of `parts` [(draws of one simulation, (n, 3) places)], copies back to front."""
    rows = {}
    for draws, places in parts:
        for d in draws:
            for p in places:
                v = d.verts.copy()
                v[:, :3] += p
                rows.setdefault((d.renderer, d.name), (d, []))[1].append((float(cam.depth(v[:, :3].mean(0))), v))
    return [replace(d, verts=np.concatenate([v for _z, v in sorted(vs, key=lambda x: x[0])]), gpu={})
            for d, vs in rows.values()]


def water_draws(prep) -> list:
    """The WaterMaterial draws of a prepared map, taken out of it, as FxDraws of the game's water shader (fx/render.py
    water_material, fs_water: it needs the finished scene's depth under the surface)."""
    from ...fx import packers as pk
    from ...fx.render import FxDraw, Material, water_material
    wet = [d for d in prep.draws if d.water]
    prep.draws = [d for d in prep.draws if not d.water]
    out = []
    for d in wet:
        mesh, params, nrm, uv = d.water
        n = len(d.world)
        v = pk.pack_mesh(d.world.reshape(-1, 3), nrm.reshape(-1, 3), uv.reshape(-1, 2), np.arange(3 * n).reshape(-1, 3),
                         np.eye(4)[None], pk.particle_block({}, 1, "standard"))
        mat = water_material(Material(family="standard", blend=3), mesh, params)
        out.append(FxDraw("mesh", -1, "water", mat, v, entry=mat.entry, name=mesh.name))
    return out


def advance(sim, to: float):
    """Run a simulation on to time `to` (never back: hd.render draws its times in order): 0.1 s steps up to the last 2 s,
    those at the renderer's own step."""
    if to - sim.t > 2.0:
        fine, sim.max_dt = sim.max_dt, 0.1
        sim.step(to - 2.0 - sim.t)
        sim.max_dt = fine
    sim.step(max(to - sim.t, 0.0))


class MapEffects:
    """`placed`: [(effect logical path, 4x4 world transform)]; `water`: water_draws. overlay(t) -> gpu.Renderer.render's overlay at scene time t."""

    def __init__(self, R, fs, cam, rig, placed, water=()):
        from ...fx import rspec
        from ...fx.render import FxRenderer, Post
        from ..fxcli import make_sim
        self.cam, self.notes, self.water = cam, [], list(water)
        # the effect shaders take light colours with Lambert's 1 / pi in them, the map's are the game's own
        self.light = replace(rig.light, points=tuple(dict(p, color=[c / np.pi for c in p["color"]]) for p in rig.light.points))
        self.fxr = FxRenderer(R, fs, Post(rig))
        groups = {}
        for path, M in placed:
            M = np.asarray(M, float)
            groups.setdefault((path, tuple(np.round(M[:3, :3], 3).ravel())), []).append(M)
        self.groups, self.drawn = [], 0
        for (path, _turn), Ms in groups.items():
            try:
                data = fs.read(path)
                effect = rspec.load(data)
                turn = np.eye(4, dtype=np.float32)
                turn[:3, :3] = Ms[0][:3, :3]
                n = min(SEEDS, len(Ms), max(2, 48 // max(len(effect.renderers), 1)))
                lead = WARM if len(effect.renderers) <= 6 else 3.0      # a candle stand of 22 renderers burns at once
                sims = [make_sim(data, k, turn) for k in range(n)]
                for s in sims:
                    advance(s, lead)
            except Exception as e:              # noqa: BLE001 - one broken effect must not stop the map
                self.notes.append("effect %s not run (%s)" % (path.rsplit("/", 1)[-1], repr(e)[:100]))
                continue
            at = np.array([M[:3, 3] for M in Ms])
            self.groups.append((effect, turn, lead, [(s, at[k::n]) for k, s in enumerate(sims)]))
            self.drawn += len(Ms)
        P = np.concatenate([at for *_g, vs in self.groups for _s, at in vs]) if self.groups else np.zeros((0, 3))
        self.box = np.concatenate([P - REACH, P + REACH] + [d.points() for d in self.water])

    def overlay(self, t: float):
        from ...fx.render import FxOverlay, sort_draws
        draws = []
        for d in self.water:
            d.time = float(t)
        for effect, turn, lead, variants in self.groups:
            parts = []
            for s, at in variants:
                advance(s, lead + t)
                ds = self.fxr.prepare(effect, s.state(), self.cam, turn)
                if any(d.decal_rec is not None for d in ds):
                    self.notes.append("ground decals of effects are not drawn")
                parts.append(([d for d in ds if d.decal_rec is None], at))
            draws += merge(self.cam, parts)
        ov = FxOverlay(self.fxr, self.water + sort_draws(draws, self.cam), self.fxr.post)
        ov.light = self.light
        ov.points = lambda: self.box            # the same depth range in every frame of a clip
        return ov
