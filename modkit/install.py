"""Install a built mod into the game: <game>/mods/<Name>/ (D2R folder mod + D2RLoader files).

    <game>/mods/<Name>/
      <Name>.mpq/modinfo.json         {"name": "<Name>", "savepath": "<Name>/"}  (own save folder)
      <Name>.mpq/data/...             the project's out/data (only files the mod changes)
      modinfo.json                    a copy (D2RLoader's guide layout)
      d2rloader/metadata.json         D2RLoader mod metadata (+ "namespace" when mod.json has one: namespaced strings)
      d2rloader/config/d2rloader.toml [d2rcore.save_format] mode = "extended" when mod.json extendedSaves
      d2rloader/plugins/*.dll         mod.json "plugins" (built D2RLoader plugins; mod-scoped)
      d2rloader/plugins-installed.json  the plugins this install copied, with their SHA-256

On reinstall <Name>.mpq/data is made a copy of out/data writing only the files that changed (sync), so swapping a
test slot between builds takes seconds. A plugin that mod.json dropped is deleted only when the record proves an earlier
install of this mod put that exact file there; companions and every other DLL stay. Saves live in Saved Games and are never touched. Install only while
the game is closed, and restart the game fully afterwards. Without plugins or extended saves the mod also runs
on plain D2R: D2R.exe -mod <Name> -txt.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path


PLUGIN_RECORD = "plugins-installed.json"  # in <mod>/d2rloader/: {"mod": name, "plugins": {file name: SHA-256}}
PLAIN_DLL = re.compile(r"[^\\/:]+\.dll", re.I)  # a bare name; Windows would open "x.dll." or "x.dll " as x.dll
NAMESPACE_RESERVED = ("d2r", "d2rloader")


def namespace(mod: dict) -> str | None:
    """The D2RLoader string namespace `mod.json` asks for, or None. Same rule as the PluginSDK (LOCALIZATION.md): 1-256
    ASCII letters, digits, `-`, `_` or `.`; `d2r` and `d2rloader` are reserved. Raises ValueError, so a bad value stops
    the install or the release instead of becoming a loader error at game launch. Shared with release/stage.py."""
    if "namespace" not in mod or mod["namespace"] is None:
        return None
    ns = mod["namespace"]
    if not isinstance(ns, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,256}", ns):
        raise ValueError(f"mod.json namespace {ns!r} is invalid: use 1-256 ASCII letters, digits, '-', '_' or '.'")
    if ns in NAMESPACE_RESERVED:
        raise ValueError(f"mod.json namespace {ns!r} is reserved by D2RLoader: choose another")
    return ns


def game_running() -> bool:
    out = subprocess.run(["tasklist"], capture_output=True, text=True).stdout.lower()
    return "d2r.exe" in out or "d2rloader.exe" in out


def is_link(p: Path) -> bool:
    return p.is_symlink() or p.is_junction()


def walk(d: Path):
    """Everything under d, deepest first, never entering a symlink or junction (its target may be a shared cache)."""
    for p in d.iterdir():
        if p.is_dir() and not is_link(p):
            yield from walk(p)
        yield p


def sync(src: Path, dest: Path) -> int:
    """Make dest a copy of src, writing only the files whose size or modified time differ (robocopy's rule: reading
    both copies to compare costs more than copying) and removing the rest. A link or junction in dest is not part of
    the build: the link itself is removed and its target is never entered or changed. Returns the files written."""
    want = {p.relative_to(src) for p in src.rglob("*") if p.is_file()}
    dest.mkdir(parents=True, exist_ok=True)
    for p in walk(dest):  # deepest first, so a folder is empty once its files are gone
        if is_link(p):
            p.unlink()  # the link only; on Windows this also removes a directory junction or symlink
        elif p.is_file() and p.relative_to(dest) not in want:
            p.unlink()
        elif p.is_dir() and not any(p.iterdir()):
            p.rmdir()
    written = 0
    for rel in sorted(want):
        s, d = src / rel, dest / rel
        if d.is_file() and (d.stat().st_size, d.stat().st_mtime_ns) == (s.stat().st_size, s.stat().st_mtime_ns):
            continue  # copy2 keeps the time, and modkit build keeps it for the files it copies
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(s, d)
        written += 1
    return written


def configured_slot(game: Path) -> int | None:
    """The test slot number (2 and up) when `game` is a slot folder of the testing config (testing/README.md), else
    None. No config, or one that does not load, means no slots."""
    import sys
    testing = str(Path(__file__).resolve().parent.parent / "testing")
    if testing not in sys.path:
        sys.path.insert(0, testing)
    try:
        import testing_config as tc
        path = tc.find_config_path()
        n = tc.load(path).slot_of_dir(str(game)) if path else None
    except Exception:  # noqa: BLE001  a broken testing config must not stop a plain install
        return None
    return n if n and n > 1 else None


def preflight(project: Path, game: Path) -> tuple[dict, list[Path], str | None]:
    """Everything about the build and the target that can refuse, checked before the mod folder is touched, so a
    refusal leaves the installed mod as it was. Returns mod.json, the plugin DLLs and the string namespace."""
    mod = json.loads((project / "mod.json").read_text("utf-8"))
    name = mod["name"]
    src = project / "out" / "data"
    if not src.exists():
        raise FileNotFoundError(f"{src} missing: run modkit build first")
    if not (game / "D2R.exe").exists():
        raise FileNotFoundError(f"{game} is not a D2R folder")
    ns = namespace(mod)  # opts in to D2RLoader string namespaces (knowledge/strings.md): top level, by schemaVersion
    dlls = [(project / p).resolve() for p in mod.get("plugins", [])]
    for dll in dlls:
        if not dll.exists():
            raise FileNotFoundError(f"plugin {dll} missing: build it first (plugin-template/build.ps1)")
    root, mpq, d2rl = game / "mods" / name, game / "mods" / name / f"{name}.mpq", game / "mods" / name / "d2rloader"
    written = [root, mpq, mpq / "data", mpq / "modinfo.json", root / "modinfo.json", d2rl, d2rl / "metadata.json",
               d2rl / PLUGIN_RECORD, *(d2rl / sub for sub in ("config", "plugins", "patches")), d2rl / "config" / "d2rloader.toml",
               *(d2rl / "plugins" / dll.name for dll in dlls)]
    for p in written:  # every path the install writes, so nothing is written through a link into its target
        if is_link(p):
            raise RuntimeError(f"{p} is a link or junction: not installing through it")
    return mod, dlls, ns


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def companion_names(d2rl: Path) -> set[str] | None:
    """The file names release/companions.py recorded in this mod folder, lower case; None when its record is unreadable."""
    record = d2rl / "companions-installed.json"
    if not record.exists():
        return set()
    try:
        return {rel.replace("\\", "/").rsplit("/", 1)[-1].casefold() for rel in json.loads(record.read_text("utf-8"))}
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def prune_plugins(d2rl: Path, name: str, now: set[str]) -> tuple[list[str], list[str]]:
    """Delete the plugins an earlier install of mod `name` recorded and `now` no longer has. A file goes only when the
    record is this mod's, the file still has the recorded SHA-256 and no companion uses it. Returns the names removed, and
    "<name> (<why>)" for each one kept."""
    folder, keep, companions = d2rl / "plugins", {n.casefold() for n in now}, companion_names(d2rl)
    try:
        record = json.loads((d2rl / PLUGIN_RECORD).read_text("utf-8"))
        before = dict(record["plugins"]) if record["mod"] == name else None
        if before and not all(isinstance(n, str) and PLAIN_DLL.fullmatch(n) for n in before):
            before = None  # not a record this install writes: trust none of it
    except (OSError, ValueError, TypeError, KeyError):
        before = None
    if before is None:
        return [], [f"{p.name} (no usable install record: delete it yourself if the mod no longer uses it)"
                    for p in sorted(folder.glob("*.dll"))
                    if p.name.casefold() not in keep | (companions or set())]
    removed, kept = [], []
    for dll, sha in sorted(before.items()):
        p = folder / dll
        if dll.casefold() in keep or not p.is_file():
            continue  # still listed, or gone already
        if companions is None:
            kept.append(f"{dll} (the companions' install record is unreadable)")
        elif dll.casefold() in companions:
            kept.append(f"{dll} (a companion uses it)")
        elif is_link(p) or sha256(p) != sha:
            kept.append(f"{dll} (changed since it was installed)")
        else:
            p.unlink()
            removed.append(dll)
    return removed, kept


def install(project: Path, game: Path, savepath: str | None = None, check_running: bool = True) -> str:
    """savepath overrides mod.json's (a test slot keeps its own save folder). check_running=False lets a caller that
    checked only the target folder's game (testing/slot_install.py) install while other copies of the game run."""
    project = Path(project)
    mod, dlls, ns = preflight(project, game)
    name = mod["name"]
    src = project / "out" / "data"
    slot = None if savepath else configured_slot(game)
    if slot:
        raise RuntimeError(f"{game} is test slot {slot}: install with testing/slot_install.py --slot {slot}, which "
                           "keeps the slot's own savepath")
    if check_running and game_running():
        raise RuntimeError("D2R / D2RLoader is running: close the game before installing")
    root = game / "mods" / name
    mpq = root / f"{name}.mpq"
    written = sync(src, mpq / "data")
    modinfo = json.dumps({"name": name, "savepath": savepath or mod.get("savepath", f"{name}/")}, indent=2)
    for target in (mpq / "modinfo.json", root / "modinfo.json"):
        target.write_text(modinfo, encoding="utf-8")

    d2rl = root / "d2rloader"
    for sub in ("config", "plugins", "patches"):
        (d2rl / sub).mkdir(parents=True, exist_ok=True)
    meta = {"schemaVersion": 1,
            "metadata": {"name": mod.get("title", name), "modVersion": mod.get("version", "0.1.0"),
                         "author": mod.get("author", ""), "description": mod.get("description", ""),
                         "website": mod.get("website", "")}}
    if ns:
        meta["namespace"] = ns
    (d2rl / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    removed, kept = prune_plugins(d2rl, name, {dll.name for dll in dlls})
    plugins = {}
    for dll in dlls:
        shutil.copy2(dll, d2rl / "plugins" / dll.name)
        plugins[dll.name] = sha256(d2rl / "plugins" / dll.name)
    recorded = {n: sha for n, sha in plugins.items() if PLAIN_DLL.fullmatch(n)}
    (d2rl / PLUGIN_RECORD).write_text(json.dumps({"mod": name, "plugins": recorded}, indent=2), encoding="utf-8")
    toml = d2rl / "config" / "d2rloader.toml"
    if mod.get("extendedSaves") and not toml.exists():  # never overwrite a config someone edited
        toml.write_text('[d2rcore.save_format]\nmode = "extended"\n', encoding="utf-8")
    files = sum(1 for p in (mpq / "data").rglob("*") if p.is_file())
    return (f"installed {files} files -> {root} ({written} written, the rest unchanged)"
            + (f"; plugins: {', '.join(plugins)}" if plugins else "")
            + (f"; removed plugins mod.json dropped: {', '.join(removed)}" if removed else "")
            + (f"; kept plugins not in mod.json: {', '.join(kept)}" if kept else ""))
