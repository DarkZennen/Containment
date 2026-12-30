"""Sharing a profile as a mod list, and importing one."""
from __future__ import annotations

import json
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import nexus
from .core import Manager, Mod
from .logs import log
from .steam import Problem

FORMAT = 1
LIST = "containment.json"   # the list inside a mod pack


def export(m: Manager, profile: str) -> dict:
    ids = m.profiles[profile]["mods"]
    mods = [x for x in m.mods if x.id in ids]
    return {"containment": FORMAT, "game": nexus.DOMAIN, "name": profile,
            "ue4ss": m.ue4ss_version,
            "mods": [{"name": x.name, "nexus_id": x.nexus_id, "file_id": x.file_id, "file_name": x.file_name,
                      "version": x.version, "kind": x.kind} for x in mods]
            + [dict(w, missing=True) for w in m.profiles[profile].get("wanted", [])]}


def _pack_mods(m: Manager, profile: str, include_off: bool) -> list:
    ids = m.profiles[profile]["mods"]
    return [x for x in m.mods if x.id in ids] + ([x for x in m.mods if x.id not in ids] if include_off else [])


def pack_size(m: Manager, profile: str, include_off: bool = False) -> int:
    ids = {x.id for x in _pack_mods(m, profile, include_off)}
    return sum(f.stat().st_size for x in m.mods if x.id in ids
               for f in (m.library / x.id / "files").rglob("*") if f.is_file())


def save_pack(m: Manager, profile: str, path: Path, progress=lambda done, total: None, include_off: bool = False):
    """Save the list together with every mod's files and changed settings, for friends without Nexus Premium.
    With `include_off`, mods switched off in this profile come along too, still switched off."""
    data = export(m, profile)
    on = m.profiles[profile]["mods"]
    mods = _pack_mods(m, profile, include_off)
    off_parts = m.profiles[profile].get("parts_off", {})
    n_on = sum(1 for x in mods if x.id in on)
    switched_on, wanted = data["mods"][:n_on], data["mods"][n_on:]   # export lists the mods on, then missing ones
    switched_off = [{"name": x.name, "nexus_id": x.nexus_id, "file_id": x.file_id, "file_name": x.file_name,
                     "version": x.version, "kind": x.kind, "off": True} for x in mods[n_on:]]
    entries = switched_on + switched_off
    data["mods"] = entries + wanted
    tmp = path.with_name(path.name + ".part")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z, \
                tempfile.TemporaryDirectory(dir=m.data, prefix="pack-") as t:
            for i, (entry, mod) in enumerate(zip(entries, mods)):
                progress(i, len(mods))
                entry.update(pack=f"mods/{mod.id}", uploaded=mod.uploaded, side=mod.side,
                             parts_off=off_parts.get(mod.id, []))
                root = m.library / mod.id / "files"
                for f in sorted(root.rglob("*")):
                    if f.is_file() and not f.is_symlink():
                        z.write(f, f"mods/{mod.id}/files/{f.relative_to(root).as_posix()}")
                ed = Path(t) / mod.id
                if m.edits(mod, profile, ed):
                    entry["settings"] = True
                    for f in sorted(ed.rglob("*")):
                        if f.is_file() and not f.is_symlink():
                            z.write(f, f"mods/{mod.id}/settings/{f.relative_to(ed).as_posix()}")
            z.writestr(LIST, json.dumps(data, indent=1))
        tmp.replace(path)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        raise Problem(f"Couldn't save the mod pack: {e}") from e
    progress(1, 1)
    log.info("Saved mod pack %s (%d mods) to %s", profile, len(mods), path)


def as_text(data: dict) -> str:
    """For pasting into Discord or a forum."""
    lines = [f"Abiotic Factor mods — {data['name']} ({len(data['mods'])})"]
    for x in data["mods"]:
        v = f" v{x['version']}" if x.get("version") else ""
        link = f" — {nexus.mod_url(x['nexus_id'])}" if x.get("nexus_id") else " — not from Nexus"
        lines.append(f"• {x['name']}{v}{link}")
    return "\n".join(lines)


def save(data: dict, path: Path):
    path.write_text(json.dumps(data, indent=1), "utf-8")
    log.info("Exported mod list %s (%d mods) to %s", data["name"], len(data["mods"]), path)


@dataclass
class Plan:
    name: str
    have: list[Mod] = field(default_factory=list)        # already installed
    get: list[dict] = field(default_factory=list)        # can come from Nexus
    manual: list[dict] = field(default_factory=list)     # not on Nexus
    packed: list[dict] = field(default_factory=list)     # files included in the pack
    pack: Path | None = None
    parts_off: dict = field(default_factory=dict)       # mod id -> parts the sender had off
    added_off: list = field(default_factory=list)       # added from the pack, switched off like the sender's


def load(path: Path) -> dict:
    pack = zipfile.is_zipfile(path)
    try:
        if pack:
            with zipfile.ZipFile(path) as z:
                data = json.loads(z.read(LIST).decode("utf-8"))
                names = set(z.namelist())
        else:
            data = json.loads(path.read_text("utf-8"))
    except KeyError as e:
        raise Problem(f"{path.name} is a zip file, but not a Containment mod pack.") from e
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        raise Problem(f"{path.name} isn't a mod list Containment can read.") from e
    if not isinstance(data, dict) or not isinstance(data.get("mods"), list) or "containment" not in data:
        raise Problem(f"{path.name} isn't a Containment mod list.")
    if data.get("game") != nexus.DOMAIN:
        raise Problem("That mod list is for a different game.")
    clean = []
    for x in data["mods"]:
        if isinstance(x, dict) and isinstance(x.get("name"), str):
            nid = str(x.get("nexus_id") or "")
            clean.append({"name": x["name"][:200], "nexus_id": nid if nid.isdigit() else "",
                          "file_id": int(x["file_id"]) if str(x.get("file_id", "")).isdigit() else 0,
                          "file_name": str(x.get("file_name") or "")[:200], "version": str(x.get("version") or "")[:40],
                          "kind": str(x.get("kind") or "")[:40],
                          "uploaded": int(x["uploaded"]) if str(x.get("uploaded", "")).isdigit() else 0,
                          "side": x.get("side") if x.get("side") in ("client", "server", "both") else "",
                          "parts_off": [str(k)[:300] for k in x.get("parts_off") or [] if isinstance(k, str)][:200],
                          "pack": "", "off": bool(x.get("off")), "settings": bool(x.get("settings"))})
            folder = str(x.get("pack") or "")
            if pack and _safe_folder(folder) and any(n.startswith(folder + "/") for n in names):
                clean[-1]["pack"] = folder
    return {"name": str(data.get("name") or path.stem)[:80], "mods": clean, "pack": path if pack else None}


def _safe_folder(folder: str) -> bool:
    parts = folder.split("/")
    return len(parts) == 2 and parts[0] == "mods" and parts[1] not in ("", ".", "..") and "\\" not in folder


def match(m: Manager, x: dict) -> Mod | None:
    for mod in m.mods:
        if x["nexus_id"] and mod.nexus_id == x["nexus_id"] and (
                (x["file_id"] and mod.file_id == x["file_id"]) or
                (x["file_name"] and mod.file_name.lower() == x["file_name"].lower()) or
                mod.name.lower() == x["name"].lower()):
            return mod
        if not x["nexus_id"] and not mod.nexus_id and mod.name.lower() == x["name"].lower():
            return mod
    return None


def plan(m: Manager, data: dict) -> Plan:
    p = Plan(data["name"], pack=data.get("pack"))
    for x in data["mods"]:
        if x.get("off"):          # switched off for the sender: add it from the pack, but leave it off
            if x.get("pack") and not match(m, x):
                p.packed.append(x)
            continue
        if mod := match(m, x):
            p.have.append(mod)
        elif x.get("pack"):
            p.packed.append(x)
        elif x["nexus_id"] and x["file_id"]:
            p.get.append(x)
        else:
            p.manual.append(x)
    return p


def unpack(m: Manager, p: Plan, progress=lambda done, total: None) -> list[str]:
    """Add the mods whose files came in the pack. Returns problems; added mods join `p.have`."""
    errs = []
    if not p.packed or not p.pack:
        return errs
    with tempfile.TemporaryDirectory(dir=m.data, prefix="pack-") as t, zipfile.ZipFile(p.pack) as z:
        root = Path(t).resolve()
        for i, x in enumerate(list(p.packed)):
            progress(i, len(p.packed))
            dest = root / x["pack"]
            try:
                for sub in ("files", "settings"):
                    prefix = f"{x['pack']}/{sub}/"
                    for info in z.infolist():
                        if not info.filename.startswith(prefix) or info.is_dir():
                            continue
                        rel = info.filename[len(prefix):]
                        target = (dest / sub / rel).resolve()
                        if root not in target.parents or ".." in rel.split("/"):
                            raise Problem(f"{x['name']} has a file with an unsafe name in the pack.")
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with z.open(info) as src, open(target, "wb") as out:
                            shutil.copyfileobj(src, out)
                mod = m.add_packed(dest / "files", x)
                if (dest / "settings").is_dir():
                    m.take_edits(mod, dest / "settings")
                (p.added_off if x.get("off") else p.have).append(mod)
                p.packed.remove(x)
                if x.get("parts_off"):
                    p.parts_off[mod.id] = x["parts_off"]
            except (Problem, OSError, zipfile.BadZipFile) as e:
                errs.append(f"{x['name']}: {e}")
            finally:
                shutil.rmtree(dest, ignore_errors=True)
    progress(1, 1)
    return errs


def apply(m: Manager, p: Plan, name: str) -> str:
    """Make (or refresh) a profile from an imported list."""
    name = name.strip() or p.name
    wanted = [{"nexus_id": x["nexus_id"], "file_id": x["file_id"], "file_name": x["file_name"], "name": x["name"]}
              for x in p.get]
    m.profiles[name] = {"mods": [x.id for x in p.have], "wanted": wanted}
    if p.parts_off:
        m.profiles[name]["parts_off"] = {k: v for k, v in p.parts_off.items() if k in m.profiles[name]["mods"]}
    m.save()
    log.info("Imported mod list as profile %s: %d installed, %d to get, %d not on Nexus",
             name, len(p.have), len(p.get), len(p.manual))
    return name
