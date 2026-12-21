"""Sharing a profile as a mod list, and importing one."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import nexus
from .core import Manager, Mod
from .logs import log
from .steam import Problem

FORMAT = 1


def export(m: Manager, profile: str) -> dict:
    ids = m.profiles[profile]["mods"]
    mods = [x for x in m.mods if x.id in ids]
    return {"containment": FORMAT, "game": nexus.DOMAIN, "name": profile,
            "ue4ss": m.ue4ss_version,
            "mods": [{"name": x.name, "nexus_id": x.nexus_id, "file_id": x.file_id, "file_name": x.file_name,
                      "version": x.version, "kind": x.kind} for x in mods]
            + [dict(w, missing=True) for w in m.profiles[profile].get("wanted", [])]}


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


def load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as e:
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
                          "kind": str(x.get("kind") or "")[:40]})
    return {"name": str(data.get("name") or path.stem)[:80], "mods": clean}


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
    p = Plan(data["name"])
    for x in data["mods"]:
        if mod := match(m, x):
            p.have.append(mod)
        elif x["nexus_id"] and x["file_id"]:
            p.get.append(x)
        else:
            p.manual.append(x)
    return p


def apply(m: Manager, p: Plan, name: str) -> str:
    """Make (or refresh) a profile from an imported list."""
    name = name.strip() or p.name
    wanted = [{"nexus_id": x["nexus_id"], "file_id": x["file_id"], "file_name": x["file_name"], "name": x["name"]}
              for x in p.get]
    m.profiles[name] = {"mods": [x.id for x in p.have], "wanted": wanted}
    m.save()
    log.info("Imported mod list as profile %s: %d installed, %d to get, %d not on Nexus",
             name, len(p.have), len(p.get), len(p.manual))
    return name
