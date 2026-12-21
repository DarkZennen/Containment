import os, time
from pathlib import Path
from test_core import env, mkzip, snap, UE  # noqa: F401
from containment import scan as S

def W(p, data="x"):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(data) if isinstance(data, str) else p.write_bytes(data); return p

def setup(env, log=True):
    g = env.g; P = g / "Content/Paks"; M = g / "Binaries/Win64/ue4ss/Mods"
    env.m.add(mkzip(env.dl / "U.zip", UE))
    for st in ("000_CleanHUD_P", "0000_BoxyInventory_P", "000_FoVSetting_P"):
        W(P / f"{st}.pak", "p" * 347); W(P / f"{st}.ucas", "c" * 9000); W(P / f"{st}.utoc", "t")
    W(P / "000_Broken_P.ucas"); W(P / "000_Broken_P.utoc")                 # no .pak
    W(P / "000_HalfStub_P.pak", "p" * 347)                                    # stub alone
    W(P / "NoSuffix.pak", "x" * 9000)                                         # legacy pak, no _P
    W(P / "000_Off_P.pak.disabled", "p" * 347); W(P / "000_Off_P.ucas.disabled", "c"); W(P / "000_Off_P.utoc.disabled", "t")
    W(P / "pakchunk0optional-Windows.pak"); W(P / "global.ucas")
    W(P / "LogicMods/Logic_P.pak", "x" * 9000); W(P / "~mods/Tilde_P.pak", "x" * 9000)
    W(g / "Content/Disabled Mods/000_Stashed_P.pak", "p" * 347); W(g / "Content/Disabled Mods/000_Stashed_P.ucas", "c"); W(g / "Content/Disabled Mods/000_Stashed_P.utoc", "t")
    W(g / "mods-disabled/AmmoFarming/Scripts/main.lua"); W(g / "mods-disabled/AmmoFarming/config.lua")
    W(M / "DamageNumber/Scripts/main.lua"); W(M / "DamageNumber/enabled.txt", "")
    W(M / "RebioticRecalibration/Scripts/main.lua"); W(M / "RebioticRecalibration/settings.json", "{}")
    W(M / "TooltipPlus/Scripts/main.lua")                                     # not enabled anywhere
    W(M / "FoggyEsoterica/FoggyEsoterica/Scripts/main.lua")                   # too deep
    W(M / "Junk/readme.txt")                                                  # not a mod
    W(M / "Empty/enabled.txt", "")                                            # leftover
    W(M / "mods.txt", "CheatManagerEnablerMod : 1\nRebioticRecalibration : 1\nTooltipPlus : 0\nBPModLoaderMod : 1\n; comment : 1\n")
    W(M / "BPModLoaderMod/Scripts/main.lua")
    W(g / "Binaries/dwmapi.dll")
    if log:
        old = time.time() - 3600; [os.utime(p, (old, old)) for p in g.rglob("*") if p.is_file()]
        W(g / "Binaries/Win64/ue4ss/UE4SS.log", "Starting mods (from mods.txt (x) load order)...\nStarting Lua mod 'RebioticRecalibration'\n"
          "Mod 'DamageNumber' has enabled.txt, starting mod.\n[Lua] error in Mods\\DamageNumber\\Scripts\\main.lua:3: nil value\n")
        lib = g.parents[2]
        W(lib / "compatdata/427410/pfx/drive_c/users/steamuser/AppData/Local/AbioticFactor/Saved/Logs/AbioticFactor.log",
          "LogPakFile: Mounting ../Paks/pakchunk0-Windows.pak\nMounted IoStore ../Paks/000_CleanHUD_P.utoc\nMounted ../Paks/0000_BoxyInventory_P.utoc\nMounted ../Paks/LogicMods/Logic_P.pak\nMounted ../Paks/~mods/Tilde_P.pak\n")
    return g

def by(found): return {f.name: f for f in found}

def test_scan(env):
    g = setup(env); found, general = S.scan(env.m); f = by(found)
    assert set(f) == {"Clean HUD", "Boxy Inventory", "FoV Setting", "Broken", "Half Stub", "No Suffix", "Off", "Logic", "Tilde",
                      "Stashed", "Ammo Farming", "Damage Number", "Rebiotic Recalibration", "Tooltip Plus", "Foggy Esoterica", "Junk"}, set(f)
    assert f["Clean HUD"].loaded is True and f["Boxy Inventory"].loaded is True and f["FoV Setting"].loaded is False
    assert "didn't load" in f["FoV Setting"].problems[0]
    assert ".pak is missing" in f["Broken"].problems[0] and ".ucas and .utoc" in f["Half Stub"].problems[0]
    assert "didn't load" in f["No Suffix"].problems[0] and "_P" in f["No Suffix"].notes[0]
    assert not f["Off"].on and f["Off"].disabled_suffix and not f["Stashed"].on and not f["Ammo Farming"].on
    assert not f["Logic"].problems                                             # BPModLoaderMod on via mods.txt
    assert f["Damage Number"].on and f["Damage Number"].loaded and "problem" in f["Damage Number"].notes[0]
    assert f["Rebiotic Recalibration"].on and f["Rebiotic Recalibration"].loaded
    assert not f["Tooltip Plus"].on and "isn't listed" in f["Tooltip Plus"].notes[0] or "Turned off in mods.txt." in f["Tooltip Plus"].notes
    assert "one folder too deep" in f["Foggy Esoterica"].problems[0] and "can't run" in f["Junk"].problems[0]
    assert any("dwmapi.dll" in x for x in general)

def test_no_logs_no_judgement(env):
    setup(env, log=False); f = by(S.scan(env.m)[0])
    assert all(x.loaded is None for x in f.values()) and not f["FoV Setting"].problems

def test_adopt_keeps_game_as_is(env):
    g = setup(env); found, _ = S.scan(env.m)
    on_before = {k: v for k, v in snap(g).items() if "disabled" not in k.lower() and not k.endswith(".disabled")}
    mods, errs = S.adopt_all(env.m, [x for x in found if x.adoptable]); assert not errs and len(mods) == 15
    after = snap(g)
    assert {k: v for k, v in after.items() if k in on_before} == {k: v for k, v in on_before.items() if k in after}
    gone = set(on_before) - set(after)
    assert all(k.startswith(("Binaries/Win64/ue4ss/Mods/TooltipPlus", "Binaries/Win64/ue4ss/Mods/FoggyEsoterica")) for k in gone), gone
    assert not (g / "mods-disabled").exists() and not (g / "Content/Disabled Mods").exists()
    assert not list((g / "Content/Paks").glob("*.disabled"))
    assert [x.name for x in S.scan(env.m)[0]] == ["Junk"]
    m = {x.name: x for x in env.m.mods}
    # Toggling an adopted mod off and on returns the game to the same state, settings kept.
    rr = m["Rebiotic Recalibration"]; d = g / "Binaries/Win64/ue4ss/Mods/RebioticRecalibration"
    (d / "settings.json").write_text('{"mine":1}'); state = snap(g)
    env.m.set_enabled(rr, False); assert not d.exists(); env.m.set_enabled(rr, True)
    assert (d / "settings.json").read_text() == '{"mine":1}' and (d / "enabled.txt").exists()
    ch = m["Clean HUD"]; env.m.set_enabled(ch, False); assert not (g / "Content/Paks/000_CleanHUD_P.ucas").exists()
    env.m.set_enabled(ch, True); assert (g / "Content/Paks/000_CleanHUD_P.ucas").read_text() == "c" * 9000
    # Stashed and .disabled mods come back on in the right place.
    env.m.set_enabled(m["Off"], True); assert (g / "Content/Paks/000_Off_P.pak").exists()
    env.m.set_enabled(m["Ammo Farming"], True); assert (g / "Binaries/Win64/ue4ss/Mods/AmmoFarming/config.lua").exists()
    env.m.set_enabled(m["Logic"], False); env.m.set_enabled(m["Logic"], True); assert (g / "Content/Paks/LogicMods/Logic_P.pak").exists()
    env.m.set_enabled(m["Tilde"], False); env.m.set_enabled(m["Tilde"], True); assert (g / "Content/Paks/~mods/Tilde_P.pak").exists()
    full = snap(g); env.m.set_active(False); env.m.set_active(True); assert snap(g) == full

def test_loaded_managed(env):
    g = setup(env); S.adopt_all(env.m, [x for x in S.scan(env.m)[0] if x.adoptable]); lg = S.read_logs(env.m); m = {x.name: x for x in env.m.mods}
    assert S.loaded(env.m, m["Clean HUD"], lg) is True and S.loaded(env.m, m["FoV Setting"], lg) is False
    assert S.loaded(env.m, m["Damage Number"], lg) is True and S.loaded(env.m, m["Stashed"], lg) is None

def test_too_deep_fixed_on_enable(env):
    g = setup(env); f = by(S.scan(env.m)[0])["Foggy Esoterica"]; m = S.adopt(env.m, f)
    env.m.set_enabled(m, True); assert (g / "Binaries/Win64/ue4ss/Mods/FoggyEsoterica/Scripts/main.lua").exists()

def test_names():
    for a, b in (("000_FoVSetting_P", "FoV Setting"), ("000_CleanHUD_P", "Clean HUD"), ("0000_CleanHUDAddon_P", "Clean HUD Addon"),
                 ("00000_BiggerStoragesUpTo72_P", "Bigger Storages Up To72"), ("000_Trams1dot5_P", "Trams1dot5"), ("RebioticRecalibration", "Rebiotic Recalibration")):
        assert S.humanize(a) == b, (a, S.humanize(a))

def test_incomplete_managed(env):
    setup(env); S.adopt_all(env.m, [x for x in S.scan(env.m)[0] if x.adoptable]); m = {x.name: x for x in env.m.mods}
    assert ".pak is missing" in S.incomplete(env.m, m["Broken"]) and "ucas and .utoc" in S.incomplete(env.m, m["Half Stub"])
    assert S.incomplete(env.m, m["Clean HUD"]) == "" and S.incomplete(env.m, m["Damage Number"]) == ""
