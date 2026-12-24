"""Watching game sessions and working out whether, and why, the game crashed."""
from __future__ import annotations

import json
import os
import platform
import re
import time
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import __version__
from .core import Manager, part_key, part_name
from .logs import log, log_dir
from .scan import game_log, read_logs
from .steam import APP_ID, Block, game_build, game_running, read_launch_options, steam_roots, vdf_parse

KEEP = 40


@dataclass
class Session:
    id: str
    start: float
    end: float = 0
    watched: bool = True          # Containment was open when the game started
    result: str = "running"       # running, clean, crashed, unknown
    mods: list = field(default_factory=list)
    paused: bool = False
    ue4ss: str = ""
    launch: str = ""
    proton: str = ""
    build: str = ""
    reason: str = ""
    callstack: list = field(default_factory=list)
    suspects: list = field(default_factory=list)
    crash_dir: str = ""
    dumps: list = field(default_factory=list)
    ue4ss_errors: list = field(default_factory=list)
    suspect_ids: list = field(default_factory=list)
    suspect_parts: dict = field(default_factory=dict)  # mod id -> the part to blame, for mods with parts
    seen: bool = False

    @property
    def title(self) -> str:
        return {"clean": "Closed normally", "crashed": "Crashed", "running": "Running",
                "unknown": "Ended without a normal exit"}[self.result]


def proton_version(home: Path | None = None) -> str:
    for root in steam_roots(home):
        try:
            n = vdf_parse((root / "config/config.vdf").read_text("utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        for k in ("InstallConfigStore", "Software", "Valve", "Steam", "CompatToolMapping", APP_ID):
            n = n.get(k) if isinstance(n, Block) else None
        if isinstance(n, Block) and n.text("name"):
            return n.text("name")
    return "Steam's default"


def saved_dir(m: Manager) -> Path | None:
    g = game_log(m.game, m.home) if m.game else None
    return g.parent.parent if g else None


def _tag(xml: str, name: str) -> str:
    mm = re.search(rf"<{name}>(.*?)</{name}>", xml, re.S)
    if not mm:
        return ""
    import html
    return html.unescape(mm[1]).strip()


def _new_id(start: float, taken) -> str:
    base = time.strftime("%Y%m%d-%H%M%S", time.localtime(start))
    sid, n = base, 1
    while sid in taken:
        n += 1
        sid = f"{base}-{n}"
    return sid


class Tracker:
    def __init__(self, m: Manager):
        self._rechecked: set[str] = set()
        self.m = m
        self.file = m.data / "sessions.json"
        self.sessions: list[Session] = []
        self.log_seen = 0.0
        self._gone = 0
        try:
            s = json.loads(self.file.read_text("utf-8"))
            known = Session.__dataclass_fields__
            self.sessions = [Session(**{k: v for k, v in x.items() if k in known}) for x in s.get("sessions", [])]
            self.log_seen = s.get("log_seen", 0.0)
        except (OSError, ValueError, TypeError):
            pass

    def save(self):
        self.sessions = self.sessions[-KEEP:]
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"log_seen": self.log_seen, "sessions": [asdict(s) for s in self.sessions]},
                                  indent=1), "utf-8")
        os.replace(tmp, self.file)

    @property
    def open(self) -> Session | None:
        return next((s for s in reversed(self.sessions) if s.result == "running"), None)

    def snapshot(self, s: Session):
        m = self.m
        s.paused = not m.active
        s.mods = [{"id": x.id, "name": x.name, "version": x.version, "kind": x.kind, "nexus_id": x.nexus_id,
                   "file_id": x.file_id, "files": x.files, "dirs": x.dirs}
                  for x in m.mods if x.enabled and m.active]
        s.ue4ss = (m.ue4ss_version or "installed, version unknown") if m.ue4ss_installed() else ""
        lo = read_launch_options(m.home)
        s.launch = lo.value if lo else ""
        s.proton = proton_version(m.home)
        s.build = game_build(m.game)[0] if m.game else ""

    # ---- watching
    def poll(self) -> Session | None:
        """Call every few seconds. Returns a session that just ended."""
        running = game_running()
        cur = self.open
        if running and not cur:
            s = Session(id=_new_id(time.time(), {x.id for x in self.sessions}), start=time.time())
            self.snapshot(s)
            self.sessions.append(s)
            self.save()
            log.info("Game started with %d mod(s) on%s", len(s.mods), " (mods paused)" if s.paused else "")
        elif not running and cur:
            self._gone += 1
            if self._gone >= 2:  # give the crash reporter a moment to write
                self._gone = 0
                return self.finish(cur)
        else:
            self._gone = 0
        return None

    def catch_up(self) -> Session | None:
        """At startup: finish a session that ended while Containment was closed,
        and notice games played without Containment open."""
        if game_running():
            return None
        if cur := self.open:
            return self.finish(cur)
        g = game_log(self.m.game, self.m.home) if self.m.game else None
        last = max([self.log_seen] + [s.end for s in self.sessions])
        if g and g.stat().st_mtime > last + 5:
            text = g.read_text("utf-8", errors="replace")
            mm = re.search(r"Log file open, (\d\d)/(\d\d)/(\d\d) (\d\d):(\d\d):(\d\d)", text[:2000])
            start = time.mktime(time.strptime(" ".join(mm.groups()), "%m %d %y %H %M %S")) if mm else g.stat().st_mtime
            s = Session(id=_new_id(start, {x.id for x in self.sessions}), start=start, watched=False)
            self.snapshot(s)
            self.sessions.append(s)
            return self.finish(s, end=g.stat().st_mtime)
        return None

    # ---- analysis
    def finish(self, s: Session, end: float | None = None) -> Session:
        m = self.m
        s.end = end or time.time()
        since = s.start - 10
        g = game_log(m.game, m.home) if m.game else None
        text = ""
        if g and g.stat().st_mtime >= since:
            text = g.read_text("utf-8", errors="replace")
            self.log_seen = g.stat().st_mtime
        tail = text[-200_000:]

        crash = None
        sd = saved_dir(m)
        if sd and (sd / "Crashes").is_dir():
            dirs = [d for d in (sd / "Crashes").iterdir() if d.is_dir() and d.stat().st_mtime >= since]
            crash = max(dirs, key=lambda d: d.stat().st_mtime, default=None)
        s.crash_dir = str(crash) if crash else ""
        ue = m.path("Binaries", "Win64", "ue4ss") if m.game else None
        s.dumps = [str(p) for p in (ue.glob("crash_*.dmp") if ue and ue.is_dir() else [])
                   if p.stat().st_mtime >= since]

        xml = ""
        if crash:
            f = next(iter(crash.glob("CrashContext.runtime-xml")), None)
            if f:
                xml = f.read_text("utf-8", errors="replace")
        critical = "=== Critical error: ===" in tail or "Fatal error!" in tail
        if crash or s.dumps or critical:
            s.result = "crashed"
        elif "LogExit: Exiting" in tail:
            s.result = "clean"
        else:
            s.result = "unknown"

        # What went wrong
        s.reason = _tag(xml, "ErrorMessage")
        stack = [ln.strip() for ln in _tag(xml, "CallStack").splitlines() if ln.strip()]
        if critical:
            after = tail[tail.find("Critical error"):].splitlines()[1:80]
            msgs = [re.sub(r"^\[[^\]]*\]\[[^\]]*\]\w+: Error: ?", "", ln).strip() for ln in after]
            if not s.reason:
                s.reason = next((x for x in msgs if x and not x.startswith("[Callstack]")), "")
            if not stack:
                stack = [x.replace("[Callstack] ", "") for x in msgs if x.startswith("[Callstack]")]
        s.callstack = stack[:30]

        # UE4SS problems this session
        try:
            lg = read_logs(m)
            if lg.ue4ss_time >= since:
                s.ue4ss_errors = [f"{k}: {v}" for k, v in list(lg.errors.items())[:10]]
        except OSError:
            lg = None
        s.suspects = self.suspects(s)
        log.info("Game session %s ended: %s%s", s.id, s.result, f" ({s.reason[:200]})" if s.reason else "")
        self.save()
        return s

    def suspects(self, s: Session) -> list[str]:
        out, ids = [], []
        s.suspect_ids = ids
        s.suspect_parts = {}
        if s.result != "crashed":
            return out
        blob = (s.reason + "\n" + "\n".join(s.callstack)).lower()
        # A game file named in the crash: which mods carry it?
        assets = crash_assets(s.reason)
        if assets and self.m.game:
            for x in s.mods:
                paths = []
                lib = self.m.library / x["id"] / "files"
                for rel in x["files"]:
                    p = self.m.game / rel
                    if not p.is_file() and lib.is_dir():  # switched off or merged since: use the library copy
                        p = next((q for q in lib.rglob(Path(rel).name) if q.is_file()), p)
                    paths.append(p)
                asset, where = carries_at(paths, assets)
                if not asset:
                    continue
                keys = {part_key(tuple(rel.split("/"))) for rel in x["files"]} - {None}
                who = x["name"]
                if len(keys) > 1:  # name the part, so only that part needs switching off
                    dst = ("Content", "Paks", where.name)
                    s.suspect_parts[x["id"]] = part_key(dst)
                    who = f"{x['name']} — {part_name(dst)} part"
                out.append(f"{who}: contains {asset}, the game file named in the crash. A mod made for an older "
                           "version of the game often crashes this way.")
                ids.append(x["id"])
        if not ids and re.search(r"ObjectSerializationError|Bad name index|Bad export index|serial size mismatch",
                                 s.reason, re.I):
            out.append("This error usually comes from a pak mod made for an older version of Abiotic Factor. "
                       "Check which pak mods haven't been updated since the last game update.")
        for x in s.mods:
            names = {Path(d).name for d in x["dirs"]}
            names |= {Path(f).stem for f in x["files"] if Path(f).suffix.lower() in (".dll", ".pak")}
            names = {re.sub(r"^[0_]+|_p$", "", n.lower()) for n in names}
            hit = next((n for n in names if len(n) >= 4 and n in blob), None)
            if hit:
                out.append(f"{x['name']}: named in the crash ({hit}).")
                ids.append(x["id"])
        if "ue4ss" in blob:
            out.append("UE4SS itself is in the crash's call stack. A UE4SS mod or a UE4SS update is the likely cause.")
        for e in s.ue4ss_errors:
            name = e.split(":", 1)[0]
            hit = next((x for x in s.mods if any(Path(d).name.lower() == name for d in x["dirs"])), None)
            out.append(f"{hit['name'] if hit else name}: reported an error in the UE4SS log.")
            if hit:
                ids.append(hit["id"])
        prev = next((p for p in reversed(self.sessions) if p.result == "clean" and p.start < s.start), None)
        if prev:
            before = {x["id"]: x for x in prev.mods}
            for x in s.mods:
                b = before.get(x["id"])
                if not b:
                    out.append(f"{x['name']}: turned on or added since your last game that closed normally.")
                    ids.append(x["id"])
                elif (b["version"], b["file_id"]) != (x["version"], x["file_id"]):
                    out.append(f"{x['name']}: updated since your last game that closed normally.")
                    ids.append(x["id"])
            if s.ue4ss and prev.ue4ss and s.ue4ss != prev.ue4ss:
                out.append(f"UE4SS changed from {prev.ue4ss} to {s.ue4ss} since your last game that closed normally.")
            if s.build and prev.build and s.build != prev.build:
                out.append(f"Abiotic Factor was updated (build {prev.build} → {s.build}) since your last game that "
                           "closed normally. UE4SS and mods that change game code often need updating after that.")
            if s.proton != prev.proton:
                out.append(f"Proton changed from {prev.proton} to {s.proton} since your last game that closed normally.")
        s.suspect_ids = list(dict.fromkeys(ids))
        seen, uniq = set(), []
        for o in out:
            if o not in seen:
                seen.add(o)
                uniq.append(o)
        return uniq

    # ---- reports
    def describe(self, s: Session) -> str:
        if s.result == "crashed" and s.id not in self._rechecked:  # newer checks may name a mod now
            self._rechecked.add(s.id)
            try:
                s.suspects = self.suspects(s)
            except OSError:
                pass
        t = time.strftime("%a %b %d, %I:%M %p", time.localtime(s.start))
        mins = max(0, int((s.end or time.time()) - s.start) // 60)
        lines = [f"{s.title} · {t} · {mins} min", ""]
        if not s.watched:
            lines += ["Containment wasn't open when this game started, so the mod list is as it stands now.", ""]
        if s.result == "unknown":
            lines += ["The game didn't log a normal exit. That happens with a crash that Unreal couldn't catch, "
                      "or when the game is stopped from Steam.", ""]
        if s.reason:
            lines += ["Error", "  " + s.reason, ""]
        if s.suspects:
            lines += ["Likely causes"] + [f"  • {x}" for x in s.suspects] + [""]
        elif s.result == "crashed":
            lines += ["No mod was named in the crash. “Find the crashing mod” below narrows it down in a few test "
                      "runs.", ""]
        if s.callstack:
            lines += ["Call stack"] + ["  " + x for x in s.callstack[:15]] + [""]
        if s.ue4ss_errors:
            lines += ["UE4SS log errors"] + ["  " + x[:220] for x in s.ue4ss_errors] + [""]
        lines += [f"Mods on ({len(s.mods)})" + (" — paused, so none were in the game" if s.paused else "")]
        lines += [f"  • {x['name']}" + (f" v{x['version']}" if x["version"] else "") + f" [{x['kind']}]" for x in s.mods]
        lines += ["", f"Game build: {s.build or 'unknown'}", f"UE4SS: {s.ue4ss or 'not installed'}", f"Proton: {s.proton}",
                  f"Launch options: {s.launch or '(none)'}"]
        if s.crash_dir:
            lines.append(f"Crash folder: {s.crash_dir}")
        for d in s.dumps:
            lines.append(f"UE4SS crash dump: {d}")
        return "\n".join(lines)

    def report(self, s: Session, dest: Path) -> Path:
        """Zip up everything useful for working out a crash."""
        m, home = self.m, str(Path.home())
        clean = lambda t: t.replace(home, "~")

        def add_text(z, name, path: Path, limit=4_000_000):
            try:
                if path.is_file():
                    z.writestr(name, clean(path.read_text("utf-8", errors="replace")[-limit:]))
            except OSError:
                pass
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
            osr = ""
            try:
                osr = re.search(r'PRETTY_NAME="?([^"\n]+)', Path("/etc/os-release").read_text())[1]
            except (OSError, TypeError):
                pass
            z.writestr("summary.txt", clean(self.describe(s)) + f"\n\nContainment {__version__}\nSystem: {osr} · "
                       f"kernel {platform.release()}\nReport made {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            z.writestr("session.json", clean(json.dumps(asdict(s), indent=1)))
            g = game_log(m.game, m.home) if m.game else None
            if g:
                add_text(z, "game/AbioticFactor.log", g)
            if s.crash_dir and Path(s.crash_dir).is_dir():
                for f in Path(s.crash_dir).iterdir():
                    if f.is_file() and f.stat().st_size < 30_000_000:
                        if f.suffix.lower() in (".log", ".xml", ".runtime-xml", ".txt", ".ini"):
                            add_text(z, f"crash/{f.name}", f)
                        else:
                            z.write(f, f"crash/{f.name}")
            if m.game:
                ue = m.path("Binaries", "Win64", "ue4ss")
                add_text(z, "ue4ss/UE4SS.log", ue / "UE4SS.log")
                add_text(z, "ue4ss/UE4SS-settings.ini", ue / "UE4SS-settings.ini")
                add_text(z, "ue4ss/mods.txt", ue / "Mods" / "mods.txt")
                listing = []
                for base in (m.path("Content", "Paks"), ue / "Mods"):
                    if base.is_dir():
                        for p in sorted(base.rglob("*")):
                            if p.is_file():
                                listing.append(f"{p.stat().st_size:>12}  {p.relative_to(m.game)}")
                z.writestr("game/files.txt", "\n".join(listing))
            for f in sorted(log_dir(m.data).glob("containment.log*")):
                add_text(z, f"containment/{f.name}", f)
            pl = Path.home() / f"steam-{APP_ID}.log"
            if pl.is_file() and pl.stat().st_mtime >= s.start - 10:
                add_text(z, f"proton/steam-{APP_ID}.log", pl, 8_000_000)
        log.info("Saved crash report %s", dest)
        return dest


PAK_FILES = (".pak", ".utoc", ".ucas")


def crash_assets(reason: str) -> list[str]:
    """Game asset names in a crash message, like NPC_Boxy from /Game/.../NPC_Boxy.NPC_Boxy_C."""
    out = []
    for path in re.findall(r"/Game/[\w/.\-]+", reason):
        leaf = path.rstrip("/.").rsplit("/", 1)[-1].split(".", 1)[0]
        if len(leaf) >= 5 and leaf.lower() not in (n.lower() for n in out):
            out.append(leaf)
    return out[:4]


def carries(game: Path, files: list[str], assets: list[str], limit: int = 2 << 30) -> str:
    """The first of `assets` that appears inside the mod's pak files, or ""."""
    return carries_at([game / rel for rel in files], assets, limit)[0]


def carries_at(paths: list[Path], assets: list[str], limit: int = 2 << 30) -> tuple[str, Path | None]:
    """(asset, the pak file it's in) for the first of `assets` found, or ("", None)."""
    wants = [(a, a.lower().encode()) for a in assets]
    for p in paths:
        if p.suffix.lower() not in PAK_FILES or not p.is_file() or p.stat().st_size > limit:
            continue
        try:
            with open(p, "rb") as f:
                tail = b""
                while chunk := f.read(8 << 20):
                    buf = (tail + chunk).lower()
                    for a, w in wants:
                        if w in buf:
                            return a, p
                    tail = buf[-256:]
        except OSError:
            continue
    return "", None
