import json, os, shutil, subprocess, sys, threading, zipfile, hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parents[1]))
from containment import core, steam
from containment.core import Manager, parse_name
from containment.steam import Problem

GUID = "76561198000000001"; UID = str(int(GUID) - 76561197960265728)
LOCAL = '''"UserLocalConfigStore"
{
\t"Software"
\t{
\t\t"Valve"
\t\t{
\t\t\t"Steam"
\t\t\t{
\t\t\t\t"apps"
\t\t\t\t{
\t\t\t\t\t"570"
\t\t\t\t\t{
\t\t\t\t\t\t"LaunchOptions"\t\t"-novid \\"x y\\""
\t\t\t\t\t}
\t\t\t\t\t"427410"
\t\t\t\t\t{
\t\t\t\t\t\t"LastPlayed"\t\t"1"
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
\t"friends"
\t{
\t\t"n"\t\t"a{b}"
\t}
}
'''

def mkzip(p, files):
    with zipfile.ZipFile(p, "w") as z:
        for k, v in files.items(): z.writestr(k, v)
    return p

UE = {"dwmapi.dll": "loader", "ue4ss/UE4SS.dll": "core1", "ue4ss/UE4SS-settings.ini": "s1",
      "ue4ss/Mods/mods.txt": "default", "ue4ss/Mods/Keybinds/Scripts/main.lua": "k",
      "ue4ss/Mods/shared/UEHelpers/UEHelpers.lua": "h"}

@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"; st = home / ".local/share/Steam"; lib = tmp_path / "var mnt/SteamLibrary"
    g = lib / "steamapps/common/AbioticFactor/AbioticFactor"
    (g / "Binaries/Win64").mkdir(parents=True); (g / "Content/Paks").mkdir(parents=True)
    (g / "Binaries/Win64" / steam.EXE).write_text("x")
    (g / "Content/Paks/pakchunk0-Windows.pak").write_text("GAME")
    (lib / "steamapps/appmanifest_427410.acf").write_text('"AppState"\n{\n"appid" "427410"\n"installdir" "AbioticFactor"\n}')
    (st / "steamapps").mkdir(parents=True); (st / "config").mkdir()
    (st / "steamapps/libraryfolders.vdf").write_text(f'"libraryfolders"\n{{\n"0"\n{{\n"path" "{st}"\n}}\n"1"\n{{\n"path" "{lib}"\n}}\n}}')
    (st / "config/loginusers.vdf").write_text(f'"users"\n{{\n"{GUID}"\n{{\n"MostRecent" "1"\n}}\n}}')
    cfg = st / f"userdata/{UID}/config"; cfg.mkdir(parents=True); (cfg / "localconfig.vdf").write_text(LOCAL)
    monkeypatch.setattr(steam, "steam_running", lambda: False)
    class E: pass
    e = E(); e.home, e.g, e.tmp, e.cfg = home, g, tmp_path, cfg / "localconfig.vdf"
    e.m = Manager(tmp_path / "data", home); e.dl = tmp_path / "dl"; e.dl.mkdir()
    return e

def snap(g): return {str(p.relative_to(g)): p.read_bytes() for p in g.rglob("*") if p.is_file()}

def test_detect(env): assert env.m.game == env.g
def test_names():
    assert parse_name("Abiotic_Loader_V0_3_1-236-0-3-1-1781109815") == ("Abiotic Loader", "236", "0.3.1")
    assert parse_name("Cool Mod v1.2") == ("Cool Mod", "", "1.2")
    assert parse_name("Mod 2") == ("Mod 2", "", "")

@pytest.mark.parametrize("layout", ["{f}", "Better Bench/{f}", "AbioticFactor/Binaries/Win64/ue4ss/Mods/BetterBench/{f}"])
def test_lua_layouts(env, layout):
    z = mkzip(env.dl / "BetterBench-12-1-0-1700000000.zip", {layout.format(f="Scripts/main.lua"): "a", layout.format(f="config.lua"): "c"})
    before = snap(env.g); m = env.m.add(z); assert m.kind == "UE4SS"
    env.m.set_enabled(m, True)
    d = list((env.g / "Binaries/Win64/ue4ss/Mods").iterdir()); assert len(d) == 1
    assert (d[0] / "Scripts/main.lua").read_text() == "a" and (d[0] / "enabled.txt").exists() and (d[0] / "config.lua").exists()
    env.m.set_enabled(m, False); assert snap(env.g) == before

def test_paks_and_logic(env):
    z = mkzip(env.dl / "p.zip", {"x/A_P.pak": "1", "x/A_P.ucas": "2", "x/A_P.utoc": "3", "LogicMods/L.pak": "4", "readme.txt": "r"})
    before = snap(env.g); m = env.m.add(z); env.m.set_enabled(m, True)
    P = env.g / "Content/Paks"
    assert all((P / n).exists() for n in ("A_P.pak", "A_P.ucas", "A_P.utoc", "LogicMods/L.pak")) and not (P / "readme.txt").exists()
    env.m.set_enabled(m, False); assert snap(env.g) == before; assert not (P / "LogicMods").exists()

def test_never_overwrites_game(env):
    m = env.m.add(mkzip(env.dl / "evil.zip", {"pakchunk0-windows.pak": "BAD", "new_P.pak": "n"})); before = snap(env.g)
    with pytest.raises(Problem, match="didn't put it there"): env.m.set_enabled(m, True)
    assert snap(env.g) == before and not m.enabled and not m.files

def test_conflict_between_mods(env):
    a = env.m.add(mkzip(env.dl / "a.zip", {"X_P.pak": "1"})); b = env.m.add(mkzip(env.dl / "b.zip", {"x_p.pak": "2"}))
    env.m.set_enabled(a, True)
    with pytest.raises(Problem, match="“a”"): env.m.set_enabled(b, True)

def test_edits_survive(env):
    z = mkzip(env.dl / "Cfg.zip", {"Cfg/Scripts/main.lua": "v1", "Cfg/settings.json": "default"})
    m = env.m.add(z); env.m.set_enabled(m, True); d = env.g / "Binaries/Win64/ue4ss/Mods/Cfg"
    (d / "settings.json").write_text("mine"); (d / "save.dat").write_text("s"); (d / "Scripts/main.lua").write_text("hack")
    env.m.set_enabled(m, False); assert not d.exists()
    env.m.set_enabled(m, True); assert (d / "settings.json").read_text() == "mine" and (d / "save.dat").exists()
    mkzip(z, {"Cfg/Scripts/main.lua": "v2", "Cfg/settings.json": "default"})
    m2 = env.m.add(z); assert m2.enabled and len(env.m.mods) == 1
    assert (d / "settings.json").read_text() == "mine" and (d / "Scripts/main.lua").read_text() == "v2"

def test_variants(env):
    with pytest.raises(Problem, match="more than one version"):
        env.m.add(mkzip(env.dl / "v.zip", {"Red/S_P.pak": "r", "Blue/S_P.pak": "b"}))
    with pytest.raises(Problem, match="several versions"):
        env.m.add(mkzip(env.dl / "w.zip", {"A/Foo/Scripts/main.lua": "r", "B/Foo/Scripts/main.lua": "b"}))
    assert env.m.mods == [] and list(env.m.library.iterdir()) == []

def test_bad_input(env):
    (env.dl / "bad.zip").write_text("nope")
    for f in ("bad.zip",):
        with pytest.raises(Problem, match="Couldn't open"): env.m.add(env.dl / f)
    with pytest.raises(Problem, match="No UE4SS or pak"): env.m.add(mkzip(env.dl / "t.zip", {"a.txt": "x"}))

def test_traversal_and_links(env):
    z = env.dl / "t.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("../../../../escape_P.pak", "x"); f.writestr("ok_P.pak", "x")
        i = zipfile.ZipInfo("link_P.pak"); i.external_attr = 0o120777 << 16; i.create_system = 3; f.writestr(i, "/etc/passwd")
    try: m = env.m.add(z)
    except Problem: m = None
    assert not [p for p in env.tmp.rglob("escape_P.pak") if env.m.library not in p.parents]
    assert not [p for p in env.tmp.rglob("*") if p.is_symlink()]

def test_folder_and_7z(env):
    d = env.dl / "FolderMod"; (d / "Scripts").mkdir(parents=True); (d / "Scripts/main.lua").write_text("f")
    m = env.m.add(d); env.m.set_enabled(m, True); assert (env.g / "Binaries/Win64/ue4ss/Mods/FolderMod/Scripts/main.lua").exists()
    subprocess.run([os.environ["CONTAINMENT_7ZZ"], "a", str(env.dl / "Seven.7z"), "./Scripts"], cwd=d, check=True, capture_output=True)
    assert env.m.add(env.dl / "Seven.7z").kind == "UE4SS"
    with pytest.raises(Problem): env.m.add(env.tmp)

def test_ue4ss_cycle(env):
    before = snap(env.g); W = env.g / "Binaries/Win64"
    assert env.m.add(mkzip(env.dl / "UE4SS-35-1-25-0-1762300000.zip", UE)) is None
    assert env.m.ue4ss_installed() and env.m.ue4ss_version == "1.25.0"
    (W / "ue4ss/Mods/mods.txt").write_text("mine"); (W / "ue4ss/UE4SS-settings.ini").write_text("tweaked")
    env.m.add(mkzip(env.dl / "UE4SS-35-1-26-0-1762300001.zip", {**UE, "ue4ss/UE4SS.dll": "core2"}))
    assert (W / "ue4ss/UE4SS.dll").read_text() == "core2" and (W / "ue4ss/Mods/mods.txt").read_text() == "mine"
    assert (W / "ue4ss/UE4SS-settings.ini.bak").read_text() == "tweaked"
    m = env.m.add(mkzip(env.dl / "L.zip", {"L/Scripts/main.lua": "a"})); env.m.set_enabled(m, True)
    (W / "ue4ss/Mods/Hand").mkdir(); (W / "ue4ss/Mods/Hand/x").write_text("x")
    assert env.m.unmanaged() == ["Binaries/Win64/ue4ss/Mods/Hand"]
    kept = env.m.remove_ue4ss(); assert (kept / "Mods/Hand/x").exists() and snap(env.g) == before and not m.enabled

def test_master_switch(env):
    vanilla = snap(env.g); env.m.add(mkzip(env.dl / "U.zip", UE)); W = env.g / "Binaries/Win64"
    a = env.m.add(mkzip(env.dl / "a.zip", {"A_P.pak": "1"})); b = env.m.add(mkzip(env.dl / "b.zip", {"B/Scripts/main.lua": "1"}))
    c = env.m.add(mkzip(env.dl / "c.zip", {"C_P.pak": "1"}))
    env.m.set_enabled(a, True); env.m.set_enabled(b, True); full = snap(env.g)
    env.m.set_active(False); assert not (W / "dwmapi.dll").exists() and not (env.g / "Content/Paks/A_P.pak").exists()
    env.m.set_enabled(c, True); assert not c.files and env.m.ue4ss_installed()
    env.m.set_enabled(c, False)
    m2 = Manager(env.m.data, env.home); assert not m2.active
    m2.set_active(True); assert snap(env.g) == full

def test_repair(env):
    m = env.m.add(mkzip(env.dl / "a.zip", {"A_P.pak": "1"})); env.m.set_enabled(m, True)
    (env.g / "Content/Paks/A_P.pak").unlink(); assert env.m.missing(m); env.m.repair(m); assert not env.m.missing(m)

def test_case_mismatch(env):
    (env.g / "Binaries/Win64/UE4SS/mods").mkdir(parents=True)
    m = env.m.add(mkzip(env.dl / "L.zip", {"L/scripts/Main.lua": "a"})); env.m.set_enabled(m, True)
    assert (env.g / "Binaries/Win64/UE4SS/mods/L/scripts/Main.lua").exists() and not (env.g / "Binaries/Win64/ue4ss").exists()
    env.m.set_enabled(m, False)

def test_running_blocks(env, monkeypatch):
    m = env.m.add(mkzip(env.dl / "a.zip", {"A_P.pak": "1"})); monkeypatch.setattr(core, "game_running", lambda: True)
    with pytest.raises(Problem, match="running"): env.m.set_enabled(m, True)

def test_download(env, monkeypatch):
    blob = mkzip(env.dl / "u.zip", UE).read_bytes(); srv = mkzip(env.dl / "s.zip", {"version.dll": "v"}).read_bytes()
    class H(BaseHTTPRequestHandler):
        def log_message(s, *a): pass
        def do_GET(s):
            b = f"http://127.0.0.1:{s.server.server_port}"
            body = {"/u": blob, "/s": srv}.get(s.path) or json.dumps({"tag_name": "1.25.0", "assets": [
                {"name": "version.dll.zip", "size": len(srv), "browser_download_url": b + "/s"},
                {"name": "UE4SS.zip", "size": len(blob), "browser_download_url": b + "/u", "digest": "sha256:" + s.server.dg}]}).encode()
            s.send_response(200); s.send_header("Content-Length", str(len(body))); s.end_headers(); s.wfile.write(body)
    h = HTTPServer(("127.0.0.1", 0), H); h.dg = hashlib.sha256(blob).hexdigest(); threading.Thread(target=h.serve_forever, daemon=True).start()
    monkeypatch.setenv("no_proxy", "127.0.0.1"); monkeypatch.setattr(core, "UE4SS_API", f"http://127.0.0.1:{h.server_port}/api")
    env.m.download_ue4ss(env.m.latest_ue4ss()); assert env.m.ue4ss_installed() and env.m.ue4ss_version == "1.25.0"
    h.dg = "0" * 64
    with pytest.raises(Problem, match="damaged"): env.m.download_ue4ss(env.m.latest_ue4ss())

@pytest.mark.parametrize("a,b", [
    ("", 'WINEDLLOVERRIDES="dwmapi=n,b" %command%'),
    ("gamemoderun %command% -dx11", 'WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun %command% -dx11'),
    ("-dx11", 'WINEDLLOVERRIDES="dwmapi=n,b" %command% -dx11'),
    ('WINEDLLOVERRIDES="version=n,b" %command%', 'WINEDLLOVERRIDES="version=n,b;dwmapi=n,b" %command%'),
    ("WINEDLLOVERRIDES=dwmapi=b mangohud %command%", 'WINEDLLOVERRIDES="dwmapi=n,b" mangohud %command%'),
    ('WINEDLLOVERRIDES="dwmapi.dll,version=n,b" %command%', 'WINEDLLOVERRIDES="dwmapi.dll,version=n,b" %command%')])
def test_merge(a, b): assert steam.with_override(a) == b and steam.with_override(b) == b

def test_launch_write(env):
    assert steam.read_launch_options(env.home).value == ""
    steam.set_launch_override(env.home); t = env.cfg.read_text()
    assert steam.read_launch_options(env.home).ok and '"-novid \\"x y\\""' in t
    added = [l for l in t.splitlines() if l not in LOCAL.splitlines()]; assert len(added) == 1 and len(t.splitlines()) == len(LOCAL.splitlines()) + 1
    bak = list(env.cfg.parent.glob("*containment-2*")); assert len(bak) == 1 and bak[0].read_text() == LOCAL

def test_launch_write_no_section(env):
    env.cfg.write_text('"UserLocalConfigStore"\n{\n\t"a"\t\t"b"\n}\n'); steam.set_launch_override(env.home)
    assert steam.read_launch_options(env.home).ok and '"a"\t\t"b"' in env.cfg.read_text()
def test_launch_refuses_when_steam_open(env, monkeypatch):
    monkeypatch.setattr(steam, "steam_running", lambda: True)
    with pytest.raises(Problem): steam.set_launch_override(env.home)
    assert env.cfg.read_text() == LOCAL

def test_failed_update_restores(env):
    z = mkzip(env.dl / "U.zip", {"U/Scripts/main.lua": "v1"}); m = env.m.add(z); env.m.set_enabled(m, True)
    d = env.g / "Binaries/Win64/ue4ss/Mods/U"; (d / "Scripts/main.lua").write_text("edited")
    mkzip(z, {"U/Scripts/main.lua": "v2", "pakchunk0-Windows.pak": "clash"})
    with pytest.raises(Problem): env.m.add(z)
    assert (d / "Scripts/main.lua").read_text() == "edited" and env.m.mods[0].enabled and env.m.mods[0].files

def test_new_nexus_names():
    s = "Better Backpacks (up to 42 slots) 62 1.8 2026-10-26T22-47Z hpm10dE6p"
    assert parse_name(s) == ("Better Backpacks (up to 42 slots)", "62", "1.8")
    from containment.core import upload_time
    assert upload_time(s) == 1793054820 and upload_time("Mod-1-2-1761000000") == 1761000000
    assert parse_name("Better Backpacks (up to 42 slots) 62 1.8 2026-10-26T22-47Z hpm10dE6p (1)")[1] == "62"

def test_launch_options_cached(env, monkeypatch):
    calls = []; real = steam.vdf_parse
    monkeypatch.setattr(steam, "vdf_parse", lambda s: (calls.append("UserLocalConfigStore" in s), real(s))[1])
    for _ in range(5): steam.read_launch_options(env.home)
    assert sum(calls) == 1
    steam.set_launch_override(env.home); assert steam.read_launch_options(env.home).ok

def test_remove_ue4ss_while_paused(env):
    env.m.add(mkzip(env.dl / "U.zip", UE)); m = env.m.add(mkzip(env.dl / "L.zip", {"L/Scripts/main.lua": "a"}))
    env.m.set_active(False); env.m.set_enabled(m, True); env.m.remove_ue4ss(); assert not m.enabled
    env.m.set_active(True); assert not (env.g / "Binaries/Win64/ue4ss").exists()
