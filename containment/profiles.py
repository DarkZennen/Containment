"""Switching profiles, including the optional per-profile game settings and
worlds (like Mod Organizer 2's profile-specific INI files and saves)."""
from __future__ import annotations

import shutil
from pathlib import Path

from . import backups
from .core import Manager, _slug
from .logs import log
from .scan import saves_dir
from .steam import Problem, game_running

SHARED = "_shared"


def store(m: Manager, profile: str) -> Path:
    return m.data / "profiles" / (SHARED if profile == SHARED else _slug(profile))


def live_dirs(m: Manager) -> dict[str, Path | None]:
    sv = saves_dir(m)
    return {"Config": sv.parent / "Config" if sv else None, "SaveGames": sv}


def _swap(live: Path, keep_to: Path, load_from: Path):
    """Copy the live folder away, then put another in its place. Copies (not
    moves) so nothing is lost if this is cut short."""
    if live.is_dir():
        tmp = keep_to.with_name(keep_to.name + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(live, tmp)
        shutil.rmtree(keep_to, ignore_errors=True)
        tmp.rename(keep_to)
    if load_from.is_dir():
        shutil.rmtree(live, ignore_errors=True)
        shutil.copytree(load_from, live)


def switch(m: Manager, name: str) -> list[str]:
    old = m.profile
    if name == old:
        return []
    if name not in m.profiles:
        raise Problem(f"There's no profile called {name}.")
    if game_running():
        raise Problem("Close Abiotic Factor before switching profiles.")
    po, pn = m.profiles[old], m.profiles[name]
    live = live_dirs(m)
    for kind, flag in (("Config", "own_ini"), ("SaveGames", "own_saves")):
        if not (po.get(flag) or pn.get(flag)) or not live[kind]:
            continue
        if kind == "SaveGames":
            backups.backup(m, f"Before switching from {old} to {name}")
        keep = store(m, old if po.get(flag) else SHARED) / kind
        load = store(m, name if pn.get(flag) else SHARED) / kind
        keep.parent.mkdir(parents=True, exist_ok=True)
        # A profile using its own copy for the first time starts from what's there now.
        _swap(live[kind], keep, load if load.is_dir() else Path("/nonexistent"))
        log.info("Profile %s → %s: swapped %s", old, name, "game settings" if kind == "Config" else "worlds")
    return m.switch_profile(name)


def set_options(m: Manager, profile: str, own_ini: bool, own_saves: bool):
    p = m.profiles[profile]
    p["own_ini"], p["own_saves"] = own_ini, own_saves
    m.save()
