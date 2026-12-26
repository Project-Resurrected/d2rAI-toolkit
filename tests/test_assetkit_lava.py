"""LavaMaterial (ps_lava_p) in map renders: texture format 57, the material's parameters, the uniform packing, point-light
cones, the culling of room-sized surfaces, and with a GPU (HDFX_GPU_TESTS=1) the flow, the crust and the shoreline."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from unittest.mock import patch

try:
    import numpy as np
    import PIL  # noqa: F401
    import scipy  # noqa: F401
except ImportError as e:
    raise unittest.SkipTest("assetkit needs numpy, Pillow and scipy (assetkit/requirements.txt): %s" % e)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assetkit.formats import d2r_texture as dt  # noqa: E402
from assetkit.view import camera, gpu, gr2, sheets  # noqa: E402
from assetkit.view.mapview import frame, hd  # noqa: E402

LAYER = {"IsNoiseInverted": 0, "HeightBlendThreshold": 0.05, "NoiseScale": 0.2, "NoiseTilingOffset": 0.0, "HeightBias": 0.2,
         "NormalIntensity": 1.0, "EmissiveIntensity": 60.0, "FlowIntensity": 1.5, "FlowSpeed": 1.75, "TextureScale": 1.5}
LAVA = {"LavaFlowNormalIntensity": 1.0, "LavaFlowNormalSpeed": 0.3, "LavaFlowTextureScale": 1.0, "LavaFlowIntensity": 2.0,
        "LavaFlowDirection": np.pi / 2, "LavaEmissiveIntensity": 5.0, "LavaShorelineThresholdHard": 0.1,
        "LavaShorelineThresholdSoft": 2.2, "layers": [dict(LAYER, HeightBias=1.0), LAYER, dict(LAYER, EmissiveIntensity=2.0)]}


class Tree(dict):
    """A Granny object as gr2 reads it: fields in `f`, `get`."""
    @property
    def f(self):
        return self


class Cpu(unittest.TestCase):
    def test_format_57_is_bc1(self):
        block = bytes([0x00, 0xF8, 0x00, 0x00, 0, 0, 0, 0])            # colour 0 = 565 red, every index 0
        np.testing.assert_array_equal(dt.decode(57, 4, 4, block), np.tile(np.uint8([255, 0, 0, 255]), (4, 4, 1)))

    def test_material_params(self):
        ed = Tree(technique="LavaMaterial", LavaConstants=Tree({k: v for k, v in LAVA.items() if k != "layers"}),
                  LavaLayerConstants=[Tree(x) for x in LAVA["layers"]])
        got = gr2.material_params({"ExtendedData": SimpleNamespace(obj=ed)})["lava"]
        self.assertEqual(got, LAVA)

    def test_pack(self):
        u = gpu.pack_lava(LAVA, 3.0, 50.0).reshape(-1, 4)
        self.assertEqual(u.size, gpu.LAVA_FLOATS)
        np.testing.assert_allclose(u[0, :2], [3.0, 50.0])
        np.testing.assert_allclose(u[1], [0.04, 0.3, 1.0, 5.0], rtol=1e-6)
        np.testing.assert_allclose(u[2], [0.0, 2.0, 0.1, 2.2], atol=1e-6)                 # intensity x (cos, sin)
        np.testing.assert_allclose(u[6:9], [[0.05, 0.2, 0.0, 0.2], [0, 1, 60, 1.5], [1.5, 1.75, 0, 0]], rtol=1e-6)

    def test_same_size_drops_mips(self):
        a = [np.full((n, n, 4), n, np.uint8) for n in (8, 4, 2)]
        out = gpu.same_size([a, a[1:]])
        self.assertEqual([m.shape[0] for m in out[0]], [4, 2])

    def test_point_extras(self):
        u = gpu.pack_point_extras([{"specular": 0.0}, {"spot": {"dir": (0, -1, 0), "cone": 0.5}}]).reshape(-1, 4)
        np.testing.assert_allclose(u[:4], [[0, 0, 0, 0], [1, 0, 0, 0], [0, -1, 0, 0.5], [0, 1, 0, 0]])

    def test_room_surface_is_not_culled_by_its_pivot(self):
        fr = frame.Frame(18, 18, 20, 20, 1.0)
        place = lambda m, x: SimpleNamespace(kind="prop", wall=False, model=m, matrix=np.array(   # noqa: E731
            [[1, 0, 0, x], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1.0]]))
        sc = SimpleNamespace(placements=[place("a/lava_river.model", 0), place("a/lava_river.model", 5000), place("a/rock.model", 0)])
        with patch.object(hd, "ground_box", lambda fs, m: [(0, 0), (250, 0), (0, 250), (250, 250)]):
            got = hd.select(sc, fr, {"props"}, fs=object())
        self.assertEqual(got, sc.placements[:1])

    def test_webp_keeps_real_time(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            fr = [np.full((8, 8, 3), 60 * i, np.uint8) for i in range(4)]
            p = sheets.write_anim(fr, Path(d) / "c.webp", 20)
            with Image.open(p) as im:
                total = 0
                for i in range(im.n_frames):
                    im.seek(i)
                    im.load()
                    total += im.info["duration"]
        self.assertEqual(total, 200)


def _adapter():
    try:
        import wgpu
        return wgpu.gpu.request_adapter_sync(power_preference="high-performance") is not None
    except Exception:  # noqa: BLE001
        return False


class GameScreen(unittest.TestCase):
    def test_player_pixel_and_cells(self):
        from assetkit.view.mapview import frame
        fr = frame.screen_frame(16, 18, 40, 24)
        self.assertEqual(fr.size, (1920, 1080))
        np.testing.assert_allclose(fr.px(16, 18), (960, 525))
        np.testing.assert_allclose(np.subtract(fr.px(17, 18), fr.px(16, 18)), (144, 72))      # the 1080p capture's cell step
        self.assertEqual((fr.x0, fr.y0, fr.x1, fr.y1), (9, 11, 23, 23))                       # its corners, cut to the map

    def test_bloom_keeps_its_reach_on_a_smaller_picture(self):
        from assetkit.view import tone
        v = np.zeros((512, 512, 3), np.float32)
        v[224:288, 224:288] = 8.0
        big = tone.game_bloom(v, store=None).reshape(128, 4, 128, 4, 3).mean((1, 3))
        small = v.reshape(128, 4, 128, 4, 3).mean((1, 3))
        at = np.s_[64, [64, 80, 88, 96, 104], 0]                    # the middle of the light, then away from it
        kept, wide = (np.abs(tone.game_bloom(small, store=None, shrink=k)[at] - big[at]) / big.max() for k in (2, 0))
        self.assertLess(kept.max(), 0.01)
        self.assertGreater(wide[0], 0.3)
        self.assertGreater(wide[-1], 0.006)

    def test_command_line(self):
        from assetkit.view.mapview import api, cli
        with mock.patch.object(api, "render_hd", return_value={}) as hd, mock.patch.object(api, "render_sheet", return_value={}) as sheet, \
                mock.patch("builtins.print"):
            cli.main(["hd", "act1/x", "--screen", "3,4.5"])
            cli.main(["sheet", "act1/x"])
        self.assertEqual(hd.call_args.kwargs["screen"], (3.0, 4.5))
        self.assertNotIn("screen", sheet.call_args.kwargs)

    def test_vignette_dims_scene_and_bloom_before_the_tone(self):
        from assetkit.view import rig
        r = rig.Rig(tone="lut", post={"bloom": {"cutoff": 1.0, "intensity": 1.0}})
        im = np.full((16, 16, 4), 0.2, np.float32)
        im[..., 3] = 1.0
        half = rig.Rig(tone="lut", post=dict(r.post, vignette=np.full((16, 16, 1), 0.5)))
        dim = im * np.float32([0.5, 0.5, 0.5, 1.0])
        np.testing.assert_allclose(half.encode_image(im)[0], r.encode_image(dim)[0], atol=1e-6)


class PlacedEffects(unittest.TestCase):
    def draw(self, x, name="0:billboard", renderer=0):
        from assetkit.fx.render import FxDraw
        v = np.zeros((3, 62), np.float32)
        v[:, 0], v[:, 3] = x, 7.0
        return FxDraw("billboard", renderer, "l", None, v, name=name)

    def test_copies_become_one_draw_back_to_front(self):
        from assetkit.view.mapview import effects
        cam = camera.OrthoCamera(camera.GAME_EL, camera.GAME_AZ, 10.0)
        a, b = self.draw(0.0), self.draw(1.0)
        near, far = sorted(([0, 0, 0], [100, 0, 100]), key=lambda p: -cam.depth(np.array(p, float)))
        out = effects.merge(cam, [([a, self.draw(5.0, "1:billboard", 1)], np.array([near, far], float)), ([b], np.array([near], float))])
        self.assertEqual([(d.renderer, len(d.verts)) for d in out], [(0, 9), (1, 6)])
        self.assertEqual(out[0].verts[0, 0], far[0])                        # the far copy first
        self.assertEqual(set(out[0].verts[:, 3]), {7.0})                    # only the place changes
        self.assertEqual(a.verts[0, 0], 0.0)

    def test_advance_goes_forward_only(self):
        from assetkit.view.mapview import effects
        s = SimpleNamespace(t=0.0, max_dt=1 / 30, log=[])
        s.step = lambda dt: (s.log.append((round(dt, 3), round(s.max_dt, 3))), setattr(s, "t", s.t + dt))
        for to in (14.0, 14.1, 3.0):
            effects.advance(s, to)
        self.assertEqual(s.log, [(12.0, 0.1), (2.0, 0.033), (0.1, 0.033), (0.0, 0.033)])

    def test_water_leaves_the_scene_and_is_drawn_first(self):
        from assetkit.view.mapview import effects
        tri = np.array([[[0, 0, 0], [0, 0, 9], [9, 0, 0]]], float)
        water = SimpleNamespace(world=tri, water=(SimpleNamespace(name="pond", maps={"NormalTexture": "n.texture"}),
                                                  {"ShallowAlbedo": (0.2, 0.2, 0.2)}, np.tile([0.0, 1, 0], (1, 3, 1)), np.zeros((1, 3, 2))))
        rock = SimpleNamespace(world=tri, water=None)
        prep = SimpleNamespace(draws=[water, rock])
        wet = effects.water_draws(prep)
        self.assertEqual(prep.draws, [rock])
        self.assertEqual([(d.entry, d.name, len(d.verts)) for d in wet], [("fs_water", "pond", 3)])
        np.testing.assert_allclose(wet[0].verts[:, :3], tri[0])
        light = gpu.Light(points=({"pos": (0, 0, 0), "radius": 5.0, "color": [np.pi, 0.0, 2 * np.pi]},))
        with mock.patch("assetkit.fx.render.FxRenderer", mock.Mock()), mock.patch("assetkit.fx.render.Post", lambda rig: None):
            fx = effects.MapEffects(None, None, None, SimpleNamespace(light=light), [], wet)
        ov = fx.overlay(1.5)
        self.assertIs(ov.draws[0], wet[0])
        self.assertEqual(wet[0].time, 1.5)
        np.testing.assert_allclose(ov.light.points[0]["color"], [1, 0, 2])       # game units -> the effect shaders' / pi
        self.assertEqual(light.points[0]["color"][0], np.pi)


@unittest.skipUnless(os.environ.get("HDFX_GPU_TESTS") == "1" and _adapter(), "GPU tests: set HDFX_GPU_TESTS=1")
class Gpu(unittest.TestCase):
    def render(self, R, lava, t=0.0, floor=None):
        rng = np.random.default_rng(1)
        flat = lambda *c: SimpleNamespace(mips=[np.full((8, 8, 4), c, np.uint8)], srgb=False, logical="")   # noqa: E731
        rgba = lambda a: SimpleNamespace(mips=[a.astype(np.uint8)], srgb=False, logical="")   # noqa: E731
        hot = np.dstack([np.full((8, 8), 255), rng.integers(0, 255, (8, 8)), np.zeros((8, 8)), np.full((8, 8), 200)])
        tx = {"LavaFlowTexture": flat(255, 128, 0, 255)}
        for s, alb in (("", rgba(hot)), ("2", flat(30, 0, 0, 0)), ("Top", flat(5, 5, 5, 0))):
            tx.update({"AlbedoTexture" + s: alb, "NormalTexture" + s: flat(255, 128, 0, 128),
                       "ORMTexture" + s: flat(255, 200, 0, 255 if not s else 0), "MaskTexture" + s: flat(100, 0, 0, 255)})
        quad = np.array([[-20, 0, -20], [20, 0, -20], [20, 0, 20], [-20, 0, 20]], float)
        up, tan = np.tile([0.0, 1, 0], (4, 1)), np.tile([1.0, 0, 0, 1], (4, 1))
        tris = np.array([[0, 1, 2], [0, 2, 3]])
        mesh = gr2.Mesh("lava", quad, up, tan, np.zeros((4, 2)), tris, {}, [])
        prep = gpu.Prepared([], time=t)
        part = SimpleNamespace(layers=[], name="lava")
        R._prepare_draw(prep, part, mesh, tris, tx, {"lava": lava}, quad, up, tan, 1.0, "world")
        if floor is not None:
            m2 = gr2.Mesh("floor", quad, up, tan, np.zeros((4, 2)), tris, {}, [])
            R._prepare_draw(prep, part, m2, tris, {"AlbedoTexture": flat(0, 0, 0, 255)}, {}, quad + [0, floor, 0], up, tan, 1.0, "world")
        cam = camera.OrthoCamera(30, 45, 6.0)
        light = gpu.Light(ambient=(0, 0, 0), key_col=(0, 0, 0), env_col=(0, 0, 0), floor_clip=0.0)
        return R.render(prep, cam, (96, 64), (48, 32), light=light, linear=True)[24:40, 32:64, :3]

    def test_normal_map_green_points_up_the_texture(self):
        # ps_models_p: x T + y (T x N) w + z N. A quad on the ground, u along +x, v along +z (w (N x T) = +z: w -1)
        flat = lambda *c: SimpleNamespace(mips=[np.full((8, 8, 4), c, np.uint8)], srgb=False, logical="")   # noqa: E731
        quad = np.array([[-20, 0, -20], [20, 0, -20], [20, 0, 20], [-20, 0, 20]], float)
        up, tan = np.tile([0.0, 1, 0], (4, 1)), np.tile([1.0, 0, 0, -1], (4, 1))
        tris = np.array([[0, 2, 1], [0, 3, 2]])
        mesh = gr2.Mesh("m", quad, up, tan, quad[:, [0, 2]] / 40 + 0.5, tris, {}, [])
        R, prep = gpu.Renderer(msaa=1), gpu.Prepared([])
        R._prepare_draw(prep, SimpleNamespace(layers=[], name="m"), mesh, tris,
                        {"NormalTexture": flat(255, 204, 0, 128), "AlbedoTexture": flat(128, 128, 128, 255)}, {}, quad, up, tan, 1.0, "world")
        n = R.render(prep, camera.OrthoCamera(30, 45, 6.0), (96, 64), (48, 32), "normals", light=gpu.Light(floor_clip=0.0), linear=True)[32, 48, :3]
        np.testing.assert_allclose(n * 2 - 1, (0.0, 0.8, -0.6), atol=0.03)      # green 0.6: towards -z, up the texture

    def test_ambient_fades_away_from_the_lights_inside(self):
        flat = lambda *c: SimpleNamespace(mips=[np.full((8, 8, 4), c, np.uint8)], srgb=False, logical="")   # noqa: E731
        quad = np.array([[-20, 0, -20], [20, 0, -20], [20, 0, 20], [-20, 0, 20]], float)
        up, tan = np.tile([0.0, 1, 0], (4, 1)), np.tile([1.0, 0, 0, -1], (4, 1))
        tris = np.array([[0, 2, 1], [0, 3, 2]])
        mesh = gr2.Mesh("m", quad, up, tan, np.zeros((4, 2)), tris, {}, [])
        R, prep = gpu.Renderer(msaa=1), gpu.Prepared([])
        R._prepare_draw(prep, SimpleNamespace(layers=[], name="m"), mesh, tris, {"AlbedoTexture": flat(128, 128, 128, 255)}, {},
                        quad, up, tan, 1.0, "world")
        lamp = {"pos": (-15.0, 3.0, 15.0), "radius": 8.0, "color": [40.0] * 3, "atten": -2.0}      # screen left
        got = {}
        for near in (False, True):
            light = gpu.Light(floor_clip=0.0, points=(lamp,), game={"dirs": [], "exposure": 0.073, "sh": [[3.0] * 3] + [[0.0] * 3] * 8,
                                                                    "ibl": {"intensity": 1.0, "near_lights": near}})
            got[near] = R.render(prep, camera.OrthoCamera(30, 45, 2.0), (96, 64), (48, 32), light=light, linear=True)[32, :, 0]
        lit, far = int(np.argmax(got[False])), 60
        self.assertAlmostEqual(got[True][lit] / got[False][lit], 1.0, delta=0.05)
        self.assertGreater(got[False][far], 0.01)
        self.assertLess(got[True][far], 0.1 * got[False][far])

    def test_flow_shore_and_msaa(self):
        lava = dict(LAVA, layers=[dict(LAVA["layers"][0]), dict(LAYER, HeightBias=0.2, EmissiveIntensity=0.0),
                                  dict(LAYER, HeightBias=0.0, EmissiveIntensity=0.0)])
        for msaa in (1, 4):
            with self.subTest(msaa=msaa):
                R = gpu.Renderer(msaa=msaa)
                a = self.render(R, lava)
                self.assertGreater(a.mean(), 1.0)                                       # emissive, without any light
                np.testing.assert_array_equal(a, self.render(R, lava))
                self.assertGreater(np.abs(a - self.render(R, lava, t=1.0)).max(), 1.0)  # it flows
                shore = self.render(R, lava, floor=-0.4)
                self.assertLess(shore.mean(), 0.8 * a.mean())                           # dark crust over shallow ground


if __name__ == "__main__":
    unittest.main()
