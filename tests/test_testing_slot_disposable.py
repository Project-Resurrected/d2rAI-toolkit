"""Disposable slots (#687): slot installs replace the mod in place, keep no full-mod backup, never enter a junction,
leave the mod untouched on a refusal and recover a failed install from the build. No game."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "testing"))

import game_slots as gs  # noqa: E402
import release_install as ri  # noqa: E402
import slot_install as si  # noqa: E402
import testing_config as tc  # noqa: E402
from modkit import install as mi  # noqa: E402


def tree(d: Path) -> dict:
    """Every file under d with its bytes, and every link as its target, never entering a link."""
    out = {}
    for p in mi.walk(d):
        rel = p.relative_to(d).as_posix()
        if mi.is_link(p):
            out[rel] = ("link", os.path.normcase(os.path.realpath(p)))
        elif p.is_file():
            out[rel] = p.read_bytes()
    return out


def junction(link: Path, target: Path) -> None:
    import _winapi
    link.parent.mkdir(parents=True, exist_ok=True)
    _winapi.CreateJunction(str(target), str(link))


class DisposableSlotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = t = Path(tmp.name)
        self.cfg = tc.Config({"game": {"install_dir": f"{t.as_posix()}/install", "slots_dir": f"{t.as_posix()}/slots",
                                       "slot_count": 3, "disposable_slots": True},
                              "mod": {"folder": "MyMod"}, "saves": {"root": f"{t.as_posix()}/saves"},
                              "runs": {"dir": f"{t.as_posix()}/runs"}}, base_dir=tmp.name)
        for n in (2, 3):
            Path(self.cfg.slot_dir(n)).mkdir(parents=True)
            Path(self.cfg.slot_dir(n), "D2R.exe").write_text("")
        gs.acquire(self.cfg, 3, "lane", pid=0)
        self.live = Path(self.cfg.mod_dir(3))
        self.data = self.live / "MyMod.mpq/data"
        save = Path(self.cfg.save_dir(3))
        save.mkdir(parents=True)
        (save / "Hero.d2s").write_bytes(b"\x55\xaa\x55\xaa hero")
        for p in (mock.patch.object(gs, "slot_processes", return_value=[]),
                  mock.patch.object(tc, "load", return_value=self.cfg),
                  mock.patch.dict(os.environ, {"MODKIT_RUN": "lane"})):
            p.start()
            self.addCleanup(p.stop)

    def build(self, name: str, files: dict) -> Path:
        project = self.t / name
        for rel, text in files.items():
            (project / "out/data" / rel).parent.mkdir(parents=True, exist_ok=True)
            (project / "out/data" / rel).write_text(text)
        (project / "mod.json").write_text(json.dumps({"name": "MyMod", "savepath": "MyMod/"}))
        return project

    def install(self, project: Path) -> int:  # as PD2R's install.ps1 calls it: with --rollback
        return si.main(["--slot", "3", "--rollback", str(project)])

    def siblings(self) -> list[str]:
        return sorted(p.name for p in self.live.parent.iterdir())

    def keep_saves(self):
        save = Path(self.cfg.save_dir(3), "Hero.d2s")
        self.assertEqual(save.read_bytes(), b"\x55\xaa\x55\xaa hero")

    @unittest.skipUnless(os.name == "nt", "junctions are Windows only")
    def test_two_successive_builds_replace_in_place_through_nested_junctions(self):
        shared = self.t / "shared-cache"  # a shared cache with a junction of its own into a second cache
        (shared / "model/a.model").parent.mkdir(parents=True)
        (shared / "model/a.model").write_text("shared model")
        (self.t / "deep-cache/t.texture").parent.mkdir(parents=True)
        (self.t / "deep-cache/t.texture").write_text("deep texture")
        junction(shared / "texture", self.t / "deep-cache")
        cache_before = tree(shared), tree(self.t / "deep-cache")

        def link_caches():  # what a mod's own install step does after the toolkit's install
            junction(self.data / "hd/env/model/shared", shared)
            junction(self.data / "hd/env/texture/shared", self.t / "deep-cache")

        a = self.build("build-a", {"global/excel/a.txt": "A", "hd/env/model/own.model": "A model"})
        b = self.build("build-b", {"global/excel/b.txt": "B", "hd/env/model/own.model": "B model"})
        (self.data / "global/old.txt").parent.mkdir(parents=True)
        (self.data / "global/old.txt").write_text("installed before")
        link_caches()
        for project in (a, b):
            self.assertEqual(self.install(project), 0)
            self.assertEqual(tree(self.data), tree(project / "out/data"))  # exactly the build, links removed as links
            self.assertEqual(self.siblings(), ["MyMod"])  # no backup, no renamed-aside folder
            self.assertEqual((tree(shared), tree(self.t / "deep-cache")), cache_before)
            link_caches()
        self.assertFalse(list(Path(self.cfg.run_dir("lane")).glob("slot-3-rollback.json")))
        self.assertEqual(json.loads((self.live / "modinfo.json").read_text())["savepath"], self.cfg.save_name(3) + "/")
        self.keep_saves()

    def test_failed_preflight_leaves_the_installed_mod_untouched(self):
        good = self.build("good", {"global/a.txt": "good"})
        self.assertEqual(self.install(good), 0)
        before = tree(self.live)
        no_plugin = self.build("no-plugin", {"global/a.txt": "new"})
        (no_plugin / "mod.json").write_text(json.dumps({"name": "MyMod", "plugins": ["plugin/missing.dll"]}))
        unbuilt = self.t / "unbuilt"
        unbuilt.mkdir()
        (unbuilt / "mod.json").write_text(json.dumps({"name": "MyMod"}))
        bad_ns = self.build("bad-ns", {"global/a.txt": "new"})
        (bad_ns / "mod.json").write_text(json.dumps({"name": "MyMod", "namespace": 7}))
        for project in (no_plugin, unbuilt, bad_ns):
            with self.subTest(project.name):
                self.assertEqual(self.install(project), 2)
                self.assertEqual(tree(self.live), before)
                self.assertEqual(self.siblings(), ["MyMod"])
        self.assertEqual(gs.lock_info(self.cfg, 3).owner, "lane")

    @unittest.skipUnless(os.name == "nt", "junctions are Windows only")
    def test_a_link_on_any_written_path_is_refused_before_anything_changes(self):
        project = self.build("good", {"global/a.txt": "good"})
        dll = project / "plugin/my.dll"
        dll.parent.mkdir()
        dll.write_bytes(b"MZ")
        (project / "mod.json").write_text(json.dumps({"name": "MyMod", "plugins": ["plugin/my.dll"]}))
        self.assertEqual(self.install(project), 0)
        shared = self.t / "shared"
        shared.mkdir()
        for rel in ("d2rloader", "d2rloader/plugins", "d2rloader/config", "MyMod.mpq"):
            with self.subTest(rel):
                real, aside = self.live / rel, self.live / (rel + ".real")
                real.rename(aside)
                junction(real, shared)
                before = tree(self.live), tree(shared)
                self.assertEqual(self.install(project), 2)
                self.assertEqual((tree(self.live), tree(shared)), before)
                os.rmdir(real)  # the junction only
                aside.rename(real)

    def test_closeout_keeps_the_tested_build_and_creates_nothing(self):
        import slot_finish as sf
        project = self.build("good", {"global/a.txt": "good"})
        self.assertEqual(self.install(project), 0)
        before = tree(self.live)
        self.assertEqual(sf.main(["--slot", "3", "--sha", "a" * 40, "--kind", "candidate", "--evidence", "ok"]), 0)
        self.assertEqual(tree(self.live), before)
        self.assertEqual(self.siblings(), ["MyMod"])
        self.assertIsNone(gs.lock_info(self.cfg, 3))
        self.keep_saves()

    def test_failed_activation_is_reported_and_recovered_from_the_build(self):
        old = self.build("old", {"global/a.txt": "old", "global/gone.txt": "old"})
        self.assertEqual(self.install(old), 0)
        new = self.build("new", {"global/a.txt": "new", "global/b.txt": "new", "global/c.txt": "new"})
        real_copy, calls = mi.shutil.copy2, []

        def flaky(s, d):
            calls.append(d)
            if len(calls) == 2:
                raise PermissionError(13, "in use", str(d))
            return real_copy(s, d)

        with mock.patch.object(mi.shutil, "copy2", flaky):
            with self.assertRaisesRegex(gs.SlotError, "stopped part way.*stays locked.*run slot_install.py again"):
                si.install(self.cfg, 3, str(new), owner="lane", rollback=True)
        self.assertEqual(self.siblings(), ["MyMod"])
        self.assertEqual(gs.lock_info(self.cfg, 3).owner, "lane")  # still the lane's slot
        self.assertEqual(self.install(new), 0)  # recovery: the same verified build again
        self.assertEqual(tree(self.data), tree(new / "out/data"))
        self.keep_saves()

    def test_a_busy_or_unowned_slot_is_refused(self):
        good = self.build("good", {"global/a.txt": "good"})
        self.assertEqual(self.install(good), 0)
        before = tree(self.live)
        new = self.build("new", {"global/a.txt": "new"})
        with mock.patch.object(gs, "slot_processes", return_value=[(1, "D2R.exe")]):
            with self.assertRaisesRegex(ri.ReleaseError, "running game"):
                si.install(self.cfg, 3, str(new), owner="lane")
        for owner in ("other-lane", None):
            with mock.patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ri.ReleaseError, "not locked"):
                si.install(self.cfg, 3, str(new), owner=owner)
        with self.assertRaisesRegex(ri.ReleaseError, "slot 1"):
            si.install(self.cfg, 1, str(new), owner="lane")
        self.assertEqual(tree(self.live), before)
        self.assertEqual(self.siblings(), ["MyMod"])

    def test_without_disposable_slots_rollback_still_renames(self):  # other projects' behaviour is unchanged
        self.cfg.data["game"]["disposable_slots"] = False
        self.assertEqual(self.install(self.build("a", {"global/a.txt": "a"})), 0)
        self.assertEqual(self.install(self.build("b", {"global/a.txt": "b"})), 0)
        self.assertEqual(len([n for n in self.siblings() if n.startswith("MyMod.pre-test-")]), 1)

    def test_disposable_slots_must_be_a_bool(self):
        with self.assertRaisesRegex(tc.ConfigError, "disposable_slots"):
            tc.Config({"game": {"disposable_slots": "yes"}}, base_dir=str(self.t))


if __name__ == "__main__":
    unittest.main()
