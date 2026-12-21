"""Finding and editing the game's, UE4SS's and mods' settings files."""
from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .core import BUILTIN, Manager
from .logs import log
from .scan import saves_dir
from .steam import Problem, ci, game_running

TEXT = {".ini", ".json", ".lua", ".txt", ".cfg", ".toml", ".yaml", ".yml", ".conf"}
LIMIT = 2_000_000


@dataclass
class ConfigFile:
    group: str
    label: str
    path: Path
    note: str = ""
    game_owned: bool = False      # the game rewrites it, so it must be closed
    script: bool = False          # code rather than settings


def find(m: Manager) -> list[ConfigFile]:
    out: list[ConfigFile] = []
    if not m.game:
        return out
    sv = saves_dir(m)
    if sv:
        cfg = sv.parent / "Config"
        for sub in ("Windows", "WindowsNoEditor", "WindowsServer"):
            d = cfg / sub
            if d.is_dir():
                for f in sorted(d.glob("*.ini")):
                    if f.stat().st_size and f.stat().st_size < LIMIT:
                        out.append(ConfigFile("Game settings", f.name, f, game_owned=True,
                                              note="Abiotic Factor rewrites this when it closes, so edit it with the game closed."))
        for f in sorted(sv.glob("*/Worlds/*/SandboxSettings.ini")):
            out.append(ConfigFile("World settings", f.parent.name, f, game_owned=True,
                                  note="Sandbox settings for this world. Edit with the game closed."))
    ue = m.path("Binaries", "Win64", "ue4ss")
    for rel, note in ((("UE4SS-settings.ini",), "UE4SS's own settings."),
                      (("Mods", "mods.txt"), "Which UE4SS mods load. Mods managed by Containment use enabled.txt instead.")):
        f = ci(ue, *rel)
        if f.is_file():
            out.append(ConfigFile("UE4SS", "/".join(rel), f, note=note))
    mods = ci(ue, "Mods")
    if mods.is_dir():
        names = {d.lower(): x.name for x in m.mods for d in (n.rsplit("/", 1)[-1] for n in x.dirs)}
        for d in sorted(p for p in mods.iterdir() if p.is_dir()):
            if d.name.lower() in BUILTIN:
                continue
            title = names.get(d.name.lower(), d.name)
            for f in sorted(d.rglob("*")):
                if f.is_file() and f.suffix.lower() in TEXT and f.name.lower() not in ("enabled.txt", "disabled.txt") \
                        and f.stat().st_size < LIMIT:
                    rel = f.relative_to(d)
                    script = f.suffix.lower() == ".lua" and rel.name.lower() == "main.lua"
                    out.append(ConfigFile(f"Mod: {title}", str(rel), f, script=script,
                                          note="This is the mod's code. Change it only if the mod's page says to." if script
                                          else "Your changes are kept when the mod is switched off and back on."))
    return out


# ---------------------------------------------------------------- INI, keeping layout
@dataclass
class Entry:
    section: str
    key: str
    value: str
    line: int
    comment: str = ""        # the comment block right above it

    @property
    def kind(self) -> str:
        v = self.value.strip().strip('"')
        if v.lower() in ("true", "false"):
            return "bool"
        if re.fullmatch(r"[+-]?\d+", v):
            return "int"
        if re.fullmatch(r"[+-]?(\d+\.\d*|\.\d+)(e[+-]?\d+)?", v, re.I):
            return "float"
        return "text"


@dataclass
class Ini:
    lines: list[str]
    entries: list[Entry] = field(default_factory=list)
    newline: str = "\n"

    @classmethod
    def parse(cls, text: str) -> "Ini":
        nl = "\r\n" if "\r\n" in text else "\n"
        lines = text.split(nl)
        ini, section, notes = cls(lines, newline=nl), "", []
        for i, line in enumerate(lines):
            t = line.strip()
            if not t:
                notes = []
            elif t[0] in ";#":
                notes.append(t.lstrip(";# ").strip())
            elif t.startswith("[") and t.endswith("]"):
                section, notes = t[1:-1], []
            elif "=" in t:
                k, v = line.split("=", 1)
                ini.entries.append(Entry(section, k.strip(), v.strip(), i, " ".join(notes)))
                notes = []
        return ini

    def set(self, e: Entry, value: str):
        if "\n" in value or "\r" in value:
            raise Problem("Values can't span more than one line.")
        m = re.match(r"^(\s*[^=]*?\s*=\s*)(.*?)(\s*)$", self.lines[e.line])
        self.lines[e.line] = m[1] + value + m[3]
        e.value = value

    def text(self) -> str:
        return self.newline.join(self.lines)


# ---------------------------------------------------------------- reading and saving
def read(cf: ConfigFile) -> str:
    raw = cf.path.read_bytes()
    for enc in ("utf-8-sig", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


def check(cf: ConfigFile, text: str):
    if cf.path.suffix.lower() == ".json":
        try:
            json.loads(text)
        except ValueError as e:
            raise Problem(f"That isn't valid JSON (line {getattr(e, 'lineno', '?')}): {e}") from None


def write(cf: ConfigFile, text: str):
    if cf.game_owned and game_running():
        raise Problem("Close Abiotic Factor first. It overwrites this file when it exits.")
    check(cf, text)
    raw = cf.path.read_bytes()
    enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig" if raw[:3] == b"\xef\xbb\xbf" else "utf-8"
    bak = cf.path.with_name(cf.path.name + ".containment-bak")
    shutil.copy2(cf.path, bak)            # the version before this save
    tmp = cf.path.with_name(cf.path.name + ".containment-tmp")
    tmp.write_bytes(text.encode(enc))
    shutil.copymode(cf.path, tmp)
    os.replace(tmp, cf.path)
    log.info("Edited %s", cf.path)


def undo(cf: ConfigFile) -> bool:
    bak = cf.path.with_name(cf.path.name + ".containment-bak")
    if not bak.exists():
        return False
    if cf.game_owned and game_running():
        raise Problem("Close Abiotic Factor first.")
    os.replace(bak, cf.path)
    log.info("Restored the previous version of %s", cf.path)
    return True
