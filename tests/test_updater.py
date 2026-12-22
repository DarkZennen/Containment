import hashlib, http.server, json, os, threading
import pytest
from containment import updater, __version__
from containment.steam import Problem

NEW = b"\x7fELF" + b"new build " * 5000


@pytest.fixture
def srv(tmp_path, monkeypatch):
    files = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = files.get(self.path.lstrip("/"))
            if body is None:
                self.send_response(404); self.end_headers(); return
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a): pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setenv("CONTAINMENT_UPDATE_URL", f"http://127.0.0.1:{s.server_port}")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1"); monkeypatch.setenv("no_proxy", "127.0.0.1")
    yield files
    s.shutdown()


def publish(files, version, body=NEW, sha=None):
    files["latest.json"] = json.dumps({"version": version, "notes": "- Better things", "file": updater.ASSET,
                                       "size": len(body), "sha256": sha or hashlib.sha256(body).hexdigest()}).encode()
    files[updater.ASSET] = body


def test_versions():
    assert updater.is_newer("0.5.1", "0.5.0") and updater.is_newer("v0.10.0", "0.9.9") and updater.is_newer("1.0", "0.9")
    assert not updater.is_newer("0.5.0", "0.5.0") and not updater.is_newer("0.4.9", "0.5.0")


def test_check(srv):
    with pytest.raises(Problem, match="published"):
        updater.check()
    publish(srv, __version__)
    assert updater.check() is None
    publish(srv, "99.0.0")
    r = updater.check()
    assert r.version == "99.0.0" and "Better" in r.notes


def test_install_swaps_and_keeps_previous(srv, tmp_path, monkeypatch):
    img = tmp_path / "Containment.AppImage"; img.write_bytes(b"\x7fELF old")
    monkeypatch.setenv("APPIMAGE", str(img))
    publish(srv, "99.0.0")
    seen = []
    out = updater.install(updater.check(), lambda d, t: seen.append((d, t)))
    assert out == img and img.read_bytes() == NEW and os.access(img, os.X_OK)
    assert (tmp_path / "Containment.AppImage.previous").read_bytes() == b"\x7fELF old"
    assert seen[-1] == (len(NEW), len(NEW))


def test_bad_download_changes_nothing(srv, tmp_path, monkeypatch):
    img = tmp_path / "c.AppImage"; img.write_bytes(b"\x7fELF old")
    monkeypatch.setenv("APPIMAGE", str(img))
    publish(srv, "99.0.0", sha="0" * 64)
    with pytest.raises(Problem, match="intact"):
        updater.install(updater.check())
    publish(srv, "99.0.0", body=b"<html>not an appimage</html>")
    with pytest.raises(Problem, match="intact"):
        updater.install(updater.check())
    assert img.read_bytes() == b"\x7fELF old" and sorted(p.name for p in tmp_path.iterdir()) == ["c.AppImage"]


def test_not_an_appimage(srv, monkeypatch):
    monkeypatch.delenv("APPIMAGE", raising=False)
    publish(srv, "99.0.0")
    with pytest.raises(Problem, match="Only the AppImage"):
        updater.install(updater.check())


def test_changelog():
    log = updater.changelog()
    assert f"## {__version__}" in log, "add this version to CHANGELOG.md"
    since = updater.changelog_since("0.4.2")
    assert "## 0.5.0" in since and "## 0.4.2" not in since
