"""Compare the copied launcher catalog fixtures in tests/fixtures/ with the launcher's current main.

    py -3 tools/check_launcher_fixtures.py

Run it by hand and before a release (docs/release.md, "Before you release"). It is not part of CI, so a launcher change
never fails a pull request here. Exit 0: the copies are current. Exit 1: it names every file that differs. Exit 2: the
launcher could not be read. Needs `gh`; it compares git blob ids, so nothing is downloaded.
To refresh a stale copy, re-copy the folder from launcher main and put that commit in SOURCE; never edit the copy.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
COPIES = {"launcher-packs": "fixtures/catalog/packs", "launcher-loader-series": "fixtures/catalog/loader-series"}


def differences(copy: Path, tree: dict[str, str], folder: str) -> list[str]:
    """What differs between a copied folder and `folder` in the launcher's {path: blob id}."""
    ours = {p.relative_to(copy).as_posix(): hashlib.sha1(b"blob %d\0" % p.stat().st_size + p.read_bytes()).hexdigest()
            for p in copy.rglob("*") if p.is_file() and p != copy / "SOURCE"}
    theirs = {path[len(folder) + 1:]: sha for path, sha in tree.items() if path.startswith(folder + "/")}
    return [f"{'missing here' if n not in ours else 'not in the launcher' if n not in theirs else 'changed'}: {n}"
            for n in sorted(ours.keys() | theirs.keys()) if ours.get(n) != theirs.get(n)]


def launcher_tree(repo: str) -> tuple[str, dict[str, str]]:
    """(commit, {path: blob id}) of the launcher's main."""
    def api(path):
        return json.loads(subprocess.run(["gh", "api", f"repos/{repo}/{path}"], capture_output=True, text=True,
                                         encoding="utf-8", check=True).stdout)

    commit = api("commits/main")["sha"]
    tree = api(f"git/trees/{commit}?recursive=1")
    if tree["truncated"]:
        raise ValueError("GitHub cut the file list short")
    return commit, {e["path"]: e["sha"] for e in tree["tree"] if e["type"] == "blob"}


def main() -> int:
    stale = False
    for name, folder in COPIES.items():
        url, copied = (FIXTURES / name / "SOURCE").read_text("utf-8").split()
        try:
            commit, tree = launcher_tree(url.removeprefix("https://github.com/"))
        except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as x:
            print(f"cannot read the launcher: {getattr(x, 'stderr', None) or x}", file=sys.stderr)
            return 2
        found = differences(FIXTURES / name, tree, folder)
        stale |= bool(found)
        print(f"{name}: {'STALE' if found else 'current'} (copied from {copied[:7]}, launcher main {commit[:7]})")
        for line in found:
            print(f"  {line}")
    return int(stale)


if __name__ == "__main__":
    sys.exit(main())
