"""Nexus Mods: browsing, files, updates, downloads and nxm:// links.

Browsing and update checks use the public GraphQL API and need no account.
Downloading goes through the v1 API with the user's own key; Nexus only hands
out links to Premium members, or to anyone arriving with a nxm:// link from a
download they started on the website. Everyone else downloads in the browser."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .core import ARCHIVES, PAKS, parse_name
from .logs import log
from .net import opener
from .steam import Problem

DOMAIN = "abioticfactor"
UE4SS_MOD = 35
SITE = "https://www.nexusmods.com"
API = os.environ.get("CONTAINMENT_NEXUS_API", "https://api.nexusmods.com")
KEY_PAGE = f"{SITE}/users/myaccount?tab=api+access"

SORTS = {"Most endorsed": "endorsements", "Most downloaded": "downloads",
         "Recently updated": "updatedAt", "Newest": "createdAt"}

_MOD = """modId name summary version author uploader { name } endorsements downloads
 updatedAt adultContent thumbnailUrl modCategory { name }"""
_FILE = "fileId name version category date sizeInBytes size description primary uri"
Q_SEARCH = """query Search($filter: ModsFilter, $sort: [ModsSort!], $count: Int, $offset: Int) {
 mods(filter: $filter, sort: $sort, count: $count, offset: $offset) { totalCount nodes { %s } } }""" % _MOD
Q_GAME = "query Game($d: String) { game(domainName: $d) { id } }"
Q_DETAIL = """query Detail($g: ID!, $m: ID!) {
 modFiles(gameId: $g, modId: $m) { %s } }""" % _FILE
Q_REQS = """query Reqs($ids: [CompositeIdInput!]!) {
 legacyMods(ids: $ids) { nodes { %s description modRequirements { nexusRequirements(count: 20) {
 nodes { modId modName externalRequirement url notes } } } } } }""" % _MOD


def is_ue4ss(req: dict) -> bool:
    """Whether a mod's listed requirement is UE4SS, however the author linked it
    (the Abiotic Factor bundle on Nexus, UE4SS on GitHub, or just its name)."""
    if str(req.get("modId", "")) == str(UE4SS_MOD):
        return True
    text = f"{req.get('modName', '')} {req.get('url', '')}".lower().replace("-", "").replace(" ", "")
    return "ue4ss" in text or "ue4ssrelease" in text


def mod_url(mod_id) -> str:
    return f"{SITE}/{DOMAIN}/mods/{mod_id}"


def file_url(mod_id, file_id, manager: bool) -> str:
    return f"{mod_url(mod_id)}?tab=files&file_id={file_id}" + ("&nmm=1" if manager else "")


@dataclass
class File:
    id: int
    mod_id: int
    name: str
    version: str = ""
    category: str = "MAIN"
    date: int = 0
    size: int = 0
    description: str = ""
    filename: str = ""

    @property
    def current(self) -> bool:
        return self.category in ("MAIN", "UPDATE", "OPTIONAL", "MISCELLANEOUS")

    @property
    def base(self) -> str:
        return parse_name(self.name)[0].lower()


def _file(mod_id: int, d: dict) -> File:
    size = int(d.get("sizeInBytes") or 0) or int(d.get("size") or 0) * 1024
    return File(d["fileId"], mod_id, d["name"], d.get("version") or "", d["category"], d.get("date") or 0,
                size, d.get("description") or "", d.get("uri") or "")


@dataclass
class Link:
    """A parsed nxm:// mod link."""
    domain: str
    mod_id: int
    file_id: int
    key: str = field(default="", repr=False)
    expires: str = ""
    user_id: str = ""


def parse_nxm(url: str) -> Link | None:
    u = urllib.parse.urlsplit(url)
    m = re.fullmatch(r"/mods/(\d+)/files/(\d+)/?", u.path)
    if u.scheme.lower() != "nxm" or not m:
        return None
    q = dict(urllib.parse.parse_qsl(u.query))
    return Link(u.netloc.lower(), int(m[1]), int(m[2]), q.get("key", ""), q.get("expires", ""), q.get("user_id", ""))


_SAVED = ("key", "user", "premium", "user_id", "prev_handler", "checked")


class Nexus:
    def __init__(self, data: Path):
        self.store = data / "nexus.json"
        self.key, self.user, self.premium, self.user_id, self.prev_handler = "", "", False, "", ""
        self.game_id, self.checked = "", 0.0
        try:
            s = json.loads(self.store.read_text("utf-8"))
        except (OSError, ValueError):
            s = {}
        for k in _SAVED:
            setattr(self, k, s.get(k, getattr(self, k)))

    def save(self):
        tmp = self.store.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({k: getattr(self, k) for k in _SAVED}, f)
        os.replace(tmp, self.store)

    # ---- transport
    def _call(self, path: str, body: dict | None = None, key: str = ""):
        h = {"User-Agent": f"Containment/{__version__} (Linux)", "Accept": "application/json",
             "Application-Name": "Containment", "Application-Version": __version__}
        data = None
        if body is not None:
            data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
        if key:
            h["apikey"] = key
        try:
            with opener(redirects=not key).open(urllib.request.Request(API + path, data, h), timeout=25) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            e.close()
            log.warning("Nexus request %s failed with HTTP %s", path.split("?")[0], e.code)
            if e.code == 401:
                raise Problem("Nexus didn't accept that API key. Check it and try again.") from None
            if e.code == 403:
                raise Problem("Nexus refused the request. Direct downloads need Premium, and links from the "
                              "website expire, so try the download there again.") from None
            if e.code in (404, 410):
                raise Problem("Nexus says that isn't available any more.") from None
            if e.code == 429:
                raise Problem("You've reached Nexus's request limit. Try again in an hour.") from None
            raise Problem(f"Nexus had a problem (error {e.code}). Try again shortly.") from None
        except (OSError, ValueError) as e:
            log.warning("Couldn't reach Nexus for %s: %s", path.split("?")[0], e)
            raise Problem("Couldn't reach Nexus Mods. Check your connection and try again.") from e

    def _gql(self, query: str, variables: dict) -> dict:
        r = self._call("/v2/graphql", {"query": query, "variables": variables})
        if not isinstance(r, dict) or r.get("errors") or not r.get("data"):
            why = (r.get("errors") or [{}])[0].get("message", "no data") if isinstance(r, dict) else "no data"
            raise Problem(f"Nexus couldn't answer that request: {str(why)[:200]}")
        return r["data"]

    # ---- browsing
    def search(self, text="", sort="endorsements", offset=0, count=20) -> tuple[list[dict], int]:
        flt: dict = {"gameDomainName": [{"value": DOMAIN, "op": "EQUALS"}]}
        if text.strip():
            flt["name"] = [{"value": text.strip(), "op": "WILDCARD"}]
        d = self._gql(Q_SEARCH, {"filter": flt, "sort": [{sort: {"direction": "DESC"}}],
                                 "count": count, "offset": offset})["mods"]
        return d["nodes"], d["totalCount"]

    def _game(self) -> str:
        if not self.game_id:
            g = self._gql(Q_GAME, {"d": DOMAIN})["game"]
            if not g:
                raise Problem("Nexus couldn't find Abiotic Factor.")
            self.game_id = str(g["id"])
        return self.game_id

    def files(self, mod_id: int) -> list[File]:
        d = self._gql(Q_DETAIL, {"g": self._game(), "m": str(mod_id)})["modFiles"]
        return sorted((_file(mod_id, f) for f in d), key=lambda f: -f.date)

    def info(self, mod_id: int) -> dict:
        n = self._gql(Q_REQS, {"ids": [{"gameId": int(self._game()), "modId": int(mod_id)}]})["legacyMods"]["nodes"]
        if not n:
            raise Problem("Nexus says that mod isn't available any more.")
        return n[0]

    # ---- updates
    def check(self, installed: list[tuple[str, int, int, int, str, str]]) -> dict[str, File | None]:
        """installed: (key, mod id, file id, upload time, file name, version).
        Returns the newer file for each, or None when up to date or unknown."""
        game, ids, files = self._game(), sorted({i[1] for i in installed}), {}
        for at in range(0, len(ids), 20):
            part = ids[at : at + 20]
            q = "query Updates($g: ID!) {" + " ".join(
                f'm{i}: modFiles(gameId: $g, modId: "{int(i)}") {{ {_FILE} }}' for i in part) + "}"
            d = self._gql(q, {"g": game})
            for i in part:
                files[i] = [_file(i, f) for f in d.get(f"m{i}") or []]
        return {k: newer(files[mid], fid, ts, name, ver) for k, mid, fid, ts, name, ver in installed}

    # ---- account
    def sign_in(self, key: str):
        key = re.sub(r"\s+", "", key)
        if not key or not key.isascii():
            raise Problem("Paste the personal API key from your Nexus account.")
        d = self._call("/v1/users/validate.json", key=key)
        self.key, self.user, self.premium = key, d.get("name", ""), bool(d.get("is_premium"))
        self.user_id = str(d.get("user_id", ""))
        self.save()
        log.info("Connected Nexus account %s (%s)", self.user, "Premium" if self.premium else "free")

    def sign_out(self):
        self.key, self.user, self.premium, self.user_id = "", "", False, ""
        self.save()

    # ---- downloading
    def file(self, mod_id: int, file_id: int) -> File:
        f = next((f for f in self.files(mod_id) if f.id == file_id), None)
        if not f:
            raise Problem("Nexus says that file isn't available any more.")
        return f

    def download(self, f: File, folder: Path, link: Link | None = None, progress=lambda done, total: None) -> Path:
        if not self.key:
            raise Problem("Add your Nexus API key first, under Nexus account.")
        path = f"/v1/games/{DOMAIN}/mods/{f.mod_id}/files/{f.id}/download_link.json"
        if link and link.key:
            if link.user_id and self.user_id and link.user_id != self.user_id:
                raise Problem("That download was started from a different Nexus account than the one set up here.")
            if link.expires.isdigit() and int(link.expires) < time.time():
                raise Problem("That download link has expired. Start the download on Nexus again.")
            path += "?" + urllib.parse.urlencode({"key": link.key, "expires": link.expires})
        log.info("Downloading %s (mod %s, file %s)%s", f.name, f.mod_id, f.id, " from a website link" if link else "")
        urls = self._call(path, key=self.key)
        uri = urls[0].get("URI", "") if isinstance(urls, list) and urls else ""
        u = urllib.parse.urlsplit(uri)
        if u.scheme != "https" and not API.startswith("http://127.0.0.1"):
            raise Problem("Nexus didn't give a usable download link. Try again shortly.")
        url = urllib.parse.urlunsplit(u._replace(path=urllib.parse.quote(u.path, safe="/%"),
                                                 query=urllib.parse.quote(u.query, safe="=&%+,:;/~-._")))
        part, done, total, header = folder / f".containment-{f.id}.part", 0, 0, ""
        try:
            # The CDN link is already signed; the API key is never sent there.
            req = urllib.request.Request(url, headers={"User-Agent": f"Containment/{__version__} (Linux)"})
            with opener().open(req, timeout=40) as r, part.open("wb") as o:
                total = int(r.headers.get("Content-Length") or 0)
                header = r.headers.get("Content-Disposition") or ""
                while chunk := r.read(1 << 18):
                    o.write(chunk)
                    done += len(chunk)
                    progress(done, total or f.size)
        except OSError as e:
            part.unlink(missing_ok=True)
            raise Problem("The download failed part way. Try again.") from e
        if total and done != total:
            part.unlink(missing_ok=True)
            raise Problem("The download was cut short. Try again.")
        with part.open("rb") as fh:
            head = fh.read(8)
        kind = sniff(head)
        # Name it from the first source that has a usable extension.
        name = ""
        for cand in (_disposition_name(header), Path(urllib.parse.unquote(u.path)).name, f.filename):
            cand = re.sub(r"[^\w.()\- +]+", "_", cand or "").lstrip(".")
            if Path(cand).suffix.lower() in ARCHIVES | PAKS:
                name = cand
                break
        if kind and Path(name).suffix.lower() != kind:
            name = (Path(name).stem if name else re.sub(r"[^\w.()\- +]+", "_", f.name).strip(". ") or "mod") + kind
        if not name:
            part.unlink(missing_ok=True)
            raise Problem(f"Nexus sent {f.name} in a form Containment doesn't recognise. Download it from its Nexus "
                          "page and drop the file on the window instead.")
        out = folder / name
        os.replace(part, out)
        log.info("Downloaded %s (mod %s, file %s, %d bytes)", out.name, f.mod_id, f.id, done)
        return out


def _disposition_name(h: str) -> str:
    m = re.search(r"filename\*\s*=\s*[^']*'[^']*'([^;]+)", h, re.I)
    if m:
        return urllib.parse.unquote(m[1].strip().strip('"'))
    m = re.search(r'filename\s*=\s*"?([^";]+)"?', h, re.I)
    return m[1].strip() if m else ""


def sniff(head: bytes) -> str:
    """Archive type from the first bytes, or "" when it isn't an archive."""
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return ".zip"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return ".7z"
    if head.startswith(b"Rar!\x1a\x07"):
        return ".rar"
    return ""


def _ver(s: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", s))


def newer(files: list[File], file_id: int, uploaded: int, name: str, version: str) -> File | None:
    """Pick the file that replaces the installed one, if there is one."""
    mine = next((f for f in files if file_id and f.id == file_id), None) or \
        min((f for f in files if uploaded and abs(f.date - uploaded) < 60),
            key=lambda f: abs(f.date - uploaded), default=None)
    now = [f for f in files if f.current]
    base = mine.base if mine else parse_name(name)[0].lower()
    same = [f for f in now if f.base == base]
    mains = [f for f in now if f.category == "MAIN"]
    if mine:
        uploaded = mine.date
        if mine.current:
            pool = [f for f in same if f.category == mine.category]
        else:
            # Retired by its author: one main file left is its successor.
            pool = same or (mains if len(mains) == 1 else [])
    else:
        pool = same or (mains if len(mains) == 1 else [])
    best = max(pool, key=lambda f: f.date, default=None)
    if not best or best is mine:
        return None
    if uploaded:
        return best if best.date > uploaded else None
    a, b = _ver(version), _ver(best.version)
    return best if a and b and b > a else None


class Watcher:
    """Spots a download the user started in their browser.

    Matches on exact size, or the mod id in a Nexus file name, and only looks at
    files that appeared after the download was requested."""
    def __init__(self, folder: Path, f: File, minutes=20):
        self.folder, self.want = folder, f
        self.until, self.seen = time.time() + minutes * 60, {}
        self.before = {p.name for p in self._ls()}

    def _ls(self):
        try:
            return [p for p in self.folder.iterdir() if p.suffix.lower() in ARCHIVES | PAKS and p.is_file()]
        except OSError:
            return []

    def poll(self) -> Path | None:
        for p in self._ls():
            if p.name in self.before:
                continue
            try:
                size = p.stat().st_size
            except OSError:
                continue
            exact = bool(self.want.size) and size == self.want.size
            named = parse_name(p.stem)[1] == str(self.want.mod_id)
            settled = self.seen.get(p.name) == size and size > 0
            self.seen[p.name] = size
            partial = any(p.with_name(p.name + x).exists() for x in (".part", ".crdownload"))
            if settled and not partial and (exact or named):
                return p
        return None

    @property
    def expired(self) -> bool:
        return time.time() > self.until


# ---------------------------------------------------------------- nxm:// handler
ENTRY = "containment-nxm.desktop"
MIME = "x-scheme-handler/nxm"


def _env(env) -> dict:
    return env if env is not None else os.environ


def _apps(env=None) -> Path:
    e = _env(env)
    return Path(e.get("XDG_DATA_HOME") or Path(e.get("HOME") or Path.home()) / ".local/share") / "applications"


def _config(env=None) -> Path:
    e = _env(env)
    return Path(e.get("XDG_CONFIG_HOME") or Path(e.get("HOME") or Path.home()) / ".config")


def _app_dirs(env=None) -> list[Path]:
    e = _env(env)
    home = Path(e.get("HOME") or Path.home())
    dirs = [_apps(env)] + [Path(p) / "applications" for p in
                           (e.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":") if p]
    dirs += [home / ".local/share/flatpak/exports/share/applications", Path("/var/lib/flatpak/exports/share/applications")]
    out = []
    for d in dirs:
        if d not in out:
            out.append(d)
    return out


def _desktop_file(name: str, env=None) -> Path | None:
    if not name or "/" in name:
        return None
    return next((d / name for d in _app_dirs(env) if (d / name).is_file()), None)


def app_name(name: str, env=None) -> str:
    """The name people know an app by, e.g. Jackify for com.jackify.app.desktop."""
    f = _desktop_file(name, env)
    if f:
        sect = f.read_text("utf-8", errors="replace").split("[Desktop Entry]", 1)[-1].split("\n[", 1)[0]
        m = re.search(r"^Name\s*=\s*(.+)$", sect, re.M)
        if m:
            return m[1].strip()
    return name.removesuffix(".desktop")


def _mime_lists(env=None) -> list[Path]:
    """mimeapps.list files in the order the freedesktop spec gives them."""
    e = _env(env)
    desks = [d.lower() for d in (e.get("XDG_CURRENT_DESKTOP") or "").split(":") if d]
    out = []
    for base in [_config(env)] + [Path(p) for p in (e.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(":") if p] + \
            [_apps(env)] + [Path(p) / "applications" for p in
                            (e.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":") if p]:
        out += [base / f"{d}-mimeapps.list" for d in desks] + [base / "mimeapps.list"]
    return out


def _section(text: str, name: str, key: str) -> str | None:
    cur = None
    for line in text.splitlines():
        t = line.strip()
        if t.startswith("["):
            cur = t
        elif cur == f"[{name}]" and "=" in t and t.split("=", 1)[0].strip() == key:
            return t.split("=", 1)[1]
    return None


def handler(env=None) -> str:
    for f in _mime_lists(env):
        try:
            v = _section(f.read_text("utf-8", errors="replace"), "Default Applications", MIME)
        except OSError:
            continue
        for name in (v or "").split(";"):
            name = name.strip()
            if name and _desktop_file(name, env):
                return name
    return _xdg(env, "query", "default", MIME)


def _put(text: str, name: str, key: str, value: str | None) -> str:
    """Set (or with None, remove) key in [name], keeping everything else."""
    lines, out, cur, done = text.splitlines(), [], None, False
    for line in lines:
        t = line.strip()
        if t.startswith("["):
            if cur == f"[{name}]" and not done and value is not None:
                while out and not out[-1].strip():
                    out.pop()
                out += [f"{key}={value}", ""]
                done = True
            cur = t
        elif cur == f"[{name}]" and "=" in t and t.split("=", 1)[0].strip() == key:
            if value is not None and not done:
                out.append(f"{key}={value}")
                done = True
            continue
        out.append(line)
    if value is not None and not done:
        if cur != f"[{name}]":
            if out and out[-1].strip():
                out.append("")
            out.append(f"[{name}]")
        out.append(f"{key}={value}")
    return "\n".join(out).rstrip("\n") + "\n"


def _set_default(name: str | None, env=None):
    """Make name the handler in every user list that names one, and in
    ~/.config/mimeapps.list. With None, take our entry out instead."""
    main = _config(env) / "mimeapps.list"
    user = [f for f in _mime_lists(env) if _config(env) in f.parents or _apps(env) in f.parents]
    for f in user:
        try:
            text = f.read_text("utf-8", errors="replace")
        except OSError:
            if f != main:
                continue
            text = ""
        cur = _section(text, "Default Applications", MIME)
        if cur is None and f != main:
            continue
        rest = [x for x in (cur or "").split(";") if x.strip() and x.strip() not in (ENTRY, name)]
        new = ";".join(([name] if name else []) + rest) + ";" if (name or rest) else None
        out = _put(text, "Default Applications", MIME, new)
        if f == main and name:
            added = [x for x in (_section(out, "Added Associations", MIME) or "").split(";") if x.strip() and x != name]
            out = _put(out, "Added Associations", MIME, ";".join([name] + added) + ";")
        if out != text:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_name(f.name + ".containment-tmp")
            tmp.write_text(out, "utf-8")
            os.replace(tmp, f)


def _refresh_caches(env=None):
    """KDE answers from its own cache until it's rebuilt."""
    for tool in ("update-desktop-database", "kbuildsycoca6", "kbuildsycoca5"):
        if shutil.which(tool, path=_env(env).get("PATH")):
            args = [tool, "-q", str(_apps(env))] if tool.startswith("update") else [tool, "--noincremental"]
            try:
                subprocess.run(args, env=env, capture_output=True, timeout=60)
            except (OSError, subprocess.SubprocessError):
                pass


def _xdg(env, *a) -> str:
    try:
        return subprocess.run(["xdg-mime", *a], capture_output=True, text=True, env=env, timeout=15).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _entry_text(exe: str) -> str:
    q = re.sub(r'(["`$\\])', r"\\\1", exe).replace("%", "%%").replace("\\", "\\\\")
    return (f"[Desktop Entry]\nType=Application\nName=Containment (Nexus downloads)\nExec=\"{q}\" %u\n"
            f"Icon=containment\nNoDisplay=true\nTerminal=false\nMimeType={MIME};\n")


def register(nx: Nexus, exe: str, env=None):
    """Become the nxm:// handler, remembering who had it so that links for
    other games still reach them."""
    cur = handler(env)
    if cur and cur != ENTRY:
        nx.prev_handler = cur
        nx.save()
    d = _apps(env)
    d.mkdir(parents=True, exist_ok=True)
    (d / ENTRY).write_text(_entry_text(exe), "utf-8")
    _xdg(env, "default", ENTRY, MIME)
    _set_default(ENTRY, env)
    _refresh_caches(env)
    if handler(env) != ENTRY:
        raise Problem("Your desktop didn't accept Containment as the handler for Nexus download links.")


def refresh_entry(exe: str, env=None):
    """Keep the registered path right after the AppImage is moved or renamed."""
    f = _apps(env) / ENTRY
    if f.exists() and f.read_text("utf-8") != _entry_text(exe):
        f.write_text(_entry_text(exe), "utf-8")


def unregister(nx: Nexus, env=None):
    back = nx.prev_handler if _desktop_file(nx.prev_handler, env) else None
    if back:
        _xdg(env, "default", back, MIME)
    _set_default(back, env)
    (_apps(env) / ENTRY).unlink(missing_ok=True)
    _refresh_caches(env)


def forward(nx: Nexus, url: str, env=None) -> bool:
    """Hand a link for another game to the app that handled them before."""
    name = nx.prev_handler
    f = None if name == ENTRY else _desktop_file(name, env)
    if not f:
        return False
    sect = f.read_text("utf-8", errors="replace").split("[Desktop Entry]", 1)[-1].split("\n[", 1)[0]
    m = re.search(r"^Exec\s*=\s*(.+)$", sect, re.M)
    if not m:
        return False
    try:
        args = shlex.split(m[1].replace("\\\\", "\\"))
    except ValueError:
        return False
    out, put = [], False
    for a in args:
        if a in ("%u", "%U", "%f", "%F"):
            out.append(url)
            put = True
        elif re.fullmatch(r"%[a-zA-Z]", a):
            continue
        else:
            b = re.sub(r"%[uU]", lambda _: url, a)
            put |= b != a
            out.append(b.replace("%%", "%"))
    if not put:
        out.append(url)
    try:
        subprocess.Popen(out, env=env, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    return True


# ---------------------------------------------------------------- BBCode
def plain(text: str) -> str:
    """Nexus descriptions are BBCode with stray HTML; show readable text."""
    import html
    t = re.sub(r"<br\s*/?>", "\n", text or "", flags=re.I)
    t = re.sub(r"\[img[^\]]*\].*?\[/img\]|\[youtube[^\]]*\].*?\[/youtube\]", "", t, flags=re.I | re.S)
    t = re.sub(r"\s*\[\*\]\s*", "\n• ", t)
    t = re.sub(r"\[url=[^\]]*\](.*?)\[/url\]", r"\1", t, flags=re.I | re.S)
    t = re.sub(r"\[/?[a-z]+(?:=[^\]]*)?\]|</?[a-z][^>]*>", "", t, flags=re.I)
    t = html.unescape(t)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", re.sub(r"[ \t]+\n", "\n", t)).strip()
