"""Mod library, deployment into the game folder, and UE4SS management."""
from __future__ import annotations

import filecmp
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath

from . import __version__
from .logs import log
from .net import opener
from .steam import Problem, ci, find_game, game_root, game_running

ARCHIVES = {".zip", ".7z", ".rar"}
PAKS = {".pak", ".ucas", ".utoc"}
CODE = {".lua", ".dll", ".pak", ".ucas", ".utoc"}
UE4SS_API = os.environ.get("CONTAINMENT_UE4SS_API",
                           "https://api.github.com/repos/igromanru/AF-UE4SS/releases/latest")
BUILTIN = {"bpml_genericfunctions", "bpmodloadermod", "cheatmanagerenablermod", "consolecommandsmod",
           "consoleenablermod", "keybinds", "linetracemod", "splitscreenmod", "shared"}


@dataclass
class Mod:
    id: str
    name: str
    version: str = ""
    nexus_id: str = ""
    source: str = ""
    kind: str = ""
    added: float = 0
    enabled: bool = False
    native: bool = False
    files: list[str] = field(default_factory=list)  # deployed, relative to game root
    dirs: list[str] = field(default_factory=list)   # UE4SS mod folders we created
    file_id: int = 0        # Nexus file this came from, when known
    file_name: str = ""     # its name with the version stripped
    uploaded: int = 0       # Nexus upload time
    update: dict = field(default_factory=dict)  # newer Nexus file, if any
    side: str = ""          # where it goes, if set by the user: client / server / both
    side_auto: str = ""     # the same, read from its Nexus page
    side_note: str = ""     # the sentence on the page that says so
    side_checked: str = ""  # the Nexus id side_auto was read for
    side_guess: str = ""    # a guess when the page doesn't say
    side_guess_how: str = ""  # files / category
    side_guess_why: str = ""  # what the guess rests on
    side_guess_stamp: str = ""  # which download the guess was made for


# Nexus download names: "Name-62-1-8-1761500000" (older) or
# "Name 62 1.8 2026-10-26T22-47Z hpm10dE6p" (current).
_NEW = re.compile(r"^(.+?) (\d+) (\S+) (\d{4}-\d\d-\d\dT\d\d-\d\dZ)(?: \w+)?(?:\s*\(\d+\))?$")
_OLD = re.compile(r"^(.+?)-(\d+)-(.+)-(\d{9,})(?:\s*\(\d+\))?$")


def parse_name(stem: str) -> tuple[str, str, str]:
    """(name, nexus id, version) from a Nexus download name, else best effort."""
    nid = ver = ""
    if m := _NEW.match(stem):
        return re.sub(r"\s+", " ", m[1]).strip(" .-") or "Mod", m[2], m[3]
    m = _OLD.match(stem)
    if m:
        stem, nid, ver = m[1], m[2], m[3].replace("-", ".")
    m = re.search(r"[\s._-]+v?(\d+(?:[._]\d+)+)$|[\s._-]+v(\d+)$", stem, re.I)
    if m:
        ver = ver or (m[1] or m[2]).replace("_", ".")
        stem = stem[: m.start()]
    name = re.sub(r"\s+", " ", stem.replace("_", " ")).strip(" .-") or "Mod"
    return name, nid, ver


def upload_time(stem: str) -> int:
    """Nexus puts the upload time in its download names (to the minute in the
    current style, so it's matched approximately)."""
    if m := _NEW.match(stem):
        import calendar
        return calendar.timegm(time.strptime(m[4], "%Y-%m-%dT%H-%MZ"))
    m = re.search(r"-(\d{10})(?:\s*\(\d+\))?$", stem)
    return int(m[1]) if m else 0


@dataclass
class Origin:
    """What Nexus told us about a download, when it came through Nexus."""
    mod_id: int
    file_id: int
    mod_name: str
    file_name: str
    version: str = ""
    uploaded: int = 0
    main: bool = True


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "mod"


def _seven_zip() -> str:
    for c in (os.environ.get("CONTAINMENT_7ZZ"), shutil.which("7zz"), shutil.which("7z")):
        if c and Path(c).exists():
            return c
    raise Problem("No 7-Zip program was found to open the archive.")


def extract(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([_seven_zip(), "x", "-y", "-bd", "-p-", f"-o{dest}", "--", str(archive)],
                       capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        raise Problem(f"Couldn't open {archive.name}. It may be damaged, incomplete or password protected.")
    _sanitise(dest)


def _sanitise(root: Path) -> None:
    """Drop links, and make everything readable and deletable again."""
    for d, dirs, files in os.walk(root):
        for n in dirs + files:
            p = Path(d, n)
            if p.is_symlink():
                p.unlink()
        dirs[:] = [x for x in dirs if Path(d, x).is_dir()]
        for n in dirs:
            os.chmod(Path(d, n), 0o755)
        for n in files:
            if Path(d, n).exists():
                os.chmod(Path(d, n), 0o644)


def _walk(root: Path) -> list[PurePosixPath]:
    return sorted(PurePosixPath(p.relative_to(root)) for p in root.rglob("*")
                  if p.is_file() and not p.is_symlink())


def analyse(root: Path, fallback: str) -> tuple[list[tuple[PurePosixPath, tuple[str, ...]]], list[str], str]:
    """Work out where each file goes.

    Returns (plan, ue4ss mod folder names, kind). Destinations are relative to
    the game root as path parts."""
    files = _walk(root)
    mods_dir = ("Binaries", "Win64", "ue4ss", "Mods")
    mod_roots: dict[PurePosixPath, str] = {}
    for f in files:
        low = [p.lower() for p in f.parts]
        for marker, leaf in (("scripts", "main.lua"), ("dlls", "main.dll")):
            if len(low) >= 2 and low[-1] == leaf and low[-2] == marker:
                r = f.parent.parent
                mod_roots[r] = r.name or re.sub(r"[^\w.-]+", "", fallback) or "Mod"
    # A mod nested in another mod belongs to the outer one.
    mod_roots = {r: n for r, n in mod_roots.items() if not any(o != r and o in r.parents for o in mod_roots)}

    plan: list[tuple[PurePosixPath, tuple[str, ...]]] = []
    has_pak = False
    for f in files:
        low = [p.lower() for p in f.parts]
        if f.suffix.lower() in PAKS:
            has_pak = True
            sub = "LogicMods" if "logicmods" in low else "~mods" if "~mods" in low else None
            plan.append((f, ("Content", "Paks", *([sub] if sub else []), f.name)))
            continue
        owner = next((r for r in mod_roots if r in f.parents), None)
        if owner is not None:
            plan.append((f, (*mods_dir, mod_roots[owner], *f.relative_to(owner).parts)))
        elif "shared" in low[:-1] and f.suffix.lower() == ".lua":
            i = low.index("shared")
            plan.append((f, (*mods_dir, "shared", *f.parts[i + 1 :])))

    names = sorted(set(mod_roots.values()), key=str.lower)
    if len({n.lower() for n in names}) != len(mod_roots):
        raise Problem("This download contains several versions of the same mod. Extract it, then add "
                      "only the folder you want.")
    seen: dict[tuple, PurePosixPath] = {}
    for src, dst in plan:
        key = tuple(p.lower() for p in dst)
        if key in seen and not filecmp.cmp(root / src, root / seen[key], shallow=False):
            raise Problem(f"This download contains more than one version of {src.name}. Extract it, then "
                          "add only the folder you want.")
        seen[key] = src
    if not plan:
        raise Problem("No UE4SS or pak mod files were found in there.")
    kind = "UE4SS + Pak" if names and has_pak else "UE4SS" if names else "Pak" if has_pak else "UE4SS library"
    for n in names:
        if n.lower() in BUILTIN:
            raise Problem(f"“{n}” is part of UE4SS itself. Install or update UE4SS instead.")
    return plan, names, kind


def part_key(dst: tuple[str, ...]) -> str | None:
    """Which part of a mod a destination belongs to: each set of pak files
    (.pak/.ucas/.utoc with one name) and each UE4SS mod folder is a part."""
    low = [p.lower() for p in dst]
    if low[:2] == ["content", "paks"] and "." in low[-1]:
        return "pak:" + low[-1].rsplit(".", 1)[0]
    if low[:4] == ["binaries", "win64", "ue4ss", "mods"] and len(low) > 5 and low[4] != "shared":
        return "ue4ss:" + low[4]
    return None


def part_name(dst: tuple[str, ...]) -> str:
    """A readable name for the part a destination belongs to."""
    from .scan import humanize
    if [p.lower() for p in dst[:2]] == ["content", "paks"]:
        stem = dst[-1].rsplit(".", 1)[0]
        stem = re.sub(r"(?i)_p$", "", stem)
        stem = re.sub(r"^[\d_~-]+(?=[A-Za-z])", "", stem)  # load-order prefixes like 0000_ or zzz_
        return humanize(stem) or dst[-1]
    return humanize(dst[4]) if dst[4] != dst[4].lower() else dst[4]


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(base) / "containment"


class Manager:
    def __init__(self, data: Path | None = None, home: Path | None = None):
        self.data = data or data_dir()
        self.home = home
        self.library = self.data / "library"
        self.library.mkdir(parents=True, exist_ok=True)
        self.state_file = self.data / "state.json"
        self.mods: list[Mod] = []
        self.game: Path | None = None
        self.active = True          # master switch
        self.ue4ss_version = ""
        self.ue4ss_files: list[str] = []
        # Named sets of mods that are on: {"mods": [ids], "wanted": [{nexus_id, file_id, name}]}
        self.profiles: dict[str, dict] = {}
        self.profile = "Default"
        self.extra: dict = {}       # state for game build, servers, backups, crash finder
        self._parts_cache: dict = {}
        self._load()
        if not self.profiles:
            self.profiles = {"Default": {"mods": [m.id for m in self.mods if m.enabled], "wanted": []}}
        if self.profile not in self.profiles:
            self.profile = next(iter(self.profiles))
        if not self.game or not game_root(self.game):
            self.game = find_game(self.home) or None
            if self.game:
                log.info("Found the game at %s", self.game)

    # ---- state
    def _load(self):
        try:
            s = json.loads(self.state_file.read_text("utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            keep = self.state_file.with_suffix(f".broken-{int(time.time())}")
            self.state_file.replace(keep)
            return
        self.game = Path(s["game"]) if s.get("game") else None
        self.active = s.get("active", True)
        self.ue4ss_version = s.get("ue4ss_version", "")
        self.ue4ss_files = s.get("ue4ss_files", [])
        known = Mod.__dataclass_fields__
        self.mods = [Mod(**{k: v for k, v in m.items() if k in known}) for m in s.get("mods", [])]
        self.profiles = s.get("profiles") or {}
        self.profile = s.get("profile") or "Default"
        self.extra = s.get("extra") or {}

    def save(self):
        import threading
        tmp = self.state_file.with_suffix(f".tmp{os.getpid()}-{threading.get_ident()}")
        tmp.write_text(json.dumps({
            "game": str(self.game) if self.game else "", "active": self.active,
            "ue4ss_version": self.ue4ss_version, "ue4ss_files": self.ue4ss_files,
            "profiles": self.profiles, "profile": self.profile, "extra": self.extra,
            "mods": [asdict(m) for m in self.mods]}, indent=1), "utf-8")
        os.replace(tmp, self.state_file)

    # ---- game
    def set_game(self, path: Path):
        g = game_root(path)
        if not g:
            raise Problem("That folder doesn't contain Abiotic Factor. Pick the AbioticFactor folder "
                          "inside steamapps/common.")
        if g == self.game:
            return
        if any(m.files or m.dirs for m in self.mods):
            raise Problem("Switch mods off first, so nothing is left behind in the old game folder.")
        self.game, self.ue4ss_version, self.ue4ss_files = g, "", []
        self.save()
        log.info("Game folder set to %s", g)

    def _ready(self) -> Path:
        if not self.game or not game_root(self.game):
            raise Problem("Abiotic Factor wasn't found. Set the game folder first.")
        if game_running():
            raise Problem("Abiotic Factor is running. Close it before changing mods.")
        return self.game

    def path(self, *parts: str) -> Path:
        return ci(self.game, *parts)

    @property
    def win64(self) -> Path:
        return self.path("Binaries", "Win64")

    # ---- library
    def _dir(self, m: Mod) -> Path:
        return self.library / m.id

    def add(self, src: Path, origin: Origin | None = None) -> Mod | None:
        """Import an archive, folder or loose file. Returns None if it turned
        out to be UE4SS itself, which is installed straight away."""
        src = Path(src)
        if not src.exists():
            raise Problem(f"{src.name} no longer exists.")
        stem = src.name if src.is_dir() else src.stem
        name, nid, ver = parse_name(stem)
        fname, uploaded, fid = name, upload_time(stem), 0
        if origin:
            fname = parse_name(origin.file_name)[0]
            name = origin.mod_name if origin.main else f"{origin.mod_name} – {fname}"
            nid, fid, uploaded = str(origin.mod_id), origin.file_id, origin.uploaded or uploaded
            ver = origin.version or ver
        with tempfile.TemporaryDirectory(dir=self.data, prefix="import-") as t:
            staged = Path(t) / "files"
            if src.is_dir():
                if self.data.resolve() in (src.resolve(), *src.resolve().parents) or \
                        src.resolve() in self.data.resolve().parents:
                    raise Problem("That folder can't be added as a mod.")
                # Keep the folder's own name: for a UE4SS mod it's the mod name.
                shutil.copytree(src, staged / src.name, symlinks=True)
                _sanitise(staged)
            elif src.suffix.lower() in ARCHIVES:
                extract(src, staged)
            elif src.suffix.lower() in PAKS:
                staged.mkdir()
                for sib in src.parent.iterdir():  # .pak/.ucas/.utoc travel together
                    if sib.stem == src.stem and sib.suffix.lower() in PAKS:
                        shutil.copyfile(sib, staged / sib.name)
            else:
                raise Problem(f"{src.name} isn't a .zip, .7z, .rar, .pak or folder.")

            if any(f.name.lower() == "ue4ss.dll" for f in _walk(staged)):
                self._install_ue4ss(staged, ver)
                return None
            plan, _, kind = analyse(staged, name)

            # The file Nexus offered as an update wins; names often change between versions.
            old = next((m for m in self.mods if nid and m.nexus_id == nid and fid and
                        fid in (m.file_id, m.update.get("id"))), None) or next(
                (m for m in self.mods if m.nexus_id == nid and
                 (m.file_name or m.name).lower() in (fname.lower(), name.lower())), None)
            m = Mod(id=old.id if old else self._new_id(name), name=name, file_id=fid, file_name=fname, uploaded=uploaded, version=ver, nexus_id=nid,
                    source=src.name, kind=kind, added=time.time(),
                    native=any(f.suffix.lower() in (".dll", ".exe") for f, _ in plan))
            if old:
                return self._replace(old, m, staged)
            d = self._dir(m)
            d.mkdir()
            os.rename(staged, d / "files")
        self.mods.append(m)
        self.mods.sort(key=lambda x: x.name.lower())
        self.save()
        log.info("Added %s (%s%s) from %s", m.name, m.kind, f", v{m.version}" if m.version else "", src.name)
        self._fulfil(m)
        return m

    def add_packed(self, files: Path, info: dict) -> Mod:
        """Add a mod from a shared mod pack: `files` is its library folder as the sender had it,
        and `info` what their list said about it (name, Nexus link, version)."""
        name = info.get("name") or "Mod"
        with tempfile.TemporaryDirectory(dir=self.data, prefix="import-") as t:
            staged = Path(t) / "files"
            shutil.copytree(files, staged, symlinks=True)
            _sanitise(staged)
            if not _walk(staged):
                raise Problem(f"{name} has no files in the pack.")
            if any(f.name.lower() == "ue4ss.dll" for f in _walk(staged)):
                raise Problem(f"{name} in the pack is UE4SS itself; install UE4SS from Containment instead.")
            plan, _, kind = analyse(staged, name)
            m = Mod(id=self._new_id(name), name=name, version=info.get("version", ""),
                    nexus_id=info.get("nexus_id", ""), file_id=info.get("file_id", 0),
                    file_name=info.get("file_name", ""), uploaded=info.get("uploaded", 0),
                    source="mod pack", kind=kind, added=time.time(), side=info.get("side", ""),
                    native=any(f.suffix.lower() in (".dll", ".exe") for f, _ in plan))
            d = self._dir(m)
            d.mkdir()
            os.rename(staged, d / "files")
        self.mods.append(m)
        self.mods.sort(key=lambda x: x.name.lower())
        self.save()
        log.info("Added %s (%s) from a mod pack", m.name, m.kind)
        return m

    # ---- profiles
    def _fulfil(self, m: Mod):
        """A mod a shared list asked for has arrived: put it in that profile,
        and switch it on if that profile is the one in use."""
        for name, p in self.profiles.items():
            hit = next((w for w in p.get("wanted", []) if w.get("nexus_id") and w["nexus_id"] == m.nexus_id and
                        (w.get("file_id") == m.file_id or (w.get("file_name") or "").lower() == m.file_name.lower())),
                       None)
            if hit:
                p["wanted"].remove(hit)
                if m.id not in p["mods"]:
                    p["mods"].append(m.id)
                self.save()
                if name == self.profile and not m.enabled:
                    try:
                        self.set_enabled(m, True)
                    except Problem as e:
                        log.warning("Couldn't switch on %s for profile %s: %s", m.name, name, e)

    def switch_profile(self, name: str) -> list[str]:
        """Make the mods that are on match a profile. Returns problems."""
        if name not in self.profiles:
            raise Problem(f"There's no profile called {name}.")
        if self.active:
            self._ready()
        want = set(self.profiles[name]["mods"])
        errs = []
        # Off first (their settings go to the old profile), so a mod leaving
        # can't block one arriving.
        for m in [m for m in self.mods if m.enabled and m.id not in want]:
            try:
                self.set_enabled(m, False, remember=False)
            except Problem as e:
                errs.append(f"{m.name}: {e}")
        # UE4SS mods in both profiles: take them out under the old profile's
        # settings and put them back with the new one's.
        swap = [m for m in self.mods if m.enabled and m.id in want and
                (m.dirs or self.parts_off(m) != self.parts_off(m, name))] if self.active else []
        for m in swap:
            self._undeploy(m)
        self.profile = name
        for m in swap:
            try:
                self._deploy(m)
            except Problem as e:
                errs.append(f"{m.name}: {e}")
        for m in [m for m in self.mods if not m.enabled and m.id in want]:
            try:
                self.set_enabled(m, True, remember=False)
            except Problem as e:
                errs.append(f"{m.name}: {e}")
        self.save()
        log.info("Switched to profile %s%s", name, f" ({len(errs)} problem(s))" if errs else "")
        return errs

    def new_profile(self, name: str, copy: bool = True):
        name = name.strip()
        if not name:
            raise Problem("Give the profile a name.")
        if name in self.profiles:
            raise Problem(f"There's already a profile called {name}.")
        self.profiles[name] = {"mods": [m.id for m in self.mods if m.enabled] if copy else [], "wanted": []}
        if copy:  # start from this profile's mod settings, as they are right now
            for m in self.mods:
                dest = self._dir(m) / "overlays" / _slug(name)
                if m.dirs and self.game and any((self.game / d).exists() for d in m.dirs):
                    self._save_edits(m, dest)
                elif (src := self._dir(m) / "overlays" / _slug(self.profile)).is_dir():
                    shutil.copytree(src, dest, dirs_exist_ok=True)
        self.save()

    def rename_profile(self, old: str, new: str):
        new = new.strip()
        if not new or new in self.profiles:
            raise Problem("Pick a name that isn't already used.")
        self.profiles = {(new if k == old else k): v for k, v in self.profiles.items()}
        for m in self.mods:
            src = self._dir(m) / "overlays" / _slug(old)
            if src.is_dir() and _slug(old) != _slug(new):
                shutil.rmtree(self._dir(m) / "overlays" / _slug(new), ignore_errors=True)
                src.rename(self._dir(m) / "overlays" / _slug(new))
        if self.profile == old:
            self.profile = new
        for s in self.extra.get("servers", []):
            if s.get("profile") == old:
                s["profile"] = new
        self.save()

    def delete_profile(self, name: str):
        if name == self.profile:
            raise Problem("Switch to another profile before deleting this one.")
        if len(self.profiles) <= 1:
            raise Problem("You need at least one profile.")
        self.profiles.pop(name, None)
        for m in self.mods:
            shutil.rmtree(self._dir(m) / "overlays" / _slug(name), ignore_errors=True)
        self.save()

    def _overlay(self, m: Mod, profile: str | None = None) -> Path:
        """Where this profile keeps the settings files a UE4SS mod saved or the
        user edited. A profile's first use starts from the shared copy."""
        d = self._dir(m) / "overlays" / _slug(profile or self.profile)
        if not d.exists():
            for start in (self._dir(m) / "overlay", self._dir(m) / "overlays" / "_shared"):
                if start.is_dir():
                    shutil.copytree(start, d)
                    break
        return d

    def edits(self, m: Mod, profile: str, into: Path) -> bool:
        """Copy the settings files the user changed in a UE4SS mod for `profile` into `into`
        (laid out like the game folder). Returns whether there were any."""
        if profile == self.profile and m.dirs:
            self._save_edits(m, into)          # the live files in the game folder
        else:
            ov = self._dir(m) / "overlays" / _slug(profile)
            for start in (ov, self._dir(m) / "overlay", self._dir(m) / "overlays" / "_shared"):
                if start.is_dir():
                    shutil.copytree(start, into)
                    break
        return into.is_dir() and any(_walk(into))

    def take_edits(self, m: Mod, src: Path):
        """Use these settings files as where every profile starts for this mod."""
        d = self._dir(m) / "overlays" / "_shared"
        shutil.rmtree(d, ignore_errors=True)
        shutil.copytree(src, d)

    def _new_id(self, name: str) -> str:
        base, i = _slug(name), 1
        mid = base
        while (self.library / mid).exists():
            i += 1
            mid = f"{base}-{i}"
        return mid

    def _replace(self, old: Mod, new: Mod, staged: Path) -> Mod:
        was_on = old.enabled
        deployed = bool(old.files or old.dirs)
        if deployed:
            self._ready()
            self._undeploy(old)
        d, backup = self._dir(old), self._dir(old) / "files.old"
        os.rename(d / "files", backup)
        os.rename(staged, d / "files")
        # Keep the user's settings, but never lay old edited scripts over new code.
        ov, ov_old = d / "overlays", d / "overlays.old"
        shutil.rmtree(ov_old, ignore_errors=True)
        legacy = d / "overlay"
        if legacy.is_dir():
            ov.mkdir(exist_ok=True)
            if not (ov / "_shared").exists():
                shutil.move(legacy, ov / "_shared")
            else:
                shutil.rmtree(legacy)
        if ov.exists():
            shutil.copytree(ov, ov_old)
            # Keep edited code files unless the update changed that same file,
            # so settings kept in config.lua survive while new code isn't hidden.
            def where(root: Path, name: str) -> dict:
                try:
                    pl, _, _ = analyse(root, name)
                except Problem:
                    return {}
                return {"/".join(dst).lower(): root / src for src, dst in pl}
            before, after = where(backup, old.name), where(d / "files", new.name)
            for prof in (p for p in ov.iterdir() if p.is_dir()):
                for f in _walk(prof):
                    if f.suffix.lower() not in CODE:
                        continue
                    key = str(f).lower()
                    a, b = before.get(key), after.get(key)
                    if a and b and not filecmp.cmp(a, b, shallow=False):
                        (prof / f).unlink()
        idx = self.mods.index(old)
        new.enabled = was_on
        self.mods[idx] = new
        try:
            if deployed:
                self._deploy(new)
        except Exception:
            shutil.rmtree(d / "files")
            os.rename(backup, d / "files")
            shutil.rmtree(ov, ignore_errors=True)
            if ov_old.exists():
                ov_old.rename(ov)
            self.mods[idx] = old
            self._deploy(old)
            self.save()
            raise
        shutil.rmtree(backup)
        log.info("Updated %s to %s from %s", new.name, new.version or "a new version", new.source)
        shutil.rmtree(ov_old, ignore_errors=True)
        self.save()
        return new

    def remove(self, m: Mod):
        if m.files or m.dirs:
            self._ready()
            self._undeploy(m)
        shutil.rmtree(self._dir(m), ignore_errors=True)
        self.mods.remove(m)
        for p in self.profiles.values():
            if m.id in p["mods"]:
                p["mods"].remove(m.id)
            p.get("parts_off", {}).pop(m.id, None)
        self._parts_cache.pop(m.id, None)
        self.save()
        log.info("Removed %s", m.name)

    # ---- enable / disable
    def set_enabled(self, m: Mod, on: bool, remember: bool = True):
        """Switch a mod on or off. remember=False leaves the profile alone
        (used by the crash finder's temporary changes)."""
        if self.active:
            self._ready()
            if on and not (m.files or m.dirs):
                self._deploy(m)
            elif not on and (m.files or m.dirs):
                self._undeploy(m)
        m.enabled = on
        if remember:
            ids = self.profiles.setdefault(self.profile, {"mods": [], "wanted": []})["mods"]
            if on and m.id not in ids:
                ids.append(m.id)
            elif not on and m.id in ids:
                ids.remove(m.id)
        self.save()
        log.info("%s %s%s", "Turned on" if on else "Turned off", m.name, "" if self.active else " (mods are paused)")

    def set_active(self, on: bool):
        """Master switch: take every mod and the UE4SS loader out of the game
        (or put them back) without forgetting which mods are on."""
        self._ready()
        loader, parked = self.win64 / "dwmapi.dll", self.win64 / "dwmapi.dll.containment-off"
        if on:
            if parked.exists() and not loader.exists():
                parked.rename(loader)
            done = []
            try:
                for m in self.mods:
                    if m.enabled and not (m.files or m.dirs):
                        self._deploy(m)
                        done.append(m)
            except Exception:
                for m in done:
                    self._undeploy(m)
                if loader.exists() and self.ue4ss_installed(any_state=True):
                    loader.rename(parked)
                self.save()
                raise
        else:
            for m in self.mods:
                if m.files or m.dirs:
                    self._undeploy(m)
            if loader.exists() and (self.win64 / "ue4ss").exists():
                os.replace(loader, parked)
        self.active = on
        self.save()
        log.info("Mods %s", "back in the game" if on else "paused: taken out of the game folder")

    def missing(self, m: Mod) -> bool:
        """True when Steam or the user removed files this mod put in place."""
        return bool(self.game and m.files and any(not (self.game / f).exists() for f in m.files))

    def repair(self, m: Mod):
        self._ready()
        self._undeploy(m)
        self._deploy(m)
        self.save()

    # ---- parts
    def part_keys(self, m: Mod) -> dict[str, str]:
        """{part key: readable name} for every part of a mod, in order."""
        stamp = (m.id, m.file_id, m.uploaded, m.source)
        hit = self._parts_cache.get(m.id)
        if hit and hit[0] == stamp:
            return hit[1]
        out: dict[str, str] = {}
        try:
            plan, _, _ = analyse(self._dir(m) / "files", m.name)
        except (Problem, OSError):
            plan = []
        for _src, dst in plan:
            k = part_key(dst)
            if k and k not in out:
                out[k] = part_name(dst)
        self._parts_cache[m.id] = (stamp, out)
        return out

    def parts(self, m: Mod) -> list[tuple[str, str, bool]]:
        """(key, name, on) for each part, when the mod has more than one."""
        keys = self.part_keys(m)
        if len(keys) < 2:
            return []
        off = set(self.parts_off(m))
        return [(k, n, k not in off) for k, n in keys.items()]

    def parts_off(self, m: Mod, profile: str | None = None) -> list[str]:
        return list(self.profiles.get(profile or self.profile, {}).get("parts_off", {}).get(m.id, []))

    def _set_parts_off(self, m: Mod, off, profile: str | None = None):
        prof = self.profiles.setdefault(profile or self.profile, {"mods": [], "wanted": []})
        table = prof.setdefault("parts_off", {})
        off = sorted(set(off))
        if off:
            table[m.id] = off
        else:
            table.pop(m.id, None)

    def set_part(self, m: Mod, key: str, on: bool, remember: bool = True):
        """Switch one part of a mod on or off (in the current profile)."""
        off = set(self.parts_off(m))
        (off.discard if on else off.add)(key)
        self._apply_parts(m, off)
        log.info("%s part %s of %s", "Turned on" if on else "Turned off", key, m.name)

    def _apply_parts(self, m: Mod, off):
        before = self.parts_off(m)
        self._set_parts_off(m, off)
        if self.active and m.enabled and (m.files or m.dirs):
            self._ready()
            self._undeploy(m)
            try:
                self._deploy(m)
            except Problem:
                self._set_parts_off(m, before)
                self._deploy(m)
                raise
        self.save()

    def guess_side(self, m: Mod, category: str = "") -> None:
        """Guess where a mod goes from what's inside it, then its Nexus category,
        for when its page doesn't say."""
        from . import sides
        root = self._dir(m) / "files"
        names = sides.pak_names(p for p in root.rglob("*") if p.is_file()) if root.is_dir() else set()
        side, why = sides.from_names(names)
        how = "files" if side else ""
        if not side and (side := sides.from_category(category)):
            how, why = "category", f"it's in the “{category}” category on Nexus"
        m.side_guess, m.side_guess_how, m.side_guess_why = side, how, why
        m.side_guess_stamp = self.guess_stamp(m)

    @staticmethod
    def guess_stamp(m: Mod) -> str:
        return f"{m.file_id}:{m.uploaded}:{m.source}:{m.nexus_id}"

    # ---- duplicates
    def duplicates(self, m: Mod) -> list[Mod]:
        """Other mods whose files are all part of this one, usually the same
        mod found in the game folder before it was downloaded from Nexus."""
        mine = set(self.part_keys(m))
        if not mine:
            return []

        def rank(x, keys):  # the copy to keep: linked to Nexus, then the bigger, then the newer
            return (bool(x.nexus_id), len(keys), x.added)
        out = []
        for o in self.mods:
            if o is m or (o.nexus_id and m.nexus_id and o.nexus_id != m.nexus_id):
                continue
            theirs = set(self.part_keys(o))
            if theirs and theirs <= mine and rank(m, mine) > rank(o, theirs):
                out.append(o)
        return out

    def duplicate_of(self, o: Mod) -> Mod | None:
        """The mod that already contains all of this one's files, if any."""
        return next((m for m in self.mods if m is not o and o in self.duplicates(m)), None)

    def merge(self, m: Mod, others: list[Mod]) -> list[str]:
        """Fold duplicate mods into `m`. Each profile keeps what it had on: the
        parts that came from a mod that was on stay on, the others go off.
        Their saved UE4SS settings move over too. Returns problems."""
        others = [o for o in others if o in self.duplicates(m)]
        if not others:
            return []
        keys = self.part_keys(m)
        errs = []
        for o in others:  # take them out of the game first, keeping their settings
            if o.files or o.dirs:
                self._ready()
                self._undeploy(o)
        for name, prof in self.profiles.items():
            mods = prof.setdefault("mods", [])
            off = set(self.parts_off(m, name)) if m.id in mods else set(keys)
            touched = False
            for o in others:
                theirs = set(self.part_keys(o))
                if o.id in mods:
                    off -= theirs
                    touched = True
                    mods.remove(o.id)
                else:
                    off |= theirs
            if touched and m.id not in mods:
                mods.append(m.id)
            if m.id in mods:
                self._set_parts_off(m, off & set(keys), name)
            for o in others:
                prof.get("parts_off", {}).pop(o.id, None)
        for o in others:  # their saved settings, per profile
            src_root = self._dir(o) / "overlays"
            for ov in (src_root.iterdir() if src_root.is_dir() else []):
                shutil.copytree(ov, self._dir(m) / "overlays" / ov.name, dirs_exist_ok=True)
            legacy = self._dir(o) / "overlay"
            if legacy.is_dir():
                shutil.copytree(legacy, self._dir(m) / "overlays" / "_shared", dirs_exist_ok=True)
            if not m.nexus_id and o.nexus_id:
                m.nexus_id = o.nexus_id
            if not m.side and o.side:
                m.side = o.side
            shutil.rmtree(self._dir(o), ignore_errors=True)
            self.mods.remove(o)
            self._parts_cache.pop(o.id, None)
            log.info("Merged %s into %s", o.name, m.name)
        want = m.id in self.profiles.get(self.profile, {}).get("mods", [])
        if m.files or m.dirs:
            self._undeploy(m)
        m.enabled = False
        if want:
            try:
                self.set_enabled(m, True, remember=False)
            except Problem as e:
                errs.append(f"{m.name}: {e}")
        self.save()
        return errs

    def _owner(self, rel: str) -> str | None:
        low = rel.lower()
        return next((o.name for o in self.mods if any(f.lower() == low for f in o.files)), None)

    def _deploy(self, m: Mod):
        root = self._dir(m) / "files"
        plan, names, _ = analyse(root, m.name)
        if len(self.part_keys(m)) > 1 and (off := set(self.parts_off(m))):  # parts switched off stay out
            plan = [(src, dst) for src, dst in plan if part_key(dst) not in off]
            names = [n for n in names if "ue4ss:" + n.lower() not in off]
        mods = self.path("Binaries", "Win64", "ue4ss", "Mods")
        for n in names:
            d = ci(mods, n)
            if d.exists():
                rel = str(d.relative_to(self.game))
                who = next((o.name for o in self.mods if rel in o.dirs), None)
                raise Problem(f"“{who}” already installs a mod folder called {n}. Turn that off first." if who else
                              f"There's already a “{n}” folder in ue4ss/Mods that Containment didn't put there. "
                              "Move or delete it, then turn this mod on.")
        todo = []
        for src, dst in plan:
            target = self.path(*dst)
            rel = str(target.relative_to(self.game))
            if target.exists():
                if dst[3:4] == ("Mods",) and dst[4:5] == ("shared",) and filecmp.cmp(root / src, target, False):
                    continue
                who = self._owner(rel)
                raise Problem(f"{target.name} is already used by “{who}”. Turn that off first." if who else
                              f"{target.name} already exists in the game folder and Containment didn't put it "
                              "there. Move or delete it, then turn this mod on.")
            todo.append((root / src, target, rel))

        m.files, m.dirs = [], [str(ci(mods, n).relative_to(self.game)) for n in names]
        # Recorded before copying, so an interrupted copy can still be undone.
        m.files = [r for _, _, r in todo]
        self.save()
        log.info("Copying %s into the game: %s", m.name, ", ".join(m.files[:12]) + (" …" if len(m.files) > 12 else ""))
        try:
            for src, target, _ in todo:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, target)
            for rel in m.dirs:
                flag = ci(self.game / rel, "enabled.txt")
                if not flag.exists():
                    flag.touch()
                    m.files.append(str(flag.relative_to(self.game)))
            ov = self._overlay(m)
            for f in (_walk(ov) if ov.exists() else []):
                t = self.path(*f.parts)
                t.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ov / f, t)
        except OSError as e:
            log.error("Copying %s failed: %s", m.name, e)
            self._undeploy(m, keep_edits=False)
            raise Problem(f"Couldn't copy the mod into the game folder: {e.strerror or e}") from e

    def _save_edits(self, m: Mod, ov: Path):
        """Copy the settings a UE4SS mod has in the game folder (anything that
        differs from its download) into an overlay folder."""
        root = self._dir(m) / "files"
        plan, _, _ = analyse(root, m.name)
        orig = {str(self.path(*dst).relative_to(self.game)).lower(): root / src for src, dst in plan}
        fresh = []
        for rel in m.dirs:
            d = self.game / rel
            for f in (_walk(d) if d.exists() else []):
                p = d / f
                r = p.relative_to(self.game)
                if f.name.lower() == "enabled.txt":
                    continue
                o = orig.get(str(r).lower())
                if o is None or not filecmp.cmp(o, p, shallow=False):
                    fresh.append((p, r))
        if any((self.game / r).exists() for r in m.dirs):
            tmp = ov.with_name(ov.name + ".new")
            tmp.parent.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(tmp, ignore_errors=True)
            for p, r in fresh:
                (tmp / r).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, tmp / r)
            shutil.rmtree(ov, ignore_errors=True)
            if tmp.exists():
                tmp.rename(ov)

    def _undeploy(self, m: Mod, keep_edits: bool = True):
        if keep_edits and m.dirs:
            self._save_edits(m, self._overlay(m))
        parents = set()
        for rel in m.files:
            p = self.game / rel
            p.unlink(missing_ok=True)
            parents.add(p.parent)
        for rel in m.dirs:
            if (self.game / rel).exists():
                shutil.rmtree(self.game / rel)
        for p in parents:  # only folders that mods created
            if p.name.lower() in ("logicmods", "~mods") or "shared" in p.parts:
                try:
                    p.rmdir()
                except OSError:
                    pass
        m.files, m.dirs = [], []
        self.save()

    def unmanaged(self) -> list[str]:
        """UE4SS mods and paks in the game that were installed by hand."""
        if not self.game:
            return []
        mine_d = {d.lower() for m in self.mods for d in m.dirs}
        mine_f = {f.lower() for m in self.mods for f in m.files}
        out = []
        mods = self.path("Binaries", "Win64", "ue4ss", "Mods")
        if mods.is_dir():
            for d in sorted(mods.iterdir()):
                if d.is_dir() and d.name.lower() not in BUILTIN and \
                        str(d.relative_to(self.game)).lower() not in mine_d:
                    out.append(str(d.relative_to(self.game)))
        paks = self.path("Content", "Paks")
        if paks.is_dir():
            for p in sorted(paks.rglob("*")):
                if p.suffix.lower() == ".pak" and not p.name.lower().startswith(("pakchunk", "global")) and \
                        str(p.relative_to(self.game)).lower() not in mine_f:
                    out.append(str(p.relative_to(self.game)))
        return out

    # ---- UE4SS
    def ue4ss_installed(self, any_state: bool = False) -> bool:
        if not self.game:
            return False
        w = self.win64
        loader = ci(w, "dwmapi.dll").exists() or (
            (any_state or not self.active) and (w / "dwmapi.dll.containment-off").exists())
        return loader and ci(w, "ue4ss", "UE4SS.dll").exists()

    def log_file(self) -> Path | None:
        if not self.game:
            return None
        return ci(self.win64, "ue4ss", "UE4SS.log")

    def _fetch(self, url: str, accept: str):
        req = urllib.request.Request(url, headers={"User-Agent": f"Containment/{__version__}", "Accept": accept})
        return opener().open(req, timeout=30)

    def latest_ue4ss(self) -> dict:
        try:
            with self._fetch(UE4SS_API, "application/vnd.github+json") as r:
                rel = json.load(r)
        except (OSError, ValueError) as e:
            raise Problem("Couldn't reach GitHub to look up UE4SS. Check your connection, or download "
                          "the zip from Nexus Mods and add it here.") from e
        assets = [a for a in rel.get("assets", []) if Path(a["name"]).suffix.lower() in ARCHIVES]
        # The release can also hold the dedicated-server loader and dev builds.
        assets.sort(key=lambda a: (any(w in a["name"].lower() for w in ("dev", "server", "version")), -a["size"]))
        return {"version": rel.get("tag_name", "").lstrip("vV"), "assets": assets}

    def download_ue4ss(self, rel: dict, progress=lambda done, total: None):
        self._ready()
        with tempfile.TemporaryDirectory(dir=self.data, prefix="ue4ss-") as t:
            for i, a in enumerate(rel["assets"]):
                f = Path(t) / f"{i}{Path(a['name']).suffix.lower()}"
                h, done = hashlib.sha256(), 0
                try:
                    with self._fetch(a["browser_download_url"], "application/octet-stream") as r, f.open("wb") as o:
                        while chunk := r.read(1 << 16):
                            o.write(chunk)
                            h.update(chunk)
                            done += len(chunk)
                            progress(done, a["size"])
                except OSError as e:
                    raise Problem("The UE4SS download failed. Check your connection and try again.") from e
                dg = a.get("digest") or ""
                if dg.startswith("sha256:") and dg[7:] != h.hexdigest():
                    raise Problem("The UE4SS download was damaged on the way. Try again.")
                out = Path(t) / f"x{i}"
                extract(f, out)
                if self._ue4ss_root(out):
                    self._install_ue4ss(out, rel["version"])
                    return
        raise Problem("The latest UE4SS release doesn't contain a package Containment recognises. "
                      "Download the zip from Nexus Mods and add it here.")

    @staticmethod
    def _ue4ss_root(d: Path) -> Path | None:
        for f in _walk(d):
            if f.name.lower() == "dwmapi.dll":
                base = d / f.parent
                if ci(base, "ue4ss", "UE4SS.dll").exists():
                    return base
        return None

    def _install_ue4ss(self, extracted: Path, version: str):
        game = self._ready()
        base = self._ue4ss_root(extracted)
        if not base:
            raise Problem("That UE4SS package isn't laid out for Abiotic Factor. Use “UE4SS for Abiotic "
                          "Factor” by igromanru (Nexus mod 35).")
        w = self.win64
        installed = []
        for f in _walk(base):
            src, low = base / f, [p.lower() for p in f.parts]
            if low[0] not in ("ue4ss", "dwmapi.dll"):
                continue
            t = ci(w, *f.parts)
            if low[0] == "dwmapi.dll" and not self.active:
                t = w / "dwmapi.dll.containment-off"
            if t.exists() and low[-1] in ("mods.txt", "mods.json", "load_order.txt"):
                continue  # the user's own choices
            if t.exists() and low[-1] == "ue4ss-settings.ini" and not filecmp.cmp(src, t, False):
                shutil.copy2(t, t.with_name(t.name + ".bak"))
            t.parent.mkdir(parents=True, exist_ok=True)
            # Write beside, then swap: an interrupted update leaves a whole file.
            tmp = t.with_name(t.name + ".containment-tmp")
            shutil.copyfile(src, tmp)
            os.replace(tmp, t)
            if t.name != "dwmapi.dll.containment-off":
                installed.append(str(t.relative_to(game)))
        self.ue4ss_version, self.ue4ss_files = version, installed
        self.save()
        log.info("Installed UE4SS %s (%d files)", version or "(unknown version)", len(installed))

    def remove_ue4ss(self) -> Path | None:
        """Take UE4SS out. Anything left in its folder is kept as a backup."""
        self._ready()
        for m in self.mods:
            if m.dirs:
                self._undeploy(m)
            if m.dirs or "UE4SS" in m.kind:  # including ones on while mods are paused
                m.enabled = False
        for n in ("dwmapi.dll", "dwmapi.dll.containment-off"):
            ci(self.win64, n).unlink(missing_ok=True)
        folder, kept = ci(self.win64, "ue4ss"), None
        if folder.exists():
            kept = self.data / "backups" / f"ue4ss-{time.strftime('%Y%m%d-%H%M%S')}"
            kept.parent.mkdir(exist_ok=True)
            shutil.move(folder, kept)
        self.ue4ss_version, self.ue4ss_files = "", []
        self.save()
        log.info("Removed UE4SS; old folder kept at %s", kept)
        return kept
