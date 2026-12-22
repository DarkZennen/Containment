import json, os, time, zipfile
from test_core import env, mkzip, UE  # noqa: F401
from containment import sessions as SS, steam
from containment.sessions import Tracker

def W(p, data="x"):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(data); return p

def saved(env): return env.g.parents[2] / "compatdata/427410/pfx/drive_c/users/steamuser/AppData/Local/AbioticFactor/Saved"

def mods(env):
    env.m.add(mkzip(env.dl / "U.zip", UE))
    a = env.m.add(mkzip(env.dl / "Damage Number.zip", {"DamageNumber/Scripts/main.lua": "x"})); env.m.set_enabled(a, True)
    b = env.m.add(mkzip(env.dl / "Boxy.zip", {"000_BoxyInventory_P.pak": "p", "000_BoxyInventory_P.ucas": "c", "000_BoxyInventory_P.utoc": "t"}))
    env.m.set_enabled(b, True); return a, b

def play(env, tr, monkeypatch, log, crash=None, dump=False):
    monkeypatch.setattr(SS, "game_running", lambda: True); assert tr.poll() is None
    W(saved(env) / "Logs/AbioticFactor.log", "Log file open, 12/20/26 16:00:00\nLogInit: hi\n" + log)
    if crash:
        W(saved(env) / "Crashes/UECC-Windows-1/CrashContext.runtime-xml", crash)
    if dump:
        W(env.g / "Binaries/Win64/ue4ss/crash_2026_12_20.dmp")
    monkeypatch.setattr(SS, "game_running", lambda: False); assert tr.poll() is None
    return tr.poll()

XML = ("<FGenericCrashContext><RuntimeProperties><CrashType>Crash</CrashType><ErrorMessage>Unhandled Exception: "
       "EXCEPTION_ACCESS_VIOLATION reading address 0x0</ErrorMessage><CallStack>UE4SS.dll!RC::Unreal::Hook()\n"
       "AbioticFactor-Win64-Shipping.exe!UBoxyInventoryWidget::Tick()</CallStack></RuntimeProperties></FGenericCrashContext>")

def test_clean_then_crash(env, monkeypatch):
    a, b = mods(env); tr = Tracker(env.m)
    s1 = play(env, tr, monkeypatch, "LogExit: Exiting.\n"); assert s1.result == "clean" and len(s1.mods) == 2 and s1.watched
    c = env.m.add(mkzip(env.dl / "New Thing.zip", {"NewThing/Scripts/main.lua": "x"})); env.m.set_enabled(c, True)
    time.sleep(0.01)
    s2 = play(env, tr, monkeypatch, "LogWindows: Error: === Critical error: ===\n", XML, dump=True)
    assert s2.result == "crashed" and "ACCESS_VIOLATION" in s2.reason and len(s2.callstack) == 2 and s2.dumps
    j = "\n".join(s2.suspects)
    assert "Boxy" in j and "named in the crash" in j and "UE4SS itself" in j and "New Thing: turned on or added" in j
    assert set(s2.suspect_ids) == {b.id, c.id}
    d = tr.describe(s2); assert "Likely causes" in d and "Call stack" in d and "Mods on (3)" in d
    z = tr.report(s2, env.tmp / "r.zip"); names = zipfile.ZipFile(z).namelist()
    for n in ("summary.txt", "session.json", "game/AbioticFactor.log", "crash/CrashContext.runtime-xml", "game/files.txt"):
        assert n in names, names
    assert str(env.home) not in zipfile.ZipFile(z).read("summary.txt").decode()
    assert len(Tracker(env.m).sessions) == 2

def test_log_only_crash_and_unknown(env, monkeypatch):
    mods(env); tr = Tracker(env.m)
    s = play(env, tr, monkeypatch, "[2026.12.20-16.35.07:098][ 0]LogWindows: Error: === Critical error: ===\n"
             "[2026.12.20-16.35.07:098][ 0]LogWindows: Error: Fatal error: [File:x] Assertion failed: DamageNumber widget\n"
             "[2026.12.20-16.35.07:098][ 0]LogWindows: Error: [Callstack] 0x0 AbioticFactor.exe!Foo()\n")
    assert s.result == "crashed" and s.reason.startswith("Fatal error") and s.callstack == ["0x0 AbioticFactor.exe!Foo()"]
    assert any("Damage Number: named" in x for x in s.suspects)
    assert play(env, tr, monkeypatch, "LogWorld: still going\n").result == "unknown"

def test_catch_up(env, monkeypatch):
    mods(env); tr = Tracker(env.m); monkeypatch.setattr(SS, "game_running", lambda: False)
    W(saved(env) / "Logs/AbioticFactor.log", "Log file open, 12/20/26 16:00:00\nLogExit: Exiting.\n")
    s = tr.catch_up(); assert s and not s.watched and s.result == "clean"
    assert tr.catch_up() is None
    monkeypatch.setattr(SS, "game_running", lambda: True); tr.poll()     # app closed mid-game
    monkeypatch.setattr(SS, "game_running", lambda: False)
    W(saved(env) / "Logs/AbioticFactor.log", "Log file open, 12/20/26 17:00:00\n=== Critical error: ===\n")
    assert Tracker(env.m).catch_up().result == "crashed"

def test_proton(env):
    cfg = env.home / ".local/share/Steam/config/config.vdf"
    cfg.write_text('"InstallConfigStore"\n{\n"Software"\n{\n"Valve"\n{\n"Steam"\n{\n"CompatToolMapping"\n{\n"427410"\n{\n"name" "GE-Proton10-25"\n}\n}\n}\n}\n}\n}\n')
    assert SS.proton_version(env.home) == "GE-Proton10-25"


REASON = ("Fatal error: [File:C:\\BuildAgent\\work\\ABFStaging\\Project\\Engine\\Source\\Runtime\\CoreUObject\\Private\\"
          "Serialization\\AsyncLoading2.cpp] [Line: 1903] ObjectSerializationError: /Game/Blueprints/Characters/NPCs/"
          "NPC_Boxy (0x65F83B0E18CBFEC7) /Game/Blueprints/Characters/NPCs/NPC_Boxy.Default__NPC_Boxy_C: Bad name index "
          "1275134213/354.")


def test_crash_names_mod_carrying_asset(env):
    assert SS.crash_assets(REASON) == ["NPC_Boxy"]
    paks = env.g / "Content/Paks/~mods"; paks.mkdir(parents=True)
    (paks / "BoxyTweaks_P.utoc").write_bytes(b"\0" * 9_000_000 + b"Blueprints\0NPC_Boxy.uasset\0")  # past the first chunk
    (paks / "BoxyTweaks_P.pak").write_bytes(b"p" * 400)
    (paks / "Other_P.utoc").write_bytes(b"\0NPC_Leyak.uasset\0")
    t = Tracker(env.m)
    s = SS.Session(id="x", start=time.time() - 60, result="crashed", reason=REASON, mods=[
        {"id": "a", "name": "Boxy Tweaks", "files": ["Content/Paks/~mods/BoxyTweaks_P.utoc", "Content/Paks/~mods/BoxyTweaks_P.pak"],
         "dirs": [], "version": "", "file_id": None},
        {"id": "b", "name": "Other", "files": ["Content/Paks/~mods/Other_P.utoc"], "dirs": [], "version": "", "file_id": None}])
    sus = t.suspects(s)
    assert any(x.startswith("Boxy Tweaks: contains NPC_Boxy") for x in sus) and s.suspect_ids == ["a"]
    s.mods = s.mods[1:]
    assert any("older version of Abiotic Factor" in x for x in t.suspects(s))
