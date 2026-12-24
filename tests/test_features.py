import json, os, time
from pathlib import Path
import pytest
from test_core import env, mkzip, snap, UE  # noqa: F401
from containment import backups as B, bisect as BI, configs as C, server as SV, share as SH, steam, sessions as SS
from containment.core import Manager, Origin
from containment.steam import Problem

def W(p, data="x"):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(data); return p

def three(env):
    a = env.m.add(mkzip(env.dl / "A.zip", {"A_P.pak": "a", "A_P.ucas": "a" * 9, "A_P.utoc": "a"}), Origin(10, 100, "Alpha", "Alpha", "1", 5))
    b = env.m.add(mkzip(env.dl / "B.zip", {"B/Scripts/main.lua": "b", "B/config.lua": "c"}), Origin(20, 200, "Bravo", "Bravo", "2", 6))
    c = env.m.add(mkzip(env.dl / "C.zip", {"C_P.pak": "c"}))
    return a, b, c

# ---- profiles
def test_profiles(env):
    a, b, c = three(env); m = env.m
    m.set_enabled(a, True); m.set_enabled(b, True)
    assert set(m.profiles["Default"]["mods"]) == {a.id, b.id}
    m.new_profile("Co-op", copy=False); assert m.switch_profile("Co-op") == [] and not any(x.enabled for x in m.mods)
    assert not (env.g / "Content/Paks/A_P.pak").exists()
    m.set_enabled(c, True); assert m.profiles["Co-op"]["mods"] == [c.id] and set(m.profiles["Default"]["mods"]) == {a.id, b.id}
    m.switch_profile("Default"); assert a.enabled and b.enabled and not c.enabled
    with pytest.raises(Problem): m.delete_profile("Default")
    m.rename_profile("Co-op", "Friends"); assert "Friends" in m.profiles
    m.remove(c); assert m.profiles["Friends"]["mods"] == []
    m2 = Manager(m.data, env.home); assert m2.profile == "Default" and "Friends" in m2.profiles

def test_profiles_while_paused(env):
    a, b, c = three(env); m = env.m; m.set_enabled(a, True); m.set_active(False)
    m.new_profile("P", copy=False); m.switch_profile("P"); m.set_enabled(c, True); assert not c.files
    m.set_active(True); assert (env.g / "Content/Paks/C_P.pak").exists() and not (env.g / "Content/Paks/A_P.pak").exists()

# ---- sharing
def test_share_roundtrip(env, tmp_path):
    a, b, c = three(env); m = env.m; m.set_enabled(a, True); m.set_enabled(b, True); m.set_enabled(c, True)
    data = SH.export(m, "Default"); SH.save(data, tmp_path / "list.json")
    assert "nexusmods.com/abioticfactor/mods/10" in SH.as_text(data) and "not from Nexus" in SH.as_text(data)
    m.remove(b)
    p = SH.plan(m, SH.load(tmp_path / "list.json"))
    assert [x.name for x in p.have] == ["Alpha", "C"] and [x["name"] for x in p.get] == ["Bravo"] and not p.manual
    name = SH.apply(m, p, "Friend's list"); m.switch_profile(name)
    assert a.enabled and c.enabled
    z = env.dl / "Bravo-20-2-6.zip"; mkzip(z, {"B/Scripts/main.lua": "b"})
    nb = m.add(z, Origin(20, 200, "Bravo", "Bravo", "2", 6))
    assert nb.enabled and nb.id in m.profiles[name]["mods"] and not m.profiles[name]["wanted"]
    (tmp_path / "bad.json").write_text('{"x":1}')
    with pytest.raises(Problem): SH.load(tmp_path / "bad.json")

# ---- server
def server(tmp_path, ue=False):
    r = tmp_path / "srv/AbioticFactor"; W(r / "Binaries/Win64/AbioticFactorServer-Win64-Shipping.exe"); (r / "Content/Paks").mkdir(parents=True)
    W(r / "Content/Paks/pakchunk0-Windows.pak", "GAME")
    if ue:
        W(r / "Binaries/Win64/version.dll"); W(r / "Binaries/Win64/ue4ss/UE4SS.dll")
    return r

def test_server_sync(env, tmp_path):
    a, b, c = three(env); m = env.m; m.set_enabled(a, True); m.set_enabled(b, True)
    r = server(tmp_path); s = SV.add_server(m, tmp_path / "srv")
    assert Path(s["path"]) == r
    res = SV.sync(m, s)
    assert (r / "Content/Paks/A_P.pak").exists() and res.copied == 3 and any("Needs UE4SS" in n for n in res.notes)
    W(r / "Binaries/Win64/version.dll"); W(r / "Binaries/Win64/ue4ss/UE4SS.dll")
    res = SV.sync(m, s); assert (r / "Binaries/Win64/ue4ss/Mods/B/Scripts/main.lua").exists() and not res.notes
    assert (r / "Binaries/Win64/ue4ss/Mods/B/enabled.txt").exists()
    assert SV.sync(m, s).copied == 0                   # nothing changed
    s["skip"] = [a.id]; res = SV.sync(m, s); assert res.removed == 3 and not (r / "Content/Paks/A_P.pak").exists()
    m.set_enabled(b, False); SV.sync(m, s); assert not (r / "Binaries/Win64/ue4ss/Mods/B").exists()
    assert (r / "Content/Paks/pakchunk0-Windows.pak").read_text() == "GAME"
    SV.remove_server(m, s, clean=True); assert SV.servers(m) == []
    with pytest.raises(Problem): SV.add_server(m, tmp_path)

def test_server_sync_leaves_out_client_mods(env, tmp_path):
    a, b, c = three(env); m = env.m; m.set_enabled(a, True); m.set_enabled(c, True)
    r = server(tmp_path); s = SV.add_server(m, r)
    a.side_auto = "client"                                    # its Nexus page says players' PCs only
    items = {i.mod_id: i for i in SV.plan(m, s)}
    assert not items[a.id].send and items[a.id].side == "client" and items[c.id].send
    SV.sync(m, s); assert not (r / "Content/Paks/A_P.pak").exists()
    s["force"] = [a.id]; SV.sync(m, s); assert (r / "Content/Paks/A_P.pak").exists()   # ticked on anyway
    s["force"] = []; a.side = "both"; assert {i.mod_id: i for i in SV.plan(m, s)}[a.id].send  # user override

def test_server_wont_overwrite(env, tmp_path):
    a, b, c = three(env); env.m.set_enabled(a, True); r = server(tmp_path); W(r / "Content/Paks/A_P.pak", "theirs")
    s = SV.add_server(env.m, r); res = SV.sync(env.m, s)
    assert (r / "Content/Paks/A_P.pak").read_text() == "theirs" and any("left alone" in n for n in res.notes)
    assert list(res.clashes) == [a.id]
    res = SV.sync(env.m, s, take_over=[a.id])                    # the user chose to replace them
    assert (r / "Content/Paks/A_P.pak").read_text() != "theirs" and not res.clashes


def test_server_keeps_folders_it_didnt_make(env, tmp_path):
    a, b, c = three(env); m = env.m; m.set_enabled(b, True)
    r = server(tmp_path); W(r / "Binaries/Win64/version.dll"); W(r / "Binaries/Win64/ue4ss/UE4SS.dll")
    W(r / "Binaries/Win64/ue4ss/Mods/B/Scripts/main.lua", "hand-installed, different")
    W(r / "Binaries/Win64/ue4ss/Mods/B/notes.txt", "mine")
    s = SV.add_server(m, r); res = SV.sync(m, s)
    assert b.id in res.clashes
    m.set_enabled(b, False); SV.sync(m, s)                      # unticking must not wipe the hand-installed folder
    assert (r / "Binaries/Win64/ue4ss/Mods/B/notes.txt").exists()
    s["made_dirs"] = None; del s["made_dirs"]                    # a server synced by an older version…
    s["dirs"] = {b.id: ["Binaries/Win64/ue4ss/Mods/B"]}; s["files"] = {}
    m.set_enabled(b, False); SV.sync(m, s)
    assert (r / "Binaries/Win64/ue4ss/Mods/B/notes.txt").exists()  # …still keeps it


def test_server_adopts_identical_files(env, tmp_path):
    a, b, c = three(env); m = env.m; m.set_enabled(a, True)
    r = server(tmp_path)
    for f in (m.library / a.id / "files").rglob("*.pak"):
        W(r / "Content/Paks" / f.name, f.read_text())          # the same file, copied by hand earlier
    s = SV.add_server(m, r); res = SV.sync(m, s)
    assert not res.clashes and any(f.endswith(".pak") for f in s["files"][a.id])

# ---- game build
def test_game_build(env):
    acf = env.g.parents[2] / "appmanifest_427410.acf"
    acf.write_text('"AppState"\n{\n"appid" "427410"\n"installdir" "AbioticFactor"\n"buildid" "1234"\n"LastUpdated" "1766000000"\n}')
    assert steam.game_build(env.g) == ("1234", 1766000000)

# ---- backups
def saves(env):
    return env.g.parents[2] / "compatdata/427410/pfx/drive_c/users/steamuser/AppData/Local/AbioticFactor/Saved/SaveGames"

def test_backups(env):
    a, b, c = three(env); m = env.m; sv = saves(env)
    W(sv / "765/Worlds/Cascade/WorldSave.sav", "v1"); W(sv / "765/Backups/old.sav", "game's own")
    assert B.backup_if_changed(m)["worlds"] == ["Cascade"] and B.backup_if_changed(m) is None
    m.set_enabled(a, True); bk = B.backup_if_changed(m); assert bk and "Alpha" in bk["mods"]
    assert not list(Path(bk["path"]).rglob("old.sav"))
    W(sv / "765/Worlds/Cascade/WorldSave.sav", "ruined"); W(sv / "765/Worlds/New/x.sav")
    B.restore(m, bk)
    assert (sv / "765/Worlds/Cascade/WorldSave.sav").read_text() == "v1" and not (sv / "765/Worlds/New").exists()
    assert (sv / "765/Backups/old.sav").read_text() == "game's own"
    assert B.listing(m)[0]["reason"].startswith("Before restoring")
    for i in range(20): B.backup(m, "x")
    assert len(B.listing(m)) == B.KEEP

# ---- crash finder
def test_bisect(env):
    mods = [env.m.add(mkzip(env.dl / f"M{i}.zip", {f"M{i}_P.pak": str(i)})) for i in range(6)]
    for x in mods: env.m.set_enabled(x, True)
    prof = list(env.m.profiles["Default"]["mods"])
    culprit = mods[4].id
    b = BI.start(env.m)
    while "done" not in b:
        on = {x.id for x in env.m.mods if x.enabled}
        b = BI.answer(env.m, culprit in on)
    assert b["done"] == culprit and env.m.profiles["Default"]["mods"] == prof
    BI.finish(env.m, True)
    assert not mods[4].enabled and all(x.enabled for x in mods if x is not mods[4]) and culprit not in env.m.profiles["Default"]["mods"]
    with pytest.raises(Problem): BI.answer(env.m, True)

def test_bisect_pair(env):
    mods = [env.m.add(mkzip(env.dl / f"M{i}.zip", {f"M{i}_P.pak": str(i)})) for i in range(4)]
    for x in mods: env.m.set_enabled(x, True)
    pair = {mods[0].id, mods[3].id}                   # crashes only when both are on
    b = BI.start(env.m)
    while "done" not in b:
        b = BI.answer(env.m, pair <= {x.id for x in env.m.mods if x.enabled})
    assert b["done"] in pair
    BI.finish(env.m, False); assert all(x.enabled for x in mods)

def test_session_build_suspect(env, monkeypatch):
    import test_sessions as T
    acf = env.g.parents[2] / "appmanifest_427410.acf"
    acf.write_text('"AppState"\n{\n"installdir" "AbioticFactor"\n"buildid" "1"\n}')
    tr = SS.Tracker(env.m); T.play(env, tr, monkeypatch, "LogExit: Exiting.\n")
    acf.write_text('"AppState"\n{\n"installdir" "AbioticFactor"\n"buildid" "2"\n}')
    s = T.play(env, tr, monkeypatch, "=== Critical error: ===\n")
    assert any("Abiotic Factor was updated" in x for x in s.suspects)

# ---- configs
INI = "; Graphics\n[/Script/Engine.GameUserSettings]\nbUseVSync=False\nFrameRateLimit = 144.000000\nName=\"Will\"\n\n[Other]\n+Paths=a\n+Paths=b\n"
def test_ini():
    i = C.Ini.parse(INI); e = {x.key: x for x in i.entries}
    assert e["bUseVSync"].kind == "bool" and e["FrameRateLimit"].kind == "float" and e["Name"].kind == "text"
    assert e["bUseVSync"].comment == "" and len([x for x in i.entries if x.key == "+Paths"]) == 2
    i.set(e["FrameRateLimit"], "60.000000"); i.set(e["bUseVSync"], "True")
    assert i.text() == INI.replace("144.000000", "60.000000").replace("False", "True")
    crlf = C.Ini.parse(INI.replace("\n", "\r\n")); assert crlf.text() == INI.replace("\n", "\r\n")
    with pytest.raises(Problem): i.set(e["Name"], "a\nb")

def test_find_and_write(env, monkeypatch):
    a, b, c = three(env); env.m.add(mkzip(env.dl / "U.zip", UE)); env.m.set_enabled(b, True)
    sv = saves(env); W(sv.parent / "Config/Windows/GameUserSettings.ini", INI); W(sv / "765/Worlds/Cascade/SandboxSettings.ini", "[SandboxSettings]\nLootRespawn=1\n")
    W(sv.parent / "Logs/AbioticFactor.log", "x")
    found = C.find(env.m); groups = {f.group for f in found}
    assert {"Game settings", "World settings", "UE4SS", "Mod: Bravo"} <= groups
    cfg = next(f for f in found if f.label == "config.lua"); main = next(f for f in found if f.label.endswith("main.lua"))
    assert main.script and not cfg.script
    gus = next(f for f in found if f.label == "GameUserSettings.ini")
    monkeypatch.setattr(C, "game_running", lambda: True)
    with pytest.raises(Problem): C.write(gus, "x")
    monkeypatch.setattr(C, "game_running", lambda: False)
    C.write(gus, INI.replace("False", "True")); assert "True" in gus.path.read_text()
    assert C.undo(gus) and gus.path.read_text() == INI
    js = W(env.g / "Binaries/Win64/ue4ss/Mods/B/settings.json", '{"a":1}')
    jf = next(f for f in C.find(env.m) if f.path == js)
    with pytest.raises(Problem): C.write(jf, "{bad")
    C.write(cfg, "return {fast=true}")
    env.m.set_enabled(b, False); env.m.set_enabled(b, True)
    assert (env.g / "Binaries/Win64/ue4ss/Mods/B/config.lua").read_text() == "return {fast=true}"

def test_profile_mod_configs(env):
    from containment import profiles as P
    a, b, c = three(env); m = env.m; m.set_enabled(b, True)
    cfg = env.g / "Binaries/Win64/ue4ss/Mods/B/config.lua"
    cfg.write_text("solo settings")
    m.new_profile("Co-op"); P.switch(m, "Co-op")
    assert b.enabled and cfg.read_text() == "solo settings"        # copied profile starts with the same settings
    cfg.write_text("coop settings")
    P.switch(m, "Default"); assert cfg.read_text() == "solo settings"
    P.switch(m, "Co-op"); assert cfg.read_text() == "coop settings"
    m.new_profile("Fresh", copy=False); P.switch(m, "Fresh"); assert not cfg.exists()
    m.set_enabled(b, True); assert cfg.read_text() == "c"         # a fresh profile gets the mod's own defaults
    m.rename_profile("Co-op", "Friends"); P.switch(m, "Friends"); assert cfg.read_text() == "coop settings"
    m.delete_profile("Fresh"); assert not any((m.library / b.id / "overlays").glob("fresh"))

def test_profile_update_keeps_configs(env):
    from containment import profiles as P
    a, b, c = three(env); m = env.m; m.set_enabled(b, True)
    cfg = env.g / "Binaries/Win64/ue4ss/Mods/B/config.lua"; cfg.write_text("mine")
    m.new_profile("Two"); P.switch(m, "Two"); cfg.write_text("two")
    z = env.dl / "B2.zip"; mkzip(z, {"B/Scripts/main.lua": "b2", "B/config.lua": "c"})
    m.add(z, Origin(20, 201, "Bravo", "Bravo", "3", 9))
    assert cfg.read_text() == "two" and (env.g / "Binaries/Win64/ue4ss/Mods/B/Scripts/main.lua").read_text() == "b2"
    P.switch(m, "Default"); assert cfg.read_text() == "mine"

def test_profile_own_ini_and_saves(env):
    from containment import profiles as P
    three(env); m = env.m; sv = saves(env); ini = sv.parent / "Config/Windows/GameUserSettings.ini"
    W(ini, "shared"); W(sv / "765/Worlds/Main/w.sav", "main world")
    m.new_profile("Modded", copy=False); P.set_options(m, "Modded", True, True)
    P.switch(m, "Modded")
    assert ini.read_text() == "shared" and (sv / "765/Worlds/Main/w.sav").exists()   # starts from what's there
    ini.write_text("modded gfx"); (sv / "765/Worlds/Main/w.sav").write_text("modded world"); W(sv / "765/Worlds/Chaos/x.sav")
    P.switch(m, "Default")
    assert ini.read_text() == "shared" and (sv / "765/Worlds/Main/w.sav").read_text() == "main world"
    assert not (sv / "765/Worlds/Chaos").exists()
    P.switch(m, "Modded"); assert ini.read_text() == "modded gfx" and (sv / "765/Worlds/Chaos/x.sav").exists()
    assert any("Before switching" in b["reason"] for b in B.listing(m))


def test_server_check_versions(env, tmp_path):
    a, b, c = three(env); m = env.m; m.set_enabled(a, True); m.set_enabled(c, True)
    r = server(tmp_path); s = SV.add_server(m, r)
    states, extra = SV.check(m, s)
    assert states[a.id] == "missing" and extra == []
    SV.sync(m, s)
    assert SV.check(m, s)[0][a.id] == "same"
    W(r / "Content/Paks/A_P.pak", "an older build")                      # changed on the server
    assert SV.check(m, s)[0][a.id] == "different"
    W(r / "Content/Paks/~mods/0001_HandMade_P.pak", "x")                  # put there by hand
    W(r / "Binaries/Win64/ue4ss/Mods/SomeLuaMod/Scripts/main.lua", "x")
    W(r / "Binaries/Win64/ue4ss/Mods/Keybinds/Scripts/main.lua", "x")     # part of UE4SS itself
    assert SV.check(m, s)[1] == ["Hand Made", "Some Lua Mod"]
