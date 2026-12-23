"""Tests for modkit/install.py's changed-files-only install (run: python -m unittest discover tests)."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modkit import install as mi  # noqa: E402


def write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


class SyncTests(unittest.TestCase):
    def test_writes_only_what_differs_and_removes_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dest = Path(tmp) / "src", Path(tmp) / "dest"
            write(src / "a.txt", "same")
            write(src / "sub" / "b.txt", "new")
            dest.mkdir()
            shutil.copy2(src / "a.txt", dest / "a.txt")  # same size and time: kept
            write(dest / "sub" / "b.txt", "old")  # same size, other time: rewritten
            st = (src / "sub" / "b.txt").stat()  # back-to-back writes can share a timestamp (#574): set it apart
            os.utime(dest / "sub" / "b.txt", ns=(st.st_atime_ns, st.st_mtime_ns - 1_000_000_000))
            write(dest / "gone" / "c.txt", "stale")
            self.assertEqual(mi.sync(src, dest), 1)
            self.assertEqual((dest / "sub" / "b.txt").read_text(), "new")
            self.assertFalse((dest / "gone").exists())
            self.assertEqual(mi.sync(src, dest), 0)


class InstallTests(unittest.TestCase):
    def test_reinstall_keeps_files_outside_the_mod_and_rewrites_only_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            proj, game = tmp / "proj", tmp / "game"
            write(proj / "mod.json", json.dumps({"name": "M", "plugins": []}))
            write(proj / "out" / "data" / "global" / "excel" / "a.txt", "1")
            write(game / "D2R.exe", "")
            write(game / "data" / "base.txt", "base game")
            with mock.patch.object(mi, "game_running", lambda: False), \
                    mock.patch.object(mi, "configured_slot", lambda g: None):
                self.assertIn("(1 written", mi.install(proj, game))
                data = game / "mods" / "M" / "M.mpq" / "data"
                stamp = (data / "global" / "excel" / "a.txt").stat().st_mtime_ns
                time.sleep(0.05)
                write(proj / "out" / "data" / "b.txt", "2")
                (proj / "out" / "data" / "global" / "excel" / "a.txt").touch()  # a rebuilt file: new time, rewritten
                write(data / "stale.txt", "from an older build")
                self.assertIn("(2 written", mi.install(proj, game))
            self.assertGreater((data / "global" / "excel" / "a.txt").stat().st_mtime_ns, stamp)
            self.assertEqual((data / "b.txt").read_text(), "2")
            self.assertFalse((data / "stale.txt").exists(), "a file the build no longer has is removed")
            self.assertTrue((game / "mods" / "M" / "modinfo.json").is_file())
            self.assertEqual((game / "data" / "base.txt").read_text(), "base game")

    def test_an_unchanged_reinstall_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            proj, game = tmp / "proj", tmp / "game"
            write(proj / "mod.json", json.dumps({"name": "M", "plugins": []}))
            write(proj / "out" / "data" / "a.txt", "1")
            write(game / "D2R.exe", "")
            with mock.patch.object(mi, "game_running", lambda: False), \
                    mock.patch.object(mi, "configured_slot", lambda g: None):
                mi.install(proj, game)
                self.assertIn("(0 written", mi.install(proj, game))


class DroppedPluginTests(unittest.TestCase):
    """A DLL that mod.json dropped goes only when the record proves an earlier install of this mod put it there."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proj, self.game = Path(tmp.name) / "proj", Path(tmp.name) / "game"
        write(self.proj / "out" / "data" / "a.txt", "1")
        write(self.game / "D2R.exe", "")
        for n in ("a", "b"):
            write(self.proj / f"{n}.dll", f"our {n}")
        self.d2rl = self.game / "mods" / "M" / "d2rloader"
        self.plugins = self.d2rl / "plugins"
        self.record = self.d2rl / mi.PLUGIN_RECORD

    def install(self, *plugins: str) -> str:
        write(self.proj / "mod.json", json.dumps({"name": "M", "plugins": list(plugins)}))
        with mock.patch.object(mi, "game_running", lambda: False), \
                mock.patch.object(mi, "configured_slot", lambda g: None):
            return mi.install(self.proj, self.game)

    def names(self) -> set[str]:
        return {p.name for p in self.plugins.iterdir()}

    def test_dropped_goes_and_everything_else_stays(self):
        self.install("a.dll", "b.dll")
        write(self.plugins / "user.dll", "added by hand")
        write(self.plugins / "companion.dll", "companion")
        write(self.d2rl / "companions-installed.json", json.dumps(["d2rloader/plugins/companion.dll"]))
        others = [self.game / "mods" / "Other" / "d2rloader" / "plugins" / "b.dll",
                  self.game / "d2rloader" / "plugins" / "b.dll"]
        for p in others:
            write(p, "our b")  # the same name and bytes, in another mod and in the game-wide folder
        out = self.install("a.dll")
        self.assertEqual(self.names(), {"a.dll", "user.dll", "companion.dll"})
        self.assertIn("removed plugins mod.json dropped: b.dll", out)
        self.assertTrue(all(p.is_file() for p in others))

    def test_changed_since_the_install_is_kept(self):
        self.install("a.dll", "b.dll")
        write(self.plugins / "b.dll", "the user's own build")
        self.assertIn("b.dll (changed since", self.install("a.dll"))
        self.assertIn("b.dll", self.names())

    def test_a_companion_that_took_over_the_name_is_kept(self):
        for text, why in (('["d2rloader/plugins/B.dll"]', "a companion uses it"), ("{broken", "unreadable")):
            with self.subTest(why):
                self.install("a.dll", "b.dll")
                write(self.d2rl / "companions-installed.json", text)
                self.assertIn(why, self.install("a.dll"))
                self.assertIn("b.dll", self.names())

    def test_without_a_usable_record_of_this_mod_nothing_goes(self):
        other = json.dumps({"mod": "Other", "plugins": {"b.dll": mi.sha256(self.proj / "b.dll")}})
        sha = mi.sha256(self.proj / "b.dll")
        odd = [json.dumps({"mod": "M", "plugins": p}) for p in
               ({"b.dll": sha, "b.dll.": sha}, {"b.dll": sha, "b.dll ": sha}, [["b.dll", sha], [1, "x"]])]
        for text in (None, "{broken", "[]", other, *odd):
            with self.subTest(text):
                self.install("a.dll", "b.dll")
                self.record.unlink()
                if text:
                    write(self.record, text)
                self.assertIn("b.dll (no usable install record", self.install("a.dll"))
                self.assertIn("b.dll", self.names())

    def test_a_record_cannot_point_outside_the_plugin_folder(self):
        self.install("a.dll")
        victim = self.game / "mods" / "Other" / "x.dll"
        write(victim, "x")
        write(self.record, json.dumps({"mod": "M", "plugins": {
            "../../../Other/x.dll": mi.sha256(victim), str(victim): mi.sha256(victim)}}))
        self.install("a.dll")
        self.assertTrue(victim.is_file())

    def test_a_running_game_deletes_nothing(self):
        self.install("a.dll", "b.dll")
        write(self.proj / "mod.json", json.dumps({"name": "M", "plugins": ["a.dll"]}))
        with mock.patch.object(mi, "game_running", lambda: True), \
                mock.patch.object(mi, "configured_slot", lambda g: None), self.assertRaises(RuntimeError):
            mi.install(self.proj, self.game)
        self.assertIn("b.dll", self.names())


class NamespaceTests(unittest.TestCase):
    def metadata(self, mod: dict) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            proj, game = tmp / "proj", tmp / "game"
            write(proj / "mod.json", json.dumps(mod))
            write(proj / "out" / "data" / "a.txt", "1")
            write(game / "D2R.exe", "")
            with mock.patch.object(mi, "game_running", lambda: False), \
                    mock.patch.object(mi, "configured_slot", lambda g: None):
                mi.install(proj, game)
            return json.loads((game / "mods" / "M" / "d2rloader" / "metadata.json").read_text("utf-8"))

    def test_mod_json_namespace_is_written_at_the_top_level(self):
        meta = self.metadata({"name": "M", "namespace": "mymod"})
        self.assertEqual(meta["namespace"], "mymod")
        self.assertEqual(meta["schemaVersion"], 1)
        self.assertNotIn("namespace", meta["metadata"])

    def test_no_namespace_key_without_one_in_mod_json(self):
        self.assertNotIn("namespace", self.metadata({"name": "M"}))

    def test_invalid_or_reserved_namespace_is_refused(self):
        for ns in ("my mod", "d2r", "d2rloader", "", 5, "x" * 257, "a:b"):
            with self.subTest(ns=ns):
                with self.assertRaises(ValueError):
                    mi.namespace({"namespace": ns})

    def test_valid_namespaces_pass(self):
        for ns in ("a", "My-Mod_1.x", "x" * 256, "d2rl-sample"):
            self.assertEqual(mi.namespace({"namespace": ns}), ns)
        self.assertIsNone(mi.namespace({}))


if __name__ == "__main__":
    unittest.main()
