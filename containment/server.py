"""Sending mods to an Abiotic Factor dedicated server folder (local, or a
mounted share such as an Unraid appdata folder)."""
from __future__ import annotations

import filecmp
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import sides
from .core import Manager, analyse
from .logs import log
from .steam import Problem, ci

SERVER_EXE = "AbioticFactorServer-Win64-Shipping.exe"


def server_root(path: Path) -> Path | None:
    """Accept the server install folder, the AbioticFactor folder inside it, or deeper."""
    path = Path(path).expanduser()
    if path.is_file():
        path = path.parent
    for c in (path, ci(path, "AbioticFactor"), *path.parents):
        if ci(c, "Binaries", "Win64", SERVER_EXE).is_file():
            return c
    return None


def has_ue4ss(root: Path) -> bool:
    w = ci(root, "Binaries", "Win64")
    return ci(w, "ue4ss", "UE4SS.dll").is_file() and (ci(w, "version.dll").is_file() or ci(w, "dwmapi.dll").is_file())


def running_here() -> bool:
    want = SERVER_EXE.lower().encode()
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                args = (d / "cmdline").read_bytes().split(b"\0", 3)[:3]
            except OSError:
                continue
            if any(re.split(rb"[\\/]", a)[-1].lower() == want for a in args):
                return True
    return False


@dataclass
class Item:
    mod_id: str
    name: str
    kind: str
    send: bool                     # it's going to the server
    blocked: str = ""              # why it can't go
    side: str = "both"             # where the mod needs to be (sides.py)
    how: str = "guess"             # how that was decided
    files: list = field(default_factory=list)   # (src, dest rel)
    dirs: list = field(default_factory=list)


def servers(m: Manager) -> list[dict]:
    return m.extra.setdefault("servers", [])


def add_server(m: Manager, path: Path, name: str = "") -> dict:
    root = server_root(path)
    if not root:
        raise Problem("That folder doesn't hold an Abiotic Factor dedicated server. Pick the folder SteamCMD "
                      f"installed it to (it contains AbioticFactor/Binaries/Win64/{SERVER_EXE}).")
    if any(Path(s["path"]) == root for s in servers(m)):
        raise Problem("That server is already added.")
    s = {"name": name.strip() or root.parent.name or "Server", "path": str(root), "profile": m.profile,
         "skip": [], "files": {}, "dirs": {}}
    servers(m).append(s)
    m.save()
    log.info("Added dedicated server %s at %s", s["name"], root)
    return s


def plan(m: Manager, s: dict) -> list[Item]:
    root = Path(s["path"])
    ue = has_ue4ss(root)
    ids = m.profiles.get(s["profile"], {}).get("mods", [])
    out = []
    for mod in [x for x in m.mods if x.id in ids]:
        side, how = sides.effective(mod)
        # Mods for players' PCs stay off the server unless the user ticked one on.
        send = mod.id in s.get("force", []) if side == "client" else mod.id not in s.get("skip", [])
        it = Item(mod.id, mod.name, mod.kind, send, side=side, how=how)
        try:
            pl, names, _ = analyse(m.library / mod.id / "files", mod.name)
        except Problem as e:
            it.blocked = str(e)
            out.append(it)
            continue
        if names and not ue:
            it.blocked = "Needs UE4SS on the server (with the version.dll loader)."
        if mod.native:
            it.blocked = it.blocked or ""
        it.files = [(m.library / mod.id / "files" / src, "/".join(dst)) for src, dst in pl]
        it.dirs = ["Binaries/Win64/ue4ss/Mods/" + n for n in names]
        out.append(it)
    return out


def sync(m: Manager, s: dict) -> tuple[int, int, list[str]]:
    """Make the server's mods match the plan. Returns (copied, removed, notes)."""
    root = Path(s["path"])
    if not server_root(root):
        raise Problem(f"Can't reach the server folder {root}. Is the share mounted?")
    if running_here():
        raise Problem("The dedicated server is running on this computer. Stop it first; it only loads mods when it starts.")
    items = plan(m, s)
    want: dict[str, Path] = {}
    want_dirs: dict[str, list[str]] = {}
    notes = []
    for it in items:
        if not it.send:
            continue
        if it.blocked:
            notes.append(f"{it.name}: {it.blocked}")
            continue
        for src, rel in it.files:
            want[rel] = src
        for d in it.dirs:
            want[d + "/enabled.txt"] = None   # made on the server, not copied
        want_dirs[it.mod_id] = it.dirs
    old_files = {f for fs in s.get("files", {}).values() for f in fs}
    old_dirs = {d for ds in s.get("dirs", {}).values() for d in ds}
    removed = copied = 0
    for rel in sorted(old_files - set(want)):
        p = root / rel
        if p.exists():
            p.unlink()
            removed += 1
    keep_dirs = {d for ds in want_dirs.values() for d in ds}
    for rel in sorted(old_dirs - keep_dirs):
        if (root / rel).is_dir():
            shutil.rmtree(root / rel)
    new_files: dict[str, list[str]] = {}
    for it in items:
        if it.mod_id not in want_dirs:
            continue
        mine = []
        for src, rel in it.files:
            dest = ci(root, *rel.split("/"))
            if dest.exists() and rel not in old_files:
                notes.append(f"{it.name}: {rel} is already on the server and wasn't put there by Containment, so it was left alone.")
                continue
            if not (dest.exists() and filecmp.cmp(src, dest, shallow=False)):
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp = dest.with_name(dest.name + ".containment-tmp")
                shutil.copyfile(src, tmp)
                os.replace(tmp, dest)
                copied += 1
            mine.append(str(dest.relative_to(root)))
        for d in it.dirs:
            flag = ci(root, *d.split("/"), "enabled.txt")
            if flag.parent.is_dir() and not flag.exists():
                flag.touch()
                mine.append(str(flag.relative_to(root)))
        new_files[it.mod_id] = mine
    s["files"] = new_files
    s["dirs"] = {k: v for k, v in want_dirs.items() if v}
    m.save()
    log.info("Synced server %s: %d copied, %d removed", s["name"], copied, removed)
    return copied, removed, notes


def remove_server(m: Manager, s: dict, clean: bool):
    if clean and server_root(Path(s["path"])):
        root = Path(s["path"])
        for fs in s.get("files", {}).values():
            for rel in fs:
                (root / rel).unlink(missing_ok=True)
        for ds in s.get("dirs", {}).values():
            for d in ds:
                if (root / d).is_dir():
                    shutil.rmtree(root / d)
    servers(m).remove(s)
    m.save()
