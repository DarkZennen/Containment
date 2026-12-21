"""Copies of the save worlds, made before playing with changed mods."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path

from .core import Manager
from .logs import log
from .scan import saves_dir
from .steam import Problem, game_running

KEEP = 15
SKIP = {"backups"}  # the game's own rolling backups


def root(m: Manager) -> Path:
    d = m.data / "backups" / "worlds"
    d.mkdir(parents=True, exist_ok=True)
    return d


def signature(m: Manager) -> str:
    """What's in the game: changes when mods, versions or UE4SS change."""
    parts = sorted(f"{x.id}:{x.version}:{x.file_id}" for x in m.mods if x.enabled and m.active)
    return hashlib.sha1(("|".join(parts) + f"|{m.ue4ss_version}|{m.active}").encode()).hexdigest()[:16]


def listing(m: Manager) -> list[dict]:
    out = []
    for d in sorted(root(m).iterdir(), reverse=True):
        try:
            meta = json.loads((d / "backup.json").read_text("utf-8"))
        except (OSError, ValueError):
            continue
        meta["path"] = str(d)
        out.append(meta)
    return out


def _copy(src: Path, dst: Path) -> tuple[int, list[str]]:
    size, worlds = 0, []
    for p in src.rglob("*"):
        rel = p.relative_to(src)
        if any(x.lower() in SKIP for x in rel.parts) or not p.is_file():
            continue
        t = dst / rel
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, t)
        size += p.stat().st_size
        if len(rel.parts) >= 3 and rel.parts[1].lower() == "worlds" and rel.parts[2] not in worlds:
            worlds.append(rel.parts[2])
    return size, worlds


def backup(m: Manager, reason: str) -> dict | None:
    src = saves_dir(m)
    if not src or not src.is_dir():
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dst = root(m) / stamp
    n = 1
    while dst.exists():
        n += 1
        dst = root(m) / f"{stamp}-{n}"
    tmp = dst.with_name(dst.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    size, worlds = _copy(src, tmp / "SaveGames")
    meta = {"time": time.time(), "reason": reason, "signature": signature(m), "size": size, "worlds": worlds,
            "mods": [x.name for x in m.mods if x.enabled and m.active], "profile": m.profile}
    (tmp / "backup.json").write_text(json.dumps(meta, indent=1), "utf-8")
    os.replace(tmp, dst)
    m.extra["backup_signature"] = meta["signature"]
    m.save()
    log.info("Backed up %d world(s), %.1f MB (%s)", len(worlds), size / 1e6, reason)
    for old in listing(m)[KEEP:]:
        shutil.rmtree(old["path"], ignore_errors=True)
    meta["path"] = str(dst)
    return meta


def backup_if_changed(m: Manager) -> dict | None:
    if m.extra.get("backup_signature") == signature(m):
        return None
    return backup(m, "Mods changed since the last backup")


def restore(m: Manager, meta: dict) -> dict | None:
    if game_running():
        raise Problem("Close Abiotic Factor before restoring worlds.")
    live = saves_dir(m)
    src = Path(meta["path"]) / "SaveGames"
    if not live or not src.is_dir():
        raise Problem("Couldn't find the save folder or the backup.")
    safety = backup(m, "Before restoring an older backup")
    # Replace each save folder's contents, leaving the game's own rolling backups alone.
    for user in src.iterdir():
        target = live / user.name
        target.mkdir(parents=True, exist_ok=True)
        for entry in user.iterdir():
            dest = target / entry.name
            if dest.is_dir():
                shutil.rmtree(dest)
            elif dest.exists():
                dest.unlink()
            (shutil.copytree if entry.is_dir() else shutil.copy2)(entry, dest)
    log.info("Restored worlds from the backup of %s", time.strftime("%Y-%m-%d %H:%M", time.localtime(meta["time"])))
    return safety


def delete(meta: dict):
    shutil.rmtree(meta["path"], ignore_errors=True)
