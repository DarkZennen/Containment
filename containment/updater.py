"""Updates for Containment itself, from the GitHub repo.

Each build is published on the repo's `releases` branch: the AppImage plus
`latest.json` (version, notes, file name, size, SHA-256). The new AppImage is
downloaded next to the running one, checked, and swapped in; it takes effect
when Containment restarts. The old one is kept beside it as `.previous`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .net import opener
from .steam import Problem

REPO = "DarkZennen/containment"
BRANCH = "releases"
ASSET = "Containment-x86_64.AppImage"
PAGE = f"https://github.com/{REPO}"
CHANGELOG_URL = f"{PAGE}/blob/main/containment/CHANGELOG.md"
DOWNLOAD_URL = f"{PAGE}/raw/{BRANCH}/{ASSET}"


def base_url() -> str:
    return os.environ.get("CONTAINMENT_UPDATE_URL") or f"https://raw.githubusercontent.com/{REPO}/{BRANCH}"


@dataclass
class Release:
    version: str
    notes: str
    file: str
    size: int
    sha256: str


def parse_version(v: str) -> list[int]:
    out = []
    for p in re.split(r"[.\-+]", v.strip().lstrip("vV")):
        if not p.isdigit():
            break
        out.append(int(p))
    return out


def is_newer(candidate: str, current: str = __version__) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    n = max(len(a), len(b))
    a, b = a + [0] * (n - len(a)), b + [0] * (n - len(b))
    return a > b


def _get(url: str, timeout: float = 20):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": f"Containment/{__version__}"})
    try:
        return opener().open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise Problem("No Containment update has been published yet.") from None
        raise Problem(f"GitHub answered with an error ({e.code}). Try again later.") from None
    except OSError as e:
        raise Problem(f"Couldn't reach GitHub to check for updates ({getattr(e, 'reason', e)}).") from None


def latest() -> Release:
    """What's published, whether or not it's newer."""
    with _get(f"{base_url()}/latest.json") as r:
        try:
            v = json.loads(r.read(1 << 20))
        except ValueError:
            raise Problem("The update information on GitHub isn't readable.") from None
    rel = Release(version=str(v.get("version", "")).lstrip("vV"), notes=str(v.get("notes", "")).strip(),
                  file=str(v.get("file") or ASSET), size=int(v.get("size") or 0),
                  sha256=str(v.get("sha256", "")).lower())
    if not rel.version or "/" in rel.file or rel.file.startswith("."):
        raise Problem("The update information on GitHub is incomplete.")
    return rel


def check() -> Release | None:
    """The published build, if it's newer than this one."""
    rel = latest()
    return rel if is_newer(rel.version) else None


def running_appimage() -> Path | None:
    p = os.environ.get("APPIMAGE")
    return Path(p) if p and Path(p).is_file() else None


def install(rel: Release, progress=lambda done, total: None) -> Path:
    """Download `rel` and put it in place of the running AppImage."""
    target = running_appimage()
    if not target:
        raise Problem("Only the AppImage can update itself. Download the new version from GitHub instead.")
    if not os.access(target.parent, os.W_OK):
        raise Problem(f"Containment can't write to {target.parent}, so it can't update itself there. "
                      "Download the new version from GitHub instead.")
    tmp = target.with_name(target.name + ".update-download")
    total = rel.size
    done = 0
    h = hashlib.sha256()
    try:
        with _get(f"{base_url()}/{rel.file}", timeout=60) as r, open(tmp, "wb") as out:
            total = int(r.headers.get("Content-Length") or 0) or rel.size
            while chunk := r.read(256 * 1024):
                h.update(chunk)
                out.write(chunk)
                done += len(chunk)
                progress(done, total)
            out.flush()
            os.fsync(out.fileno())
        with open(tmp, "rb") as f:
            head = f.read(4)
        got = h.hexdigest()
        if head != b"\x7fELF" or (total and done != total) or (rel.sha256 and got != rel.sha256):
            raise Problem("The download didn't come through intact, so nothing was changed. Try again later.")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(tmp, 0o755)
    backup = target.with_name(target.name + ".previous")
    backup.unlink(missing_ok=True)
    os.rename(target, backup)  # the running copy keeps working; it's already open
    try:
        os.rename(tmp, target)
    except OSError as e:
        os.rename(backup, target)
        tmp.unlink(missing_ok=True)
        raise Problem(f"Couldn't put the new version in place ({e}). Nothing was changed.") from None
    return target


def changelog() -> str:
    try:
        return (Path(__file__).with_name("CHANGELOG.md")).read_text(encoding="utf-8")
    except OSError:
        return ""


def changelog_since(version: str) -> str:
    """The changelog sections newer than `version`, for "what's new" after an update."""
    out, keep = [], False
    for line in changelog().splitlines():
        if line.startswith("## "):
            keep = is_newer(line[3:].split()[0], version) if version else True
        if keep:
            out.append(line)
    return "\n".join(out).strip()
