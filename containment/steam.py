"""Finding Steam, the game and its launch options on Linux."""
from __future__ import annotations

import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

APP_ID = "427410"
EXE = "AbioticFactor-Win64-Shipping.exe"
OVERRIDE = "dwmapi=n,b"
_ID64_BASE = 76561197960265728


class Problem(Exception):
    """An error whose text is meant to be read by the person using the app."""


# ---------------------------------------------------------------- VDF parsing
@dataclass
class Tok:
    kind: str  # "str", "{" or "}"
    text: str
    start: int
    end: int


_ESC = {"n": "\n", "t": "\t", "\\": "\\", '"': '"'}


def vdf_tokens(s: str) -> list[Tok]:
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c.isspace() or c == "\ufeff":
            i += 1
        elif s.startswith("//", i):
            j = s.find("\n", i)
            i = n if j < 0 else j
        elif c in "{}":
            out.append(Tok(c, c, i, i + 1))
            i += 1
        elif c == '"':
            j, buf = i + 1, []
            while j < n and s[j] != '"':
                if s[j] == "\\" and j + 1 < n:
                    buf.append(_ESC.get(s[j + 1], s[j : j + 2]))
                    j += 2
                else:
                    buf.append(s[j])
                    j += 1
            if j >= n:
                raise ValueError("unterminated string")
            out.append(Tok("str", "".join(buf), i, j + 1))
            i = j + 1
        else:
            j = i
            while j < n and not s[j].isspace() and s[j] not in '{}"':
                j += 1
            out.append(Tok("str", s[i:j], i, j))
            i = j
    return out


@dataclass
class Block:
    """Entries are (key, value Tok or Block). `close` is the offset of its }."""
    items: list
    close: int

    def get(self, key: str):
        for k, v in self.items:
            if k.lower() == key.lower():
                return v
        return None

    def text(self, key: str, default=""):
        v = self.get(key)
        return v.text if isinstance(v, Tok) else default


def vdf_parse(s: str) -> Block:
    toks = vdf_tokens(s)
    pos = 0

    def block(top: bool) -> Block:
        nonlocal pos
        items = []
        while pos < len(toks):
            t = toks[pos]
            pos += 1
            if t.kind == "}":
                if top:
                    raise ValueError("unexpected }")
                return Block(items, t.start)
            if t.kind != "str" or pos >= len(toks):
                raise ValueError("malformed VDF")
            v = toks[pos]
            pos += 1
            if v.kind == "{":
                items.append((t.text, block(False)))
            elif v.kind == "str":
                items.append((t.text, v))
            else:
                raise ValueError("malformed VDF")
        if not top:
            raise ValueError("missing }")
        return Block(items, len(s))

    return block(True)


def _read(p: Path) -> str:
    return p.read_text("utf-8", errors="surrogateescape")


# ---------------------------------------------------------------- locations
def steam_roots(home: Path | None = None) -> list[Path]:
    home = home or Path.home()
    cands = [
        home / ".local/share/Steam",
        home / ".steam/steam",
        home / ".steam/root",
        home / ".steam/debian-installation",
        home / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
        home / ".var/app/com.valvesoftware.Steam/data/Steam",
        home / "snap/steam/common/.local/share/Steam",
    ]
    out, seen = [], set()
    for c in cands:
        if (c / "steamapps").is_dir() or (c / "userdata").is_dir():
            r = c.resolve()
            if r not in seen:
                seen.add(r)
                out.append(r)
    return out


def libraries(root: Path) -> list[Path]:
    libs = [root]
    for rel in ("steamapps/libraryfolders.vdf", "config/libraryfolders.vdf"):
        try:
            top = vdf_parse(_read(root / rel)).get("libraryfolders")
        except (OSError, ValueError):
            continue
        if isinstance(top, Block):
            for k, v in top.items:
                path = v.text("path") if isinstance(v, Block) else (v.text if k.isdigit() else "")
                if path:
                    libs.append(Path(path))
    out = []
    for p in libs:
        if p not in out:
            out.append(p)
    return out


def ci(base: Path, *parts: str) -> Path:
    """Join parts to base, matching existing names regardless of case.

    The game is a Windows build, so mods and guides are careless about case;
    Linux filesystems are not."""
    cur = base
    for part in parts:
        nxt = cur / part
        if not nxt.exists():
            try:
                low = part.lower()
                nxt = next((e for e in cur.iterdir() if e.name.lower() == low), nxt)
            except OSError:
                pass
        cur = nxt
    return cur


def game_root(path: Path) -> Path | None:
    """Accept the exe, any folder inside the game, or the Steam folder itself."""
    path = path.expanduser()
    if path.is_file():
        path = path.parent
    for c in (path, ci(path, "AbioticFactor"), *path.parents):
        if ci(c, "Binaries", "Win64", EXE).is_file():
            return c
    return None


def find_game(home: Path | None = None) -> Path | None:
    for root in steam_roots(home):
        for lib in libraries(root):
            apps = lib / "steamapps"
            names = ["AbioticFactor"]
            try:
                st = vdf_parse(_read(apps / f"appmanifest_{APP_ID}.acf")).get("AppState")
                if isinstance(st, Block) and st.text("installdir"):
                    names.insert(0, st.text("installdir"))
            except (OSError, ValueError):
                pass
            for n in names:
                d = ci(apps / "common", n)
                if d.is_dir() and (g := game_root(d)):
                    return g
    return None


def game_build(game: Path) -> tuple[str, int]:
    """(Steam build id, time of last update) from the game's app manifest."""
    apps = game.parents[2] if len(game.parents) > 2 else None
    try:
        st = vdf_parse(_read(apps / f"appmanifest_{APP_ID}.acf")).get("AppState")
    except (OSError, ValueError, TypeError):
        return "", 0
    if not isinstance(st, Block):
        return "", 0
    up = st.text("LastUpdated")
    return st.text("buildid"), int(up) if up.isdigit() else 0


# ---------------------------------------------------------------- processes
def _procs():
    me = os.getpid()
    for d in Path("/proc").iterdir():
        if d.name.isdigit() and int(d.name) != me:
            yield d


def steam_running() -> bool:
    for d in _procs():
        try:
            if (d / "comm").read_text().strip() == "steam":
                return True
        except OSError:
            pass
    return False


def game_running() -> bool:
    # Wine rewrites argv[0] to the Windows path of the exe; a loader may put it second.
    want = EXE.lower().encode()
    for d in _procs():
        try:
            args = (d / "cmdline").read_bytes().split(b"\0", 3)[:3]
        except OSError:
            continue
        if any(re.split(rb"[\\/]", a)[-1].lower() == want for a in args):
            return True
    return False


# ---------------------------------------------------------------- launch options
_WDO = re.compile(r"""(?<!\S)WINEDLLOVERRIDES=("[^"]*"|'[^']*'|\S*)""")


def _entries(value: str) -> list[tuple[list[str], str]]:
    out = []
    for part in value.strip("\"'").split(";"):
        if part.strip():
            names, _, mode = part.partition("=")
            out.append(([n.strip() for n in names.split(",") if n.strip()], mode.strip()))
    return out


def _is_dwmapi(name: str) -> bool:
    return name.lower().removesuffix(".dll").lstrip("*") == "dwmapi"


def has_override(opts: str) -> bool:
    m = _WDO.search(opts)
    return bool(m) and "%command%" in opts and any(
        mode.lower().startswith("n") and any(map(_is_dwmapi, names))
        for names, mode in _entries(m.group(1)))


def with_override(opts: str) -> str:
    """Add the DLL override to existing launch options without losing any."""
    opts = opts.strip()
    if has_override(opts):
        return opts
    if "%command%" not in opts:
        # Plain game arguments (e.g. "-dx11") go after the command.
        m = _WDO.match(opts)
        opts = f"{m.group(0)} %command%{opts[m.end():]}" if m else f"%command% {opts}".strip()
    m = _WDO.search(opts)
    if not m:
        return f'WINEDLLOVERRIDES="{OVERRIDE}" {opts}'
    keep = []
    for names, mode in _entries(m.group(1)):
        names = [n for n in names if not _is_dwmapi(n)]
        if names:
            keep.append(f"{','.join(names)}={mode}")
    val = ";".join(keep + [OVERRIDE])
    return f'{opts[:m.start()]}WINEDLLOVERRIDES="{val}"{opts[m.end():]}'


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


@dataclass
class LaunchOptions:
    file: Path
    value: str

    @property
    def ok(self) -> bool:
        return has_override(self.value)


def _config_file(home: Path | None) -> Path | None:
    best: tuple[float, Path] | None = None
    for root in steam_roots(home):
        recent = None
        try:
            users = vdf_parse(_read(root / "config/loginusers.vdf")).get("users")
            for k, v in (users.items if isinstance(users, Block) else []):
                if isinstance(v, Block) and v.text("MostRecent") == "1" and k.isdigit():
                    recent = str(int(k) - _ID64_BASE)
        except (OSError, ValueError):
            pass
        for f in root.glob("userdata/*/config/localconfig.vdf"):
            uid = f.parent.parent.name
            if uid == "0":
                continue
            score = f.stat().st_mtime + (1e12 if uid == recent else 0)
            if best is None or score > best[0]:
                best = (score, f)
    return best[1] if best else None


_PATH = ("Software", "Valve", "Steam", "apps", APP_ID)


_lo_cache: dict = {}


def read_launch_options(home: Path | None = None) -> LaunchOptions | None:
    f = _config_file(home)
    if not f:
        return None
    try:
        st = f.stat()
        stamp = (str(f), st.st_mtime_ns, st.st_size)
        if stamp in _lo_cache:  # the file can be megabytes; only re-read when it changes
            return LaunchOptions(f, _lo_cache[stamp])
        node = vdf_parse(_read(f)).get("UserLocalConfigStore")
    except (OSError, ValueError):
        return None
    for key in _PATH:
        node = node.get(key) if isinstance(node, Block) else None
    value = node.text("LaunchOptions") if isinstance(node, Block) else ""
    _lo_cache.clear()
    _lo_cache[stamp] = value
    return LaunchOptions(f, value)


def edit_launch_options(text: str, value: str) -> str:
    """Return localconfig.vdf text with only this game's LaunchOptions changed."""
    node = vdf_parse(text).get("UserLocalConfigStore")
    if not isinstance(node, Block):
        raise ValueError("not a localconfig.vdf")
    for depth, key in enumerate(_PATH):
        nxt = node.get(key)
        if isinstance(nxt, Tok):
            raise ValueError("unexpected layout")
        if nxt is None:
            rest = _PATH[depth:]
            at = text.rfind("\n", 0, node.close) + 1
            if text[at:node.close].strip():
                at = node.close
            ind = depth + 1
            s = ""
            for i, k in enumerate(rest):
                t = "\t" * (ind + i)
                s += f'{t}"{k}"\n{t}{{\n'
            s += "\t" * (ind + len(rest)) + f'"LaunchOptions"\t\t{_quote(value)}\n'
            for i in reversed(range(len(rest))):
                s += "\t" * (ind + i) + "}\n"
            return text[:at] + s + text[at:]
        node = nxt
    cur = node.get("LaunchOptions")
    if isinstance(cur, Tok):
        return text[: cur.start] + _quote(value) + text[cur.end :]
    at = text.rfind("\n", 0, node.close) + 1
    if text[at:node.close].strip():
        at = node.close
    return text[:at] + "\t" * 6 + f'"LaunchOptions"\t\t{_quote(value)}\n' + text[at:]


def set_launch_override(home: Path | None = None) -> str:
    """Write the override into Steam's config. Steam has to be closed, because
    it rewrites this file from memory when it exits."""
    if steam_running():
        raise Problem("Steam is running and would overwrite the change. Exit Steam completely "
                      "(Steam menu → Exit), then try again — or paste the copied option yourself.")
    lo = read_launch_options(home)
    if not lo:
        raise Problem("Couldn't read Steam's settings file. Copy the launch option and paste it "
                      "into the game's Properties in Steam instead.")
    new = with_override(lo.value)
    if new == lo.value:
        return new
    text = _read(lo.file)
    out = edit_launch_options(text, new)
    # Re-read our own output before it replaces anything.
    node = vdf_parse(out).get("UserLocalConfigStore")
    for k in _PATH:
        node = node.get(k)
    if node.text("LaunchOptions") != new:
        raise Problem("The edit to Steam's settings didn't check out, so nothing was changed.")
    shutil.copy2(lo.file, lo.file.with_name(f"localconfig.vdf.containment-{time.strftime('%Y%m%d-%H%M%S')}"))
    tmp = lo.file.with_name("localconfig.vdf.containment-tmp")
    tmp.write_text(out, "utf-8", errors="surrogateescape", newline="")
    shutil.copymode(lo.file, tmp)
    os.replace(tmp, lo.file)
    from .logs import log
    log.info("Set the game's launch options to: %s", new)
    return new
