"""Finding mods that were installed by hand, checking them, and taking them over."""
from __future__ import annotations

import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .core import BUILTIN, Manager, Mod, _walk
from .logs import log
from .steam import APP_ID, Problem, ci, libraries, steam_roots

PAK_PARTS = (".pak", ".ucas", ".utoc")
STUB = 1024  # an IoStore mod's .pak is a ~350-byte index; its content is in .ucas


@dataclass
class Found:
    key: str
    name: str
    kind: str                 # "Pak" or "UE4SS"
    on: bool                  # loaded by the game as things stand
    where: str                # shown to the user, relative to the game folder
    files: list[Path] = field(default_factory=list)   # pak parts, or the mod folder
    folder: Path | None = None
    problems: list[str] = field(default_factory=list)  # will stop it working
    notes: list[str] = field(default_factory=list)     # worth knowing
    loaded: bool | None = None                         # per the last game's logs
    disabled_suffix: bool = False
    adoptable: bool = True


def humanize(stem: str) -> str:
    s = re.sub(r"^[0~_\-\s]+", "", stem)
    s = re.sub(r"_P$", "", s, flags=re.I)
    s = s.replace("_", " ")
    s = re.sub(r"(?<=[a-z])(?=[A-Z][a-z])|(?<=[a-z])(?=[A-Z]{2,}(?:[A-Z][a-z]|[\d\s]|$))|(?<=[A-Z])(?=[A-Z][a-z])", " ", s)
    s = re.sub(r"(?<=[A-Z]) (?=[A-Z][a-z])", lambda m_: " ", s)
    return re.sub(r"\s+", " ", s).strip() or stem


# ---------------------------------------------------------------- logs
@dataclass
class Logs:
    ue4ss_time: float = 0
    started: set = field(default_factory=set)
    errors: dict = field(default_factory=dict)
    game_time: float = 0
    game_text: str = ""

    @property
    def ue4ss_ok(self) -> bool:
        return bool(self.ue4ss_time) and self.has_start_marker

    has_start_marker: bool = False

    @property
    def paks_ok(self) -> bool:
        return bool(self.game_time) and "pakchunk0" in self.game_text


def game_log(game: Path, home: Path | None = None) -> Path | None:
    rel = ("compatdata", APP_ID, "pfx", "drive_c", "users", "steamuser", "AppData", "Local",
           "AbioticFactor", "Saved", "Logs", "AbioticFactor.log")
    apps = [game.parents[2]] if len(game.parents) > 2 else []
    for root in steam_roots(home):
        apps += [lib / "steamapps" for lib in libraries(root)]
    for a in apps:
        f = a.joinpath(*rel)
        if f.is_file():
            return f
    return None


_log_cache: dict = {}


def saves_dir(m: Manager) -> Path | None:
    """The game's SaveGames folder inside Proton's prefix."""
    if not m.game:
        return None
    g = game_log(m.game, m.home)
    if g:
        return g.parent.parent / "SaveGames"
    rel = ("compatdata", APP_ID, "pfx", "drive_c", "users", "steamuser", "AppData", "Local",
           "AbioticFactor", "Saved", "SaveGames")
    apps = [m.game.parents[2]] if len(m.game.parents) > 2 else []
    for root in steam_roots(m.home):
        apps += [lib / "steamapps" for lib in libraries(root)]
    return next((a.joinpath(*rel) for a in apps if a.joinpath(*rel).is_dir()), None)


def read_logs(m: Manager) -> Logs:
    """Parsed logs, re-read only when a log file changes."""
    f = m.log_file()
    g = game_log(m.game, m.home) if m.game else None
    key = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) if p and p.is_file() else None for p in (f, g))
    if key in _log_cache:
        return _log_cache[key]
    lg = _read_logs(m, f, g)
    _log_cache.clear()
    _log_cache[key] = lg
    return lg


def _read_logs(m: Manager, f, g) -> Logs:
    lg = Logs()
    if f and f.is_file():
        lg.ue4ss_time = f.stat().st_mtime
        text = f.read_text("utf-8", errors="replace")[-3_000_000:]
        lg.has_start_marker = "Starting mods" in text
        for line in text.splitlines():
            if mm := re.search(r"Starting (?:Lua|C\+\+) mod '([^']+)'|Mod '([^']+)' has enabled\.txt", line):
                lg.started.add((mm[1] or mm[2]).lower())
            elif re.search(r"error|failed|exception", line, re.I):
                for mm in re.finditer(r"(?:^|[\s\\/\"'(<])Mods[\\/]([^\\/]+)[\\/]|for mod ([\w.\- ]+)", line):
                    n = (mm[1] or mm[2] or "").strip().lower()
                    if n:
                        lg.errors.setdefault(n, line.strip()[-220:])
    if g:
        lg.game_time = g.stat().st_mtime
        lg.game_text = g.read_text("utf-8", errors="replace").lower()[-8_000_000:]
    return lg


def _newest(paths) -> float:
    t = 0.0
    for p in paths:
        try:
            if p.is_dir():
                t = max([t] + [x.stat().st_mtime for x in p.rglob("*") if x.is_file()])
            else:
                t = max(t, p.stat().st_mtime)
        except OSError:
            pass
    return t


# ---------------------------------------------------------------- ue4ss enablement
def mods_txt(mods: Path) -> dict[str, bool]:
    out = {}
    f = ci(mods, "mods.txt")
    try:
        text = f.read_text("utf-8-sig", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        if ";" in line or len(line) <= 4:
            continue
        line = line.replace(" ", "")
        if ":" in line:
            out[line.split(":", 1)[0].lower()] = line.rsplit(":", 1)[1][:1] == "1"
    return out


def _mod_roots(base: Path) -> list[Path]:
    """Outermost folders under base that hold a UE4SS mod."""
    roots = []
    for f in _walk(base) if base.is_dir() else []:
        low = [p.lower() for p in f.parts]
        if len(low) >= 3 and ((low[-2], low[-1]) in (("scripts", "main.lua"), ("dlls", "main.dll"))):
            roots.append(base / f.parent.parent)
    roots = [r for r in roots if not any(o != r and o in r.parents for o in roots)]
    return sorted(set(roots))


# ---------------------------------------------------------------- scan
def scan(m: Manager, logs: bool = True) -> tuple[list[Found], list[str]]:
    """Mods in the game folder that Containment doesn't manage, and notes
    about the setup as a whole."""
    if not m.game:
        return [], []
    g, logs = m.game, (read_logs(m) if logs else Logs())
    owned_f = {f.lower() for x in m.mods for f in x.files}
    owned_d = {d.lower() for x in m.mods for d in x.dirs}
    rel = lambda p: str(p.relative_to(g))
    found: list[Found] = []
    paks = m.path("Content", "Paks")
    mods_dir = m.path("Binaries", "Win64", "ue4ss", "Mods")

    stashes = []
    for base in (g, m.path("Content"), paks, mods_dir.parent, mods_dir):
        if base.is_dir():
            stashes += [d for d in base.iterdir() if d.is_dir() and "disabled" in d.name.lower()]

    # ---- pak groups
    groups: dict[tuple, list[Path]] = {}
    places = [paks] + stashes if paks.is_dir() else stashes
    for base in places:
        for p in base.rglob("*"):
            if not p.is_file() or any(s in p.parents for s in stashes if s != base):
                continue
            n, dis = p.name, False
            if n.lower().endswith(".disabled"):
                n, dis = n[:-9], True
            suf = Path(n).suffix.lower()
            if suf not in PAK_PARTS:
                continue
            stem = Path(n).stem
            if base == paks and stem.lower().startswith(("pakchunk", "global")) and p.parent == paks:
                continue
            if rel(p).lower() in owned_f:
                continue
            groups.setdefault((str(p.parent).lower(), stem.lower(), base in stashes or dis), []).append(p)

    for (_d, stem_l, off), files in sorted(groups.items()):
        names = {}
        for p in files:
            n = p.name[:-9] if p.name.lower().endswith(".disabled") else p.name
            names[Path(n).suffix.lower()] = p
        stem = Path(files[0].name.removesuffix(".disabled")).stem
        parent = files[0].parent
        sub = next((s for s in ("LogicMods", "~mods") if s.lower() in [x.lower() for x in parent.parts]), "")
        f = Found(key=f"pak:{rel(parent)}/{stem_l}:{off}", name=humanize(stem), kind="Pak", on=not off,
                  where=rel(parent), files=sorted(files), disabled_suffix=any(p.name.lower().endswith(".disabled") for p in files))
        has = set(names)
        if ".pak" not in has:
            f.problems.append("The .pak is missing, so the game won't load the rest.")
        elif (".ucas" in has) != (".utoc" in has):
            f.problems.append(f"The {'.utoc' if '.ucas' in has else '.ucas'} is missing.")
        elif not has & {".ucas", ".utoc"} and names[".pak"].stat().st_size < STUB:
            f.problems.append("Its .ucas and .utoc files are missing.")
        if any(p.stat().st_size == 0 for p in files):
            f.problems.append("One of its files is empty, probably from a failed copy.")
        if not stem.lower().endswith("_p"):
            f.notes.append("Its name doesn't end in _P, so it may not override the game's own files.")
        if sub == "LogicMods":
            if not m.ue4ss_installed():
                f.problems.append("It's a LogicMods mod, which needs UE4SS.")
            elif not _bpml_on(m, mods_dir):
                f.problems.append("It's a LogicMods mod, but BPModLoaderMod is turned off in UE4SS.")
        if f.on and not f.problems and logs.paks_ok and logs.game_time > _newest(files):
            f.loaded = stem_l in logs.game_text
        found.append(f)

    # ---- UE4SS mods
    txt = mods_txt(mods_dir) if mods_dir.is_dir() else {}
    for base in ([mods_dir] if mods_dir.is_dir() else []) + stashes:
        in_mods = base == mods_dir
        cands = [d for d in base.iterdir() if d.is_dir()] if in_mods else _mod_roots(base)
        for d in sorted(cands):
            if d in stashes or d.name.lower() in BUILTIN or rel(d).lower() in owned_d:
                continue
            if not in_mods and any(s in d.parents for s in stashes if s != base):
                continue
            inner = None
            ok = ci(d, "Scripts", "main.lua").is_file() or ci(d, "dlls", "main.dll").is_file()
            if not ok:
                nested = _mod_roots(d)
                if not nested:
                    if in_mods and not any(x for x in d.iterdir() if x.name.lower() not in ("enabled.txt", "disabled.txt")):
                        continue  # an empty folder left behind
                    if in_mods:
                        found.append(Found(f"ue:{rel(d)}", d.name, "UE4SS", False, rel(d.parent), [d], d,
                                           ["There's no Scripts/main.lua or dlls/main.dll, so UE4SS can't run it. "
                                            "Containment leaves it alone."], adoptable=False))
                    continue
                inner = nested[0]
            name = (inner or d).name
            flag_on, flag_off = ci(d, "enabled.txt").exists(), ci(d, "disabled.txt").exists()
            on = in_mods and (flag_on or txt.get(d.name.lower(), False)) and not inner
            f = Found(f"ue:{rel(d)}", humanize(name) if name != name.lower() else name, "UE4SS", bool(on),
                      rel(d.parent), [d], d)
            if inner:
                f.problems.append(f"It's installed one folder too deep ({rel(inner)}), so UE4SS won't find it.")
            if in_mods and not inner and not on:
                f.notes.append("Turned off in mods.txt." if d.name.lower() in txt else
                               "Turned off (disabled.txt)." if flag_off else "Not turned on: it has no enabled.txt "
                               "and isn't listed in mods.txt.")
            if not m.ue4ss_installed():
                f.problems.append("UE4SS isn't installed, so it can't run.")
            if on and logs.ue4ss_ok and logs.ue4ss_time > _newest([d]):
                f.loaded = d.name.lower() in logs.started
            err = logs.errors.get(d.name.lower())
            if err and on:
                f.notes.append(f"Last game's UE4SS log mentions a problem: {err}")
            found.append(f)

    for f in found:
        if f.loaded is False:
            f.problems.append("It didn't load the last time you played.")

    general = []
    stray = ci(g, "Binaries", "dwmapi.dll")
    if stray.is_file():
        general.append(f"There's an extra dwmapi.dll in {rel(stray.parent)}. The game never loads it from there, "
                       "so it's a harmless leftover you can delete.")
    if logs.ue4ss_time and any(f.on for f in found) and logs.ue4ss_time < _newest(
            [x for f in found if f.on for x in f.files]):
        general.append("Some mods changed after you last played, so whether they load will show after your next game.")
    if not logs.ue4ss_time and m.ue4ss_installed():
        general.append("UE4SS hasn't written a log yet. Play once, then check again to confirm mods load.")
    return found, general


def _bpml_on(m: Manager, mods_dir: Path) -> bool:
    d = ci(mods_dir, "BPModLoaderMod")
    return d.is_dir() and (ci(d, "enabled.txt").exists() or mods_txt(mods_dir).get("bpmodloadermod", False))


# ---------------------------------------------------------------- take over
def adopt(m: Manager, f: Found) -> Mod:
    """Bring a found mod into the library. Mods that are on stay where they
    are, now tracked; mods that are off move into the library."""
    if not f.adoptable:
        raise Problem("This isn't a mod Containment can manage.")
    m._ready()
    g = m.game
    mid = m._new_id(f.name)
    lib = m.library / mid / "files"
    tmp = m.library / f".{mid}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        if f.kind == "Pak":
            sub = next((s for s in ("LogicMods", "~mods") if s.lower() in f.where.lower()), "")
            dst = tmp / sub if sub else tmp
            dst.mkdir(exist_ok=True)
            for p in f.files:
                shutil.copy2(p, dst / p.name.removesuffix(".disabled").removesuffix(".DISABLED"))
        else:
            src = f.folder
            inner = _mod_roots(src)[0] if not (ci(src, "Scripts", "main.lua").is_file() or
                                               ci(src, "dlls", "main.dll").is_file()) else src
            shutil.copytree(inner, tmp / inner.name, symlinks=False,
                            ignore=shutil.ignore_patterns("enabled.txt", "disabled.txt"))
        mod = Mod(id=mid, name=f.name, kind=f.kind, source="the game folder", added=time.time())
        lib.parent.mkdir(parents=True, exist_ok=True)
        os.rename(tmp, lib)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(m.library / mid, ignore_errors=True)
        raise
    if f.on and f.kind == "Pak":
        mod.enabled = True
        mod.files = [str(p.relative_to(g)) for p in f.files]
    elif f.on:
        mod.enabled = True
        mod.dirs = [str(f.folder.relative_to(g))]
        flag = ci(f.folder, "enabled.txt")
        if not flag.exists():  # on through mods.txt; the flag gives Containment a file to track
            flag.touch()
        mod.files = [str(flag.relative_to(g))]
    mod.native = any(p.suffix.lower() in (".dll", ".exe") for p in lib.rglob("*"))
    m.mods.append(mod)
    m.mods.sort(key=lambda x: x.name.lower())
    m.save()
    log.info("Took over %s (%s, %s) from %s", f.name, f.kind, "on" if f.on else "off", f.where)
    if not f.on:  # it now lives in the library only
        for p in f.files:
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink(missing_ok=True)
        for p in {x.parent for x in f.files}:
            try:
                if "disabled" in p.name.lower() or p.name.lower() in ("logicmods", "~mods"):
                    p.rmdir()
            except OSError:
                pass
    return mod


def adopt_all(m: Manager, items: list[Found]) -> tuple[list[Mod], list[str]]:
    done, errs = [], []
    for f in items:
        try:
            done.append(adopt(m, f))
        except (Problem, OSError) as e:
            errs.append(f"{f.name}: {e}")
    return done, errs


def loaded(m: Manager, mod: Mod, logs: Logs) -> bool | None:
    """Whether a managed mod loaded in the last game, when the logs can say."""
    if not mod.enabled or not mod.files and not mod.dirs or not m.game:
        return None
    g = m.game
    if mod.dirs:
        if not logs.ue4ss_ok or logs.ue4ss_time <= _newest([g / d for d in mod.dirs]):
            return None
        return all(Path(d).name.lower() in logs.started for d in mod.dirs)
    paks = [g / f for f in mod.files if f.lower().endswith(".pak")]
    if not paks or not logs.paks_ok or logs.game_time <= _newest(paks):
        return None
    return all(p.stem.lower() in logs.game_text for p in paks)


def incomplete(m: Manager, mod: Mod) -> str:
    """Why a managed pak mod can't load as installed, or ""."""
    if not m.game:
        return ""
    groups: dict[str, dict] = {}
    for f in mod.files:
        p = Path(f)
        if p.suffix.lower() in PAK_PARTS:
            groups.setdefault(str(p.with_suffix("")).lower(), {})[p.suffix.lower()] = m.game / f
    for parts in groups.values():
        if ".pak" not in parts:
            return "Its .pak is missing, so the game won't load it."
        if (".ucas" in parts) != (".utoc" in parts):
            return f"Its {'.utoc' if '.ucas' in parts else '.ucas'} is missing."
        if not parts.keys() & {".ucas", ".utoc"}:
            try:
                if parts[".pak"].stat().st_size < STUB:
                    return "Its .ucas and .utoc files are missing."
            except OSError:
                pass
    return ""
