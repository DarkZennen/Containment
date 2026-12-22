import os, stat, subprocess, time
from pathlib import Path
import pytest
from test_core import env, mkzip  # noqa: F401
from fake_nexus import Fake, LUA1, LUA2, PAK
from containment import nexus as N
from containment.core import Origin, upload_time
from containment.nexus import File, Link, Nexus, Watcher, newer, parse_nxm, plain
from containment.steam import Problem
pytestmark = pytest.mark.skipif("NEXUS_SCHEMA" not in os.environ, reason="needs NEXUS_SCHEMA")

@pytest.fixture
def fake(monkeypatch, tmp_path):
    f = Fake(); monkeypatch.setattr(N, "API", f.base); f.nx = Nexus(tmp_path); f.dir = tmp_path; return f

def test_browse(fake):
    a, total = fake.nx.search(); assert a[0]["name"] == "Better Workbench" and total == 46 and len(a) == 20
    assert fake.nx.search(offset=40)[0] and fake.nx.search("retro")[1] == 1
    h = fake.calls[0][1]; assert h["Application-Name"] == "Containment" and h["Application-Version"] and "apikey" not in {k.lower() for k in h}
    for s in N.SORTS.values(): fake.nx.search(sort=s)
    i = fake.nx.info(112); assert i["modRequirements"]["nexusRequirements"]["nodes"][0]["modId"] == "35"
    fs = fake.nx.files(112); assert [f.id for f in fs] == [502, 501] and fs[0].size == len(LUA2) and not fs[1].current

def test_key(fake):
    with pytest.raises(Problem, match="API key"): fake.nx.sign_in("bad")
    assert not fake.nx.key
    fake.nx.sign_in(" good-key\n"); assert stat.S_IMODE(fake.nx.store.stat().st_mode) == 0o600
    n = Nexus(fake.dir); assert n.key == "good-key" and n.premium and n.user == "Tester"
    n.sign_out(); assert "good-key" not in n.store.read_text()

def test_download(fake):
    fake.nx.sign_in("good-key"); seen = []
    p = fake.nx.download(fake.nx.file(112, 502), fake.dir, progress=lambda d, t: seen.append((d, t)))
    assert p.read_bytes() == LUA2 and seen[-1] == (len(LUA2), len(LUA2)) and p.parent == fake.dir
    cdn = next(c for c in fake.calls if c[0].startswith("/cdn/")); assert "apikey" not in {k.lower() for k in cdn[1]}

def test_free(fake):
    fake.premium = False; fake.nx.sign_in("good-key"); f = fake.nx.file(58, 601)
    with pytest.raises(Problem, match="Premium"): fake.nx.download(f, fake.dir)
    exp = str(int(time.time()) + 99)
    assert fake.nx.download(f, fake.dir, Link("abioticfactor", 58, 601, "nxmkey", exp, "7")).read_bytes() == PAK
    with pytest.raises(Problem, match="different"): fake.nx.download(f, fake.dir, Link("abioticfactor", 58, 601, "nxmkey", exp, "8"))
    with pytest.raises(Problem, match="expired"): fake.nx.download(f, fake.dir, Link("abioticfactor", 58, 601, "nxmkey", "5", "7"))

def test_nxm_parse():
    l = parse_nxm("nxm://abioticfactor/mods/112/files/502?key=a-b_c&expires=17&user_id=7")
    assert (l.domain, l.mod_id, l.file_id, l.key, l.expires, l.user_id) == ("abioticfactor", 112, 502, "a-b_c", "17", "7") and "a-b_c" not in repr(l)
    assert parse_nxm("nxm://abioticfactor/collections/x/revisions/1") is None and parse_nxm("https://x/mods/1/files/2") is None

def F(i, n, v, d, c="MAIN"): return File(i, 1, n, v, c, d)
def test_newer():
    fs = [F(3, "Mod", "1.2", 30), F(2, "Mod", "1.1", 20, "OLD_VERSION"), F(9, "Addon", "5", 50, "OPTIONAL")]
    assert newer(fs, 2, 0, "", "").id == 3 and newer(fs, 3, 0, "", "") is None and newer(fs, 9, 0, "", "") is None
    assert newer(fs, 0, 20, "whatever", "").id == 3
    assert newer(fs, 0, 0, "Mod", "1.1").id == 3 and newer(fs, 0, 0, "Mod", "1.2") is None and newer(fs, 0, 0, "Mod", "") is None
    assert newer([F(5, "Renamed", "2", 60), F(1, "Orig", "1", 5, "ARCHIVED")], 1, 0, "", "").id == 5
    two = [F(5, "Red", "2", 60), F(6, "Blue", "2", 61), F(1, "Orig", "1", 5, "ARCHIVED")]; assert newer(two, 1, 0, "", "") is None
    assert newer(two, 5, 0, "", "") is None and newer([], 5, 0, "x", "1") is None

def test_update_roundtrip(env, fake):
    z = env.dl / "Better Workbench-112-1-4-1761000000.zip"; z.write_bytes(LUA1)
    assert upload_time(z.stem) == 1761000000
    m = env.m.add(z); env.m.set_enabled(m, True); d = env.g / "Binaries/Win64/ue4ss/Mods/Bench"; (d / "cfg.json").write_text("mine")
    r = fake.nx.check([(m.id, 112, m.file_id, m.uploaded, m.file_name, m.version)])[m.id]; assert r.id == 502
    m.update = {"id": r.id}; p = fake.dir / "u.zip"; p.write_bytes(LUA2)
    n = env.m.add(p, Origin(112, 502, "Better Workbench", r.name, r.version, r.date)); assert len(env.m.mods) == 1 and n.id == m.id
    assert n.enabled and not n.update and (d / "Scripts/main.lua").read_text() == "v2" and (d / "cfg.json").read_text() == "mine"
    assert fake.nx.check([(n.id, 112, n.file_id, n.uploaded, n.file_name, n.version)])[n.id] is None

def test_optional_file_is_separate(env):
    a = env.m.add(mkzip(env.dl / "a.zip", {"A_P.pak": "1"}), Origin(58, 601, "Retro", "Retro Audio", "1", 5))
    b = env.m.add(mkzip(env.dl / "b.zip", {"B_P.pak": "1"}), Origin(58, 602, "Retro", "No alarms", "1", 6, False))
    assert a.id != b.id and b.name == "Retro – No alarms"

def test_watcher(tmp_path):
    (tmp_path / "old.zip").write_bytes(b"12345"); w = Watcher(tmp_path, File(1, 112, "x", size=5))
    (tmp_path / "other.zip").write_bytes(b"123"); (tmp_path / "new.zip").write_bytes(b"123"); w.poll(); w.poll()
    assert w.poll() is None
    (tmp_path / "new.zip").write_bytes(b"12345"); (tmp_path / "new.zip.part").touch(); w.poll(); assert w.poll() is None
    (tmp_path / "new.zip.part").unlink(); assert w.poll().name == "new.zip"
    w = Watcher(tmp_path, File(1, 112, "x", size=0)); (tmp_path / "Mod-112-1-0-1761000000.zip").write_bytes(b"1"); w.poll(); assert w.poll()

@pytest.fixture
def desk(tmp_path, monkeypatch):
    h = tmp_path / "h"; b = tmp_path / "bin"; b.mkdir(); (h / "share/applications").mkdir(parents=True); (h / "cfg").mkdir()
    for k, v in dict(HOME=h, XDG_DATA_HOME=h / "share", XDG_CONFIG_HOME=h / "cfg", XDG_DATA_DIRS=h / "sys").items(): monkeypatch.setenv(k, str(v))
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    (b / "jackify").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {tmp_path}/got\n'); (b / "jackify").chmod(0o755)
    (h / "share/applications/jackify.desktop").write_text(f'[Desktop Entry]\nType=Application\nName=J\nExec="{b}/jackify" --link %u\nMimeType=x-scheme-handler/nxm;\n')
    subprocess.run(["xdg-mime", "default", "jackify.desktop", N.MIME], check=True); return tmp_path

def test_handler(desk):
    nx = Nexus(desk); exe = str(desk / "My Apps/Con tain$ment.AppImage")
    assert N.handler() == "jackify.desktop"; N.register(nx, exe); assert N.handler() == N.ENTRY and nx.prev_handler == "jackify.desktop"
    N.register(nx, exe); assert Nexus(desk).prev_handler == "jackify.desktop"
    url = "nxm://skyrimspecialedition/mods/1/files/2?key=a&expires=1"
    assert N.forward(nx, url); time.sleep(.5); assert (desk / "got").read_text().split() == ["--link", url]
    N.refresh_entry("/new/place.AppImage"); assert "/new/place.AppImage" in (N._apps() / N.ENTRY).read_text()
    N.unregister(nx); assert N.handler() == "jackify.desktop"
    nx.prev_handler = ""; assert not N.forward(nx, url)

def test_plain(): assert plain("[b]A &amp; B[/b]<br/>[list][*]x[/list][url=q]l[/url][img]z[/img]") == "A & B\n\n• xl"

def test_kde(desk, monkeypatch):
    """Plasma: a desktop-specific list wins, and xdg-mime answers from a stale cache."""
    cfg = desk / "h/cfg"; monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    (cfg / "kde-mimeapps.list").write_text(f"[Default Applications]\n{N.MIME}=jackify.desktop;\ntext/plain=kate.desktop\n")
    main = cfg / "mimeapps.list"; main.write_text(main.read_text() + "\n[Removed Associations]\ntext/x-c=foo.desktop\n")
    monkeypatch.setattr(N, "_xdg", lambda env, *a: "jackify.desktop" if a[0] == "query" else "")
    nx = Nexus(desk); assert N.handler() == "jackify.desktop" and N.app_name("jackify.desktop") == "J"
    N.register(nx, "/x/C.AppImage"); assert N.handler() == N.ENTRY and nx.prev_handler == "jackify.desktop"
    k = (cfg / "kde-mimeapps.list").read_text(); assert f"{N.MIME}=containment-nxm.desktop;jackify.desktop;" in k and "text/plain=kate.desktop" in k
    assert "text/x-c=foo.desktop" in main.read_text() and "[Added Associations]" in main.read_text()
    N.unregister(nx); assert N.handler() == "jackify.desktop" and "containment" not in (cfg / "kde-mimeapps.list").read_text()
    assert not (N._apps() / N.ENTRY).exists()

@pytest.mark.parametrize("cdn,uri,want", [("plain", "x.zip", "Some File (502)-502.zip"), ("bare", "Bench Final-112-1-5-17.zip", "Bench Final-112-1-5-17.zip"),
                                          ("bare", "", "Bench Final.zip"), ("disp", "", "Better Bench-112-1-5.zip")])
def test_download_names(fake, cdn, uri, want):
    fake.cdn = cdn; fake.nx.sign_in("good-key"); f = fake.nx.file(112, 502); f.filename = uri
    p = fake.nx.download(f, fake.dir); assert p.name == want and p.read_bytes() == LUA2 and not list(fake.dir.glob("*.part"))

def test_download_not_archive(fake):
    fake.cdn = "bare"; fake.nx.sign_in("good-key"); f = fake.nx.file(112, 502); fake.f(502)["_blob"] = b"<html>oops</html>"; f.filename = ""
    with pytest.raises(Problem, match="doesn't recognise"): fake.nx.download(f, fake.dir)
    assert not list(fake.dir.glob("*.part"))

def test_newer_minute_precision():
    fs = [F(3, "Mod", "1.2", 1761518850), F(2, "Mod", "1.1", 1761000030, "OLD_VERSION")]
    assert newer(fs, 0, 1761000000, "Mod", "1.1").id == 3 and newer(fs, 0, 1761518820, "Mod", "1.2") is None
    assert newer([F(3, "Mod", "1.2", 30), F(2, "Mod", "1.1", 20, "OLD_VERSION")], 0, 20, "", "").id == 3


def test_ue4ss_requirement_any_link():
    from containment.nexus import is_ue4ss
    assert is_ue4ss({"modId": "35", "modName": "Abiotic Factor UE4SS"})
    assert is_ue4ss({"modId": "", "modName": "UE4SS", "url": "https://github.com/UE4SS-RE/RE-UE4SS/releases",
                     "externalRequirement": True})
    assert is_ue4ss({"modId": "0", "modName": "RE-UE4SS (experimental)", "url": ""})
    assert not is_ue4ss({"modId": "12", "modName": "Better Backpacks", "url": "https://www.nexusmods.com/abioticfactor/mods/12"})


def test_same_mod_spots_unlinked_copy():
    from types import SimpleNamespace as N
    from containment.browse import same_mod
    mods = [N(name="Ammo Farming", nexus_id="", kind="UE4SS"), N(name="Better Backpacks", nexus_id="62", kind="Pak")]
    assert same_mod("Ammo Farming - Grayson Rebalance", mods).name == "Ammo Farming"
    assert same_mod("Better Backpacks (for 1.5)", mods) is None  # already linked
    assert same_mod("Ammo Counter", mods) is None


def test_guess_file_and_only_match(fake):
    from types import SimpleNamespace as NS
    from containment.browse import guess_file, only_match
    fs = fake.nx.files(112)
    mod = lambda **k: NS(**{"name": "Better Workbench", "file_name": "", "version": "", "added": 0, "nexus_id": "", "kind": "UE4SS", **k})
    assert guess_file(mod(version="1.4"), fs).id == 501          # outdated copy keeps its update
    assert guess_file(mod(added=1762000000), fs).id == 501       # added before 1.5 came out
    assert guess_file(mod(), fs).id == 502                       # nothing to go on: newest main file
    assert only_match(mod(), fake.nx.search("Better Workbench")[0])["modId"] == 112
    assert only_match(mod(name="Filler mod"), fake.nx.search("Filler mod")[0]) is None  # many fit: no guess


def test_auto_link(env, fake, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtW = pytest.importorskip("PySide6.QtWidgets")
    app = QtW.QApplication.instance() or QtW.QApplication([])
    from containment.core import Mod
    from containment.ui import Window
    env.m.mods.append(Mod(id="bw", name="Better Workbench", version="1.4", kind="UE4SS", source="the game folder"))
    env.m.mods.append(Mod(id="zz", name="Something Else Entirely", kind="UE4SS", source="the game folder"))
    w = Window(env.m); fake.nx.sign_in("good-key"); w.nx = fake.nx
    w.check_updates(False)
    for _ in range(60):
        app.processEvents(); time.sleep(0.05)
        if env.m.mods[0].update: break
    bw = env.m.mods[0]
    assert (bw.nexus_id, bw.file_id) == ("112", 501) and bw.update.get("id") == 502
    assert not env.m.mods[1].nexus_id and set(env.m.extra["link_tried"]) == {"bw", "zz"}
    searches = sum(c[0] == "gql" and "Search" in c[2]["query"] for c in fake.calls)
    w.auto_link(); app.processEvents()
    assert sum(c[0] == "gql" and "Search" in c[2]["query"] for c in fake.calls) == searches  # looked up once
    w.unlink(bw); assert not bw.nexus_id
    # Browse: opening the page of a mod you already have links it, and it can be undone
    w.browse.cache[112] = (fake.nx.info(112), fake.nx.files(112)); w.browse.sel = 112
    w.browse._detail(*w.browse.cache[112]); app.processEvents()
    assert bw.nexus_id == "112" and 112 in w.browse.linked
    texts = [b.text() for b in w.browse.scroll.widget().findChildren(QtW.QPushButton)]
    assert "Not the same mod" in texts
    w.close()
