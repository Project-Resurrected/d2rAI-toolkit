"""tools/check_launcher_fixtures.py, offline: the comparison and the exit codes."""
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import check_launcher_fixtures as clf  # noqa: E402

SAME = "ce013625030ba8dba906f756967f9e9ca394464a"  # git's blob id of "hello\n"


class LauncherFixtureCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name in clf.COPIES:
            copy = Path(tmp.name, name)
            (copy / "valid").mkdir(parents=True)
            (copy / "SOURCE").write_text("https://github.com/owner/launcher\n" + "a" * 40 + "\n")
            (copy / "valid" / "one.json").write_bytes(b"hello\n")
        self.enterContext(mock.patch.object(clf, "FIXTURES", Path(tmp.name)))
        self.current = {f"{folder}/valid/one.json": SAME for folder in clf.COPIES.values()}

    def run_check(self, **launcher):
        out = io.StringIO()
        with mock.patch.object(clf, "launcher_tree", **launcher), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            return clf.main(), out.getvalue()

    def test_current(self):
        code, out = self.run_check(return_value=("b" * 40, self.current))
        self.assertEqual((code, out.count("current"), "STALE" in out), (0, 2, False))

    def test_stale_names_each_file(self):
        packs = clf.COPIES["launcher-packs"]
        series = clf.COPIES["launcher-loader-series"]
        code, out = self.run_check(return_value=("b" * 40, {
            f"{packs}/valid/one.json": "0" * 40, f"{packs}/invalid/new.json": SAME, f"{series}-other/one.json": SAME}))
        self.assertEqual(code, 1)
        for line in ("changed: valid/one.json", "missing here: invalid/new.json", "not in the launcher: valid/one.json"):
            self.assertIn(line, out)

    def test_unreadable_launcher_is_not_current(self):
        code, out = self.run_check(side_effect=subprocess.CalledProcessError(1, "gh", stderr="no network"))
        self.assertEqual((code, "no network" in out), (2, True))


if __name__ == "__main__":
    unittest.main()
