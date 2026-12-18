#!/usr/bin/env python
"""Install a built mod project into a test slot, keeping the slot's own save folder.

  MODKIT_RUN=<lane> python testing/slot_install.py [--config F] --slot N PROJECT

`modkit install` writes the project's savepath into both modinfo.json files, so a slot installed with it would play
on the project's save folder instead of its own. This runs `modkit install` into slot N with savepath
`<saves.slot_name>/` (for example `MyMod-s2/`), on a fresh install and on every reinstall, and (with
loader.set_default_mod, as `game_slots.py setup` does) makes the slot's loader start this mod.

The install replaces the slot's mod in place: it writes only what differs from the build, removes the rest, and
removes a link or junction inside `<Mod>.mpq/data` as a link, never entering its target; any other path it writes
that is a link is refused before anything changes. With game.disposable_slots no backup
is ever kept and --rollback is ignored: a failed install keeps the lock and is recovered by running this again with a
verified build. Otherwise --rollback first renames the slot's mod folder aside once per run (`<Mod>.pre-test-<time>`,
same `mods` folder) and records it under the run's folder (`slot-<N>-rollback.json`, with the folder's file id).
`slot_finish.py` deletes exactly that folder after a verified closeout; on a failed or incomplete test, rename it back
to `<Mod>` (docs/testing.md).

Refuses: slot 1, a slot not locked by MODKIT_RUN, a slot whose game runs, and a project whose mod.json name is not
mod.folder. Games in other slots may keep running (plain `modkit install` refuses while any game runs).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))  # the toolkit root, for modkit
import game_slots  # noqa: E402
import release_install  # noqa: E402
import testing_config as tc  # noqa: E402
from modkit.install import install as modkit_install, preflight  # noqa: E402


def write_json(path: Path, record: dict) -> None:
    """Write `record` to `path` whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
            temp = Path(f.name)
            json.dump(record, f, indent=2)
            f.write("\n")
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def rollback_file(cfg: tc.Config, n: int, owner: str) -> Path:
    return Path(cfg.run_dir(owner)) / f"slot-{n}-rollback.json"


def folder_id(path: str) -> list[int]:
    st = os.lstat(path)  # a rename in the same folder keeps the id; a link or another folder has its own
    return [st.st_dev, st.st_ino]


def keep_rollback(cfg: tc.Config, n: int, owner: str) -> str | None:
    """Rename the slot's mod folder aside and record it, once per run: a reinstall in the same run keeps the first."""
    rec = rollback_file(cfg, n, owner)
    path = recorded_rollback(cfg, n, owner)  # refuses a record it cannot prove rather than install without a backup
    if path:
        return path
    mod = cfg.mod_dir(n)
    if not os.path.lexists(mod):
        return None
    path = release_install.rename_aside(mod, "pre-test")
    try:
        write_json(rec, {"slot": n, "mod": cfg.mod_folder(), "owner": owner, "path": os.path.abspath(path),
                         "id": folder_id(path)})
    except (OSError, tc.ConfigError) as e:
        raise game_slots.SlotError(f"renamed {mod} to {path} but could not record it in {rec} ({e}); "
                                   f"rename it back to {mod} or delete it by hand") from None
    return path


def recorded_rollback(cfg: tc.Config, n: int, owner: str) -> str | None:
    """The run's recorded rollback mod folder for slot n, proven to be that folder; None when there is none left.
    Raises SlotError when the record or the folder does not match, so nothing unproven is deleted."""
    rec = rollback_file(cfg, n, owner)
    if not rec.exists():
        return None
    try:
        r = json.loads(rec.read_text("utf-8"))
        path, want = os.path.abspath(r["path"]), r["id"]
        ok = (r["slot"], r["owner"], r["mod"]) == (n, owner, cfg.mod_folder())
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise game_slots.SlotError(f"cannot read the rollback record {rec} ({e}); nothing deleted") from None
    mod = os.path.abspath(cfg.mod_dir(n))
    same = os.path.normcase
    if (not ok or same(os.path.dirname(path)) != same(os.path.dirname(mod))
            or not os.path.basename(path).startswith(cfg.mod_folder() + ".pre-test-") or same(path) == same(mod)):
        raise game_slots.SlotError(f"{rec} is not slot {n}'s rollback of {mod} for {owner}; nothing deleted")
    if not os.path.lexists(path):
        return None  # already deleted, or renamed back by a restore
    if os.path.islink(path) or os.path.isjunction(path) or not os.path.isdir(path) or folder_id(path) != want:
        raise game_slots.SlotError(f"{path} is not the folder {rec} recorded; nothing deleted, check it by hand")
    return path


def remove_rollback(cfg: tc.Config, n: int, owner: str, path: str | None) -> None:
    """Delete the proven rollback folder (links inside are unlinked, never entered), then its record."""
    def writable(func, p, exc):  # read-only files block deletion on Windows; a link's target is never touched
        if os.path.islink(p) or os.path.isjunction(p):
            raise exc
        os.chmod(p, stat.S_IWRITE)
        func(p)

    if path:
        try:
            shutil.rmtree(path, onexc=writable)
        except OSError as e:
            raise game_slots.SlotError(f"could not delete the rollback mod folder {path} ({e}); slot {n} stays "
                                       f"locked: close what holds it and rerun slot_finish.py") from None
    rollback_file(cfg, n, owner).unlink(missing_ok=True)


def install(cfg: tc.Config, n: int, project: str, owner: str | None = None, rollback: bool = False) -> str:
    n = release_install.check_slot(cfg, n, owner)  # slot 1, lock held by MODKIT_RUN, no game running in the slot
    game_slots.guard_writable(cfg, n)
    name = json.loads(Path(project, "mod.json").read_text("utf-8"))["name"]
    if name != cfg.mod_folder():
        raise game_slots.SlotError(f"{project} is mod {name!r} but mod.folder is {cfg.mod_folder()!r}")
    preflight(Path(project), Path(cfg.slot_dir(n)))  # a refusal here leaves the slot's mod as it was
    disposable = cfg["game"]["disposable_slots"]  # such slots never keep a full-mod backup (#687)
    kept = keep_rollback(cfg, n, owner or tc.env_run()) if rollback and not disposable else None
    savepath = cfg.save_name(n) + "/"
    try:
        msg = modkit_install(Path(project), Path(cfg.slot_dir(n)), savepath=savepath, check_running=False)
        if cfg["loader"]["set_default_mod"]:  # as setup does: the slot launches the mod just installed
            game_slots.set_loader_value(cfg, n, cfg["loader"]["default_mod_key"], cfg.mod_folder())
        game_slots.prepare_save_dir(cfg, n)  # also skips D2R's first-run screens
        game_slots.set_legacy_graphics_keybind(cfg, n)
    except OSError as e:  # mid-install: the mod or the slot's settings may be part done
        raise game_slots.SlotError(f"install into slot {n} stopped part way ({e}); {cfg.mod_dir(n)} or the slot's "
                                   f"loader and save settings may be part done. Slot {n} stays locked: fix the cause and run slot_install.py again "
                                   f"with a verified build, which rewrites only what differs") from None
    return (f"{msg}; savepath {savepath}" + (f"; rollback {kept}" if kept else "")
            + ("; no backup kept (game.disposable_slots)" if disposable else ""))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    tc.add_config_arg(ap)
    ap.add_argument("--slot", type=int, default=tc.env_slot(), help="slot number (default MODKIT_SLOT)")
    ap.add_argument("--rollback", action="store_true",
                    help="rename the slot's mod folder aside once per run; slot_finish.py deletes it. "
                         "Ignored with game.disposable_slots")
    ap.add_argument("project", help="mod project folder (built: out/data exists)")
    a = ap.parse_args(argv)
    if a.slot is None:
        print("no slot: pass --slot N or set MODKIT_SLOT", file=sys.stderr)
        return 2
    try:
        print(install(tc.load(a.config), a.slot, a.project, rollback=a.rollback))
    except (tc.ConfigError, game_slots.SlotError, release_install.ReleaseError, FileNotFoundError,
            RuntimeError, OSError, ValueError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
