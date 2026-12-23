"""The game half of the sign-off as an interface: a backend makes one game run, a seat hook decides whether it may start.

assetkit.signoff compares a built 3D unit in the real game against the viewer. How a game is started, locked, laid over
and restored differs per project and machine, so the sign-off only talks to a `Backend`:

  class Backend:
      name = "..."
      def run(self, req: RunRequest, log=print) -> int    one game run of the check `signoff` (gamecheck.py); 0 = ok,
                                                          2 = machine busy, 3 = slot locked, 4 = a tool is missing,
                                                          5 = no seat; anything else = the check failed

Built in (settings `backend`):
  "linux"    run.run_linux: a project's slot framework on a Linux test slot (settings `linux`)
  "windows"  run.main through the project's heavy lock and its game-run script (settings `windows`)
  "auto"     linux or windows by platform
  "<module>:<attribute>"   a project's own backend: the attribute is a Backend subclass or a factory taking the
                           settings dict; the module must be importable (put it on PYTHONPATH or beside assetkit_site)

The seat hook (settings `seats`) runs around every backend run. A machine that runs several projects' games needs a
budget of how many games may run at once; without it two projects start games together and both runs fail or slow down.

  "none" (default)   no budget: every run may start
  "<module>:<attribute>"   a callable hook(settings) returning an object with acquire(req, wait_s, log) -> bool
                           and release(req)

The harness verbs the check sends to the game (spawn, place, facing, mcast, kill, move) are documented in
assetkit/signoff/HARNESS.md: a project's test plugin must answer them for any backend.
"""
from __future__ import annotations

import importlib
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class RunRequest:
    """One game run: which slot, which unit, where its overlay and the evidence go."""
    tag: str                    # the run's name (evidence subfolder)
    slot: int                   # the test slot
    token: str                  # the unit's classic token
    id: str                     # the unit's monstats Id
    overlay: Path               # the unit's overlay folder (build.json beside it)
    ev: Path                    # the evidence folder of the game half
    env: dict = field(default_factory=dict)     # ASSETKIT_SIGNOFF_* settings of the check
    dll: str | None = None      # a test plugin laid over the slot for this run (None: the settings')
    holder: str = "assetkit-signoff"   # the name the lock and the seat carry


class Backend:
    """Base class of a sign-off backend. Subclasses set `name` and implement run()."""
    name = "base"

    def __init__(self, settings: dict):
        self.settings = settings

    def run(self, req: RunRequest, log=print) -> int:  # pragma: no cover - interface
        raise NotImplementedError


class LinuxBackend(Backend):
    name = "linux"

    def run(self, req: RunRequest, log=print) -> int:
        from . import run as R
        return R.run_linux(self.settings, req.tag, req.slot, req.token, req.id, req.overlay, req.ev, req.env,
                           dll=req.dll, log=log)


class WindowsBackend(Backend):
    """The project's heavy lock script starts run.py (its game-run script) as a child process."""
    name = "windows"

    def command(self, req: RunRequest) -> list:
        from . import config
        s, w = self.settings, self.settings["windows"]
        here = Path(__file__).resolve().parent
        return (["py", "-3", config.need(s, "windows", "heavy_lock"), w.get("heavy_token") or "game", s["lock_holder"],
                 "--", "py", "-3", str(here / "run.py"), req.tag, "--slot", str(req.slot), "--token", req.token,
                 "--id", req.id, "--overlay", str(req.overlay), "--ev", str(req.ev)]
                + ["%s=%s" % kv for kv in req.env.items()])

    def run(self, req: RunRequest, log=print) -> int:
        import subprocess
        from . import config
        cmd = self.command(req)
        log(" ".join(cmd))
        return subprocess.run(cmd, cwd=str(Path(config.need(self.settings, "windows", "worktree_root")))).returncode


BUILTIN = {"linux": LinuxBackend, "windows": WindowsBackend}


def _load(spec: str):
    mod, _, attr = spec.partition(":")
    if not mod or not attr:
        raise SystemExit("assetkit.signoff: %r is not <module>:<attribute>" % spec)
    return getattr(importlib.import_module(mod), attr)


def get(settings: dict, platform: str | None = None) -> Backend:
    """The backend the settings name (see the module text)."""
    from . import config
    spec = settings.get("backend") or "auto"
    if ":" in spec:
        obj = _load(spec)
        b = obj(settings)
        if not hasattr(b, "run"):
            raise SystemExit("assetkit.signoff: backend %s has no run()" % spec)
        return b
    return BUILTIN[config.backend(settings, platform)](settings)


# ---- seats -------------------------------------------------------------------------------------------------------------

class NoSeats:
    """No budget: every run may start."""
    name = "none"

    def acquire(self, req: RunRequest, wait_s: float = 0, log=print) -> bool:
        return True

    def release(self, req: RunRequest) -> None:
        return None


def seat_hook(settings: dict):
    spec = settings.get("seats") or "none"
    if spec == "none":
        return NoSeats()
    obj = _load(spec)
    return obj(settings)


def run(settings: dict, req: RunRequest, wait_s: float | None = None, log=print, platform: str | None = None) -> int:
    """One sign-off game run: the seat first (waiting up to settings `seat_wait` s), then the backend, then the seat back
    (also when the run fails). Returns the backend's exit code, or 5 when no seat came free in time."""
    hook = seat_hook(settings)
    wait = float(settings.get("seat_wait") or 0) if wait_s is None else wait_s
    t0 = time.time()
    if not hook.acquire(req, wait, log):
        log("no seat for slot %d after %d s: no run" % (req.slot, time.time() - t0))
        return 5
    try:
        return get(settings, platform).run(req, log=log)
    finally:
        hook.release(req)
