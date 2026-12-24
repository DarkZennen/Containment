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
from .core import Manager, analyse, part_key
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
    parts_off: list = field(default_factory=list)  # names of parts left out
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


def plan(m: Manager, s: dict, only: set | None = None) -> list[Item]:
    """What would go to the server. `only` (mod ids) overrides the usual choice,
    for the server crash finder's test rounds."""
    root = Path(s["path"])
    ue = has_ue4ss(root)
    ids = m.profiles.get(s["profile"], {}).get("mods", [])
    out = []
    for mod in [x for x in m.mods if x.id in ids]:
        side, how = sides.effective(mod)
        # Mods for players' PCs stay off the server unless the user ticked one on.
        send = mod.id in s.get("force", []) if side == "client" else mod.id not in s.get("skip", [])
        if only is not None:
            send = mod.id in only
        it = Item(mod.id, mod.name, mod.kind, send, side=side, how=how)
        try:
            pl, names, _ = analyse(m.library / mod.id / "files", mod.name)
        except Problem as e:
            it.blocked = str(e)
            out.append(it)
            continue
        # Parts switched off in the server's profile stay off the server too.
        off = set(m.parts_off(mod, s["profile"])) if len(m.part_keys(mod)) > 1 else set()
        if off:
            pl = [(src, dst) for src, dst in pl if part_key(dst) not in off]
            names = [n for n in names if "ue4ss:" + n.lower() not in off]
            it.parts_off = sorted(m.part_keys(mod)[k] for k in off if k in m.part_keys(mod))
        if names and not ue:
            it.blocked = "Needs UE4SS on the server (with the version.dll loader)."
        if mod.native:
            it.blocked = it.blocked or ""
        it.files = [(m.library / mod.id / "files" / src, "/".join(dst)) for src, dst in pl]
        it.dirs = ["Binaries/Win64/ue4ss/Mods/" + n for n in names]
        out.append(it)
    return out


@dataclass
class Result:
    copied: int = 0
    removed: int = 0
    notes: list = field(default_factory=list)     # things worth telling the user
    clashes: dict = field(default_factory=dict)   # mod id -> files already there that Containment didn't put there


def sync(m: Manager, s: dict, take_over=(), only: set | None = None) -> Result:
    """Make the server's mods match the plan.

    Files already on the server that Containment didn't put there are left
    alone, unless they're identical to Containment's copy (then Containment
    looks after them from now on) or the mod is in `take_over` (then they're
    replaced). A mod folder that was already there is never recorded as
    Containment's, so it's never deleted wholesale."""
    try:
        return _sync(m, s, set(take_over), only)
    except PermissionError as e:
        where = Path(e.filename).parent if e.filename else Path(s["path"])
        raise Problem(f"Containment isn't allowed to write to {where} on the server. The server's own files usually "
                      "belong to the game panel (like Pelican's Wings), so the share you connected with can read them "
                      "but not add to them. Give write access to the server's Content/Paks and "
                      "Binaries/Win64/ue4ss/Mods folders, or connect with an account that owns them.") from None


def _sync(m: Manager, s: dict, take_over: set, only: set | None = None) -> Result:
    root = Path(s["path"])
    if not server_root(root):
        raise Problem(f"Can't reach the server folder {root}. Is the share mounted?")
    if running_here():
        raise Problem("The dedicated server is running on this computer. Stop it first; it only loads mods when it starts.")
    items = plan(m, s, only)
    want: dict[str, Path] = {}
    want_dirs: dict[str, list[str]] = {}
    res = Result()
    notes = res.notes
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
    _migrate(root, s)
    made = set(s["made_dirs"])
    old_dirs = {d for ds in s.get("dirs", {}).values() for d in ds if d in made}
    for rel in sorted(old_files - set(want)):
        p = root / rel
        if p.exists():
            p.unlink()
            res.removed += 1
    keep_dirs = {d for ds in want_dirs.values() for d in ds}
    for rel in sorted(old_dirs - keep_dirs):
        if (root / rel).is_dir():
            shutil.rmtree(root / rel)
        s["made_dirs"] = [d for d in s["made_dirs"] if d != rel]
    existed = {d: ci(root, *d.split("/")).is_dir() for d in keep_dirs}
    new_files: dict[str, list[str]] = {}
    for it in items:
        if it.mod_id not in want_dirs:
            continue
        mine = []
        for src, rel in it.files:
            dest = ci(root, *rel.split("/"))
            same = dest.exists() and filecmp.cmp(src, dest, shallow=False)
            if dest.exists() and rel not in old_files and not same and it.mod_id not in take_over:
                res.clashes.setdefault(it.mod_id, []).append(rel)
                continue
            if not same:
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp = dest.with_name(dest.name + ".containment-tmp")
                shutil.copyfile(src, tmp)
                os.replace(tmp, dest)
                res.copied += 1
            mine.append(str(dest.relative_to(root)))
        for d in it.dirs:
            flag = ci(root, *d.split("/"), "enabled.txt")
            if flag.parent.is_dir() and not flag.exists():
                flag.touch()
                mine.append(str(flag.relative_to(root)))
        new_files[it.mod_id] = mine
    for d in keep_dirs:
        if not existed[d] and d not in s["made_dirs"]:
            s["made_dirs"].append(d)
    names = {it.mod_id: it.name for it in items}
    for mid, rels in res.clashes.items():
        n = len(rels)
        notes.append(f"{names[mid]}: {n} file{'s' if n != 1 else ''} on the server {'are' if n != 1 else 'is'} different "
                     "from Containment's copy and weren't put there by Containment, so they were left alone.")
    s["files"] = new_files
    s["dirs"] = {k: v for k, v in want_dirs.items() if v}
    m.save()
    log.info("Synced server %s: %d copied, %d removed, %d left alone", s["name"], res.copied, res.removed,
             sum(len(v) for v in res.clashes.values()))
    return res


def _same(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_size == b.stat().st_size and filecmp.cmp(a, b, shallow=False)
    except OSError:
        return False


def check(m: Manager, s: dict) -> tuple[dict[str, str], list[str]]:
    """Compare what's on the server with Containment's copies.

    Returns ({mod id: same / different / partial / missing / blocked}, names of
    mods on the server that Containment didn't send and doesn't know)."""
    root = Path(s["path"])
    if not server_root(root):
        raise Problem(f"Can't reach the server folder {root}. Is the share mounted?")
    states: dict[str, str] = {}
    claimed: set[str] = set()
    for it in plan(m, s):
        if it.blocked and not it.files:
            states[it.mod_id] = "blocked"
            continue
        present = same = 0
        for src, rel in it.files:
            claimed.add(rel.lower())
            dest = ci(root, *rel.split("/"))
            if dest.exists():
                present += 1
                same += _same(src, dest)
        for d in it.dirs:
            claimed.add(d.lower())
        n = len(it.files)
        states[it.mod_id] = ("missing" if not n or not present else "same" if same == n else
                             "partial" if same == present else "different")
    return states, _extra(root, claimed)


def _extra(root: Path, claimed: set[str]) -> list[str]:
    """Mods on the server that no mod in the profile accounts for."""
    from .core import BUILTIN
    from .scan import humanize
    out = []
    paks = ci(root, "Content", "Paks")
    if paks.is_dir():
        for p in sorted(paks.rglob("*.pak")):
            rel = str(p.relative_to(root)).lower()
            if p.name.lower().startswith(("pakchunk", "global")) or rel in claimed:
                continue
            stem = re.sub(r"(?i)_p$", "", p.stem)
            out.append(humanize(re.sub(r"^[\d_~-]+(?=[A-Za-z])", "", stem)) or p.stem)
    mods = ci(root, "Binaries", "Win64", "ue4ss", "Mods")
    if mods.is_dir():
        for d in sorted(mods.iterdir()):
            rel = str(d.relative_to(root)).lower()
            if not d.is_dir() or d.name.lower() in BUILTIN or d.name.lower() == "shared" or rel in claimed:
                continue
            if any((d / x / y).is_file() for x, y in (("Scripts", "main.lua"), ("scripts", "main.lua"),
                                                       ("dlls", "main.dll"))):
                out.append(humanize(d.name) if d.name != d.name.lower() else d.name)
    return sorted(set(out), key=str.lower)


def _migrate(root: Path, s: dict):
    """Servers synced by 0.5.6 and earlier recorded every mod folder as Containment's,
    even ones that were already there. Count a folder as Containment's only when
    every file in it is one Containment sent."""
    if "made_dirs" in s:
        return
    sent = {f.lower() for fs in s.get("files", {}).values() for f in fs}
    made = []
    for ds in s.get("dirs", {}).values():
        for d in ds:
            p = root / d
            files = [str(f.relative_to(root)).lower() for f in p.rglob("*") if f.is_file()] if p.is_dir() else []
            if all(f in sent for f in files):
                made.append(d)
    s["made_dirs"] = sorted(made)


def remove_server(m: Manager, s: dict, clean: bool):
    if clean and server_root(Path(s["path"])):
        root = Path(s["path"])
        for fs in s.get("files", {}).values():
            for rel in fs:
                (root / rel).unlink(missing_ok=True)
        _migrate(root, s)
        made = set(s["made_dirs"])
        for ds in s.get("dirs", {}).values():
            for d in ds:
                if (root / d).is_dir() and d in made:
                    shutil.rmtree(root / d)
    servers(m).remove(s)
    m.save()
