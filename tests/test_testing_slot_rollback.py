"""Offline fixtures for the run's rollback mod folder: slot_install.py --rollback records it, slot_finish.py deletes it."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "testing"))

import game_slots as gs  # noqa: E402
import slot_finish as sf  # noqa: E402
import slot_install as si  # noqa: E402
import testing_config as tc  # noqa: E402

SHA = "a" * 40


class RollbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = Path(tmp.name)
        self.t = t
        self.cfg = tc.Config({"game": {"install_dir": f"{t.as_posix()}/install", "slots_dir": f"{t.as_posix()}/slots",
                                       "slot_count": 3},
                              "mod": {"folder": "MyMod"}, "saves": {"root": f"{t.as_posix()}/saves"},
                              "runs": {"dir": f"{t.as_posix()}/runs"}}, base_dir=tmp.name)
        self.project = t / "proj"
        (self.project / "out/data/global").mkdir(parents=True)
        (self.project / "out/data/global/a.txt").write_text("new")
        (self.project / "mod.json").write_text(json.dumps({"name": "MyMod", "savepath": "MyMod/"}))
        for n in (2, 3):
            Path(self.cfg.slot_dir(n)).mkdir(parents=True)
            Path(self.cfg.slot_dir(n), "D2R.exe").write_text("")
            gs.acquire(self.cfg, n, "lane", pid=0)
        self.live = Path(self.cfg.mod_dir(3))
        (self.live / "old.txt").parent.mkdir(parents=True)
        (self.live / "old.txt").write_text("before the test")
        for p in (mock.patch.object(gs, "slot_processes", return_value=[]),
                  mock.patch.object(tc, "load", return_value=self.cfg),
                  mock.patch.dict(os.environ, {"MODKIT_RUN": "lane"})):
            p.start()
            self.addCleanup(p.stop)

    def install(self, slot=3):
        self.assertEqual(si.main(["--slot", str(slot), "--rollback", str(self.project)]), 0)

    def finish(self, slot=3):
        return sf.main(["--slot", str(slot), "--sha", SHA, "--kind", "candidate", "--evidence", "hashes match"])

    def asides(self, slot=3):
        return sorted(p.name for p in Path(self.cfg.mod_dir(slot)).parent.iterdir() if p.name != "MyMod")

    def record(self, slot=3):
        return si.rollback_file(self.cfg, slot, "lane")

    def test_successful_closeout_deletes_only_the_recorded_rollback(self):
        other = self.live.with_name("MyMod.pre-test-older-run")
        other.mkdir()
        self.install()
        self.install()  # a reinstall in the same run keeps the first rollback
        rollback = Path(json.loads(self.record().read_text())["path"])
        self.assertEqual((rollback / "old.txt").read_text(), "before the test")
        self.assertEqual(len(self.asides()), 2)
        self.assertEqual(self.finish(), 0)
        self.assertFalse(rollback.exists())
        self.assertFalse(self.record().exists())
        self.assertEqual(self.asides(), [other.name])  # another run's folder is never swept
        self.assertEqual((self.live / "MyMod.mpq/data/global/a.txt").read_text(), "new")
        self.assertIsNone(gs.lock_info(self.cfg, 3))

    def test_failed_or_incomplete_closeout_keeps_rollback_and_lock(self):
        self.install()
        rollback = Path(json.loads(self.record().read_text())["path"])
        shutil.rmtree(self.live)  # an incomplete install: no live mod, so no savepath
        self.assertEqual(self.finish(), 2)
        self.assertTrue((rollback / "old.txt").is_file())
        self.assertEqual(gs.lock_info(self.cfg, 3).owner, "lane")
        os.rename(rollback, self.live)  # the documented restore still works
        self.assertEqual((self.live / "old.txt").read_text(), "before the test")

    def test_deletion_failure_keeps_lock_and_retry_finishes(self):
        self.install()
        rollback = Path(json.loads(self.record().read_text())["path"])
        with mock.patch.object(shutil, "rmtree", side_effect=PermissionError("in use")):
            self.assertEqual(self.finish(), 2)
        self.assertTrue(rollback.exists())
        self.assertEqual(gs.lock_info(self.cfg, 3).owner, "lane")
        self.assertEqual(self.finish(), 0)
        self.assertFalse(rollback.exists())

    def test_unproven_rollback_is_never_deleted(self):
        self.install()
        rec = json.loads(self.record().read_text())
        rollback = Path(rec["path"])
        cases = {"another owner": {"owner": "other"}, "another slot": {"slot": 2},
                 "the live mod": {"path": str(self.live)},
                 "outside mods": {"path": str(self.t / "saves" / "MyMod.pre-test-x")},
                 "a foreign name": {"path": str(self.live.with_name("Other.pre-test-x"))}}
        for name, change in cases.items():
            with self.subTest(name):
                self.record().write_text(json.dumps({**rec, **change}))
                self.assertEqual(self.finish(), 2)
        self.record().write_text(json.dumps(rec))
        os.rename(rollback, self.t / "moved")  # another folder now has the recorded name
        rollback.mkdir()
        self.assertEqual(self.finish(), 2)
        self.record().write_text("{")
        self.assertEqual(self.finish(), 2)
        self.assertEqual(si.main(["--slot", "3", "--rollback", str(self.project)]), 2)  # never installs unbacked
        self.assertFalse(Path(sf.slot_install.rollback_file(self.cfg, 3, "lane")).with_name("slot-3-retained.json")
                         .exists())  # a failed proof writes no receipt
        self.assertTrue(rollback.is_dir() and (self.t / "moved/old.txt").is_file() and self.live.is_dir())
        self.assertEqual(gs.lock_info(self.cfg, 3).owner, "lane")

    def test_rollback_already_gone_needs_nothing(self):
        self.install()
        rollback = Path(json.loads(self.record().read_text())["path"])
        shutil.rmtree(rollback)
        self.assertEqual(self.finish(), 0)
        self.assertFalse(self.record().exists())

    def test_no_flag_keeps_the_old_install_in_place(self):
        self.assertEqual(si.main(["--slot", "3", str(self.project)]), 0)
        self.assertEqual(self.asides(), [])
        self.assertFalse(self.record().exists())
        self.assertEqual(self.finish(), 0)

    @unittest.skipUnless(os.name == "nt", "junctions are Windows only")
    def test_junctions_are_unlinked_not_entered(self):
        import _winapi
        shared = self.t / "shared-25d"
        (shared / "tex").mkdir(parents=True)
        (shared / "tex/a.dds").write_bytes(b"shared")
        save = Path(self.cfg.save_dir(3))
        save.mkdir(parents=True)
        (save / "Hero.d2s").write_bytes(b"save")
        _winapi.CreateJunction(str(shared), str(self.live / "pd2r25d"))
        _winapi.CreateJunction(str(save), str(self.live / "saves-link"))
        self.install()
        rollback = Path(json.loads(self.record().read_text())["path"])
        self.assertTrue(os.path.isjunction(rollback / "pd2r25d"))
        self.assertEqual(self.finish(), 0)
        self.assertFalse(rollback.exists())
        self.assertEqual((shared / "tex/a.dds").read_bytes(), b"shared")
        self.assertEqual((save / "Hero.d2s").read_bytes(), b"save")

    @unittest.skipUnless(os.name == "nt", "junctions are Windows only")
    def test_rollback_that_is_a_junction_is_refused(self):
        import _winapi
        self.install()
        rec = json.loads(self.record().read_text())
        rollback = Path(rec["path"])
        os.rename(rollback, self.t / "real")
        _winapi.CreateJunction(str(self.t / "real"), str(rollback))
        self.record().write_text(json.dumps({**rec, "id": si.folder_id(str(rollback))}))
        self.assertEqual(self.finish(), 2)
        self.assertTrue((self.t / "real/old.txt").is_file())


if __name__ == "__main__":
    unittest.main()
