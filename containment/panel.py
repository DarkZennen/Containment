"""Talking to a game panel (Pelican or Pterodactyl) to start and stop a server.

Both panels share the same client API: a user makes an API key under their
account, and each server has a short id (the first part of its long id, which
is also the name of its folder on the node)."""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__
from .net import opener
from .steam import Problem

UUID = re.compile(r"([0-9a-f]{8})-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def guess_id(path: str) -> str:
    """The panel's short id for a server, from its folder (…/data/<uuid>/…)."""
    m = UUID.search(path)
    return m.group(1).lower() if m else ""


class Panel:
    def __init__(self, url: str, key: str, ident: str):
        self.url, self.key, self.id = url.rstrip("/"), key.strip(), ident.strip()

    def _req(self, method: str, path: str, body: dict | None = None):
        req = urllib.request.Request(
            f"{self.url}/api/client/servers/{self.id}{path}", method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.key}", "Accept": "application/json",
                     "Content-Type": "application/json", "User-Agent": f"Containment/{__version__}"})
        try:
            with opener().open(req, timeout=20) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise Problem("The game panel didn't accept the API key, or the key can't control this server.") from None
            if e.code == 404:
                raise Problem(f"The game panel has no server with the id {self.id}.") from None
            if e.code == 409:
                raise Problem("The game panel is busy with this server (installing or changing state). Try again "
                              "in a minute.") from None
            raise Problem(f"The game panel answered with an error ({e.code}).") from None
        except OSError as e:
            raise Problem(f"Couldn't reach the game panel at {self.url} ({getattr(e, 'reason', e)}).") from None
        try:
            return json.loads(raw) if raw.strip() else {}
        except ValueError:
            raise Problem("That address answered, but not like a Pelican or Pterodactyl panel. Check the address "
                          "(for example http://192.168.1.10:8080).") from None

    def name(self) -> str:
        return self._req("GET", "")["attributes"]["name"]

    def state(self) -> str:
        """offline, starting, running or stopping."""
        return self.status()[0]

    def status(self) -> tuple[str, int]:
        """The state, and how long the server has been up in milliseconds (0 if the panel doesn't say)."""
        a = self._req("GET", "/resources")["attributes"]
        try:
            up = int((a.get("resources") or {}).get("uptime") or 0)
        except (TypeError, ValueError):
            up = 0
        return a["current_state"], up

    def power(self, signal: str):
        self._req("POST", "/power", {"signal": signal})

    def stop(self, stopped=lambda: False, timeout: float = 90) -> None:
        """Stop the server and wait until it's off (killing it if it hangs)."""
        if self.state() == "offline":
            return
        self.power("stop")
        end = time.time() + timeout
        wait = 0.2
        while time.time() < end:
            if stopped():
                return
            if self.state() == "offline":
                return
            time.sleep(wait)
            wait = min(3, wait * 2)
        self.power("kill")
        for _ in range(10):
            time.sleep(2)
            if self.state() == "offline":
                return
        raise Problem("The server didn't stop. Stop it in the game panel, then try again.")


# ---- saved connections (the key stays out of state.json)

def _store(data: Path) -> Path:
    return data / "panels.json"


def save_key(data: Path, url: str, ident: str, key: str):
    p = _store(data)
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        d = {}
    d[f"{url.rstrip('/')}|{ident}"] = key.strip()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def load(data: Path, s: dict) -> Panel | None:
    info = s.get("panel") or {}
    if not info.get("url") or not info.get("id"):
        return None
    try:
        key = json.loads(_store(data).read_text()).get(f"{info['url'].rstrip('/')}|{info['id']}", "")
    except (OSError, ValueError):
        key = ""
    return Panel(info["url"], key, info["id"]) if key else None
