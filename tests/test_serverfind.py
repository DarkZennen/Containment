"""The server crash finder, against a pretend game panel whose server crashes
when a given mod is on it."""
import json, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import pytest
from test_core import env  # noqa: F401
import test_features as T
from containment import panel as P, server as SV, serverfind as F
from containment.steam import Problem


class FakePanel:
    """Behaves like Pelican: power actions change state; starting writes a game log."""

    def __init__(self, root: Path, crashes_with=None, crash_without_mods=False, restarts=False):
        self.restarts, self.up_since = restarts, 0.0
        self.root, self.crashes_with, self.crash_without_mods = root, crashes_with or (lambda paks: False), crash_without_mods
        self.state, self.starts = "offline", 0
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def _send(self, code, body=None):
                data = json.dumps(body).encode() if body is not None else b""
                self.send_response(code); self.send_header("Content-Length", str(len(data))); self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer good":
                    return self._send(401, {"errors": []})
                if self.path.endswith("/resources"):
                    up = int((time.time() - outer.up_since) * 1000) if outer.state == "running" else 0
                    return self._send(200, {"attributes": {"current_state": outer.state,
                                                           "resources": {"uptime": up}}})
                return self._send(200, {"attributes": {"name": "AF test"}})

            def do_POST(self):
                sig = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["signal"]
                if sig in ("stop", "kill"):
                    outer.state = "offline"
                elif sig == "start":
                    outer.start()
                self._send(204)
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_port}"

    def start(self):
        self.starts += 1
        paks = {p.name for p in (self.root / "Content/Paks").rglob("*.pak")}
        bad = self.crashes_with(paks) or (self.crash_without_mods and True)
        logf = self.root / "Saved/Logs/AbioticFactor.log"; logf.parent.mkdir(parents=True, exist_ok=True)
        logf.write_text("LogInit: Display: Engine is initialized.\n" if not bad else
                        "LogWindows: Error: === Critical error: ===\nFatal error!\n")
        self.state = "running" if not bad else "offline"
        self.up_since = time.time() - 30
        if bad and self.restarts:
            # Like Pelican: the crashed server is started again at once, and the game moves the old log aside.
            logf.rename(logf.with_name("AbioticFactor-backup-2026.12.24-21.00.00.log"))
            logf.write_text("LogInit: Display: Engine is initialized.\n")
            self.state, self.up_since = "running", time.time()


@pytest.fixture
def setup(env, tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1"); monkeypatch.setenv("no_proxy", "127.0.0.1")
    a, b, c = T.three(env)
    m = env.m
    for x in (a, b, c):
        m.set_enabled(x, True)
    r = T.server(tmp_path)
    T.W(r / "Binaries/Win64/version.dll"); T.W(r / "Binaries/Win64/ue4ss/UE4SS.dll")
    s = SV.add_server(m, r)
    return m, s, r, (a, b, c)


def test_guess_id():
    assert P.guess_id("/var/mnt/unraid/pelican-node/data/1fc526ca-63d5-476b-adba-cbace5245f17/AbioticFactor") == "1fc526ca"
    assert P.guess_id("/srv/af") == ""


def test_finds_the_crashing_mod(setup):
    m, s, r, (a, b, c) = setup
    fake = FakePanel(r, crashes_with=lambda paks: "C_P.pak" in paks)
    p = P.Panel(fake.url, "good", "1fc526ca")
    assert p.name() == "AF test"
    run = F.find(m, s, p, F.Run(), settle=0, poll=0.01)
    assert run.outcome == "found" and run.culprit == c.id
    F.finish(m, s, p, run, leave_out=True)
    assert c.id in s["skip"] and fake.state == "running"
    assert not (r / "Content/Paks/C_P.pak").exists() and (r / "Content/Paks/A_P.pak").exists()


def test_crash_without_any_mods(setup):
    m, s, r, _ = setup
    fake = FakePanel(r, crash_without_mods=True)
    run = F.find(m, s, P.Panel(fake.url, "good", "x"), F.Run(), settle=0, poll=0.01)
    assert run.outcome == "baseline" and fake.starts == 1


def test_bad_key(setup):
    _m, _s, r, _ = setup
    fake = FakePanel(r)
    with pytest.raises(Problem, match="API key"):
        P.Panel(fake.url, "wrong", "x").name()


def test_key_kept_out_of_state(setup, tmp_path):
    m, s, r, _ = setup
    s["panel"] = {"url": "http://p:8080/", "id": "1fc526ca"}
    P.save_key(m.data, "http://p:8080/", "1fc526ca", "secret")
    assert P.load(m.data, s).key == "secret"
    assert "secret" not in (m.data / "state.json").read_text()
    assert oct((m.data / "panels.json").stat().st_mode & 0o777) == "0o600"


def test_crash_hidden_by_panel_restart(setup):
    m, s, r, (a, b, c) = setup
    fake = FakePanel(r, crashes_with=lambda paks: "C_P.pak" in paks, restarts=True)
    run = F.find(m, s, P.Panel(fake.url, "good", "x"), F.Run(), settle=0.3, poll=0.01)
    assert run.outcome == "found" and run.culprit == c.id


def test_by_hand(setup):
    m, s, r, (a, b, c) = setup
    fake = FakePanel(r)
    run = F.Run(by_hand=True)

    def answer():  # the person says it crashed whenever C is on the server
        while run.outcome == "":
            if run.waiting and not run.answer:
                run.answer = "crashed" if (r / "Content/Paks/C_P.pak").exists() else "fine"
            time.sleep(0.01)
    threading.Thread(target=answer, daemon=True).start()
    F.find(m, s, P.Panel(fake.url, "good", "x"), run, poll=0.01)
    assert run.outcome == "found" and run.culprit == c.id
