from pathlib import Path
import pytest
from test_core import env, mkzip  # noqa: F401
from containment.core import part_key, part_name
from containment.steam import Problem

PAK = {"pak": "p" * 400, "ucas": "c" * 900, "utoc": "t" * 50}


def boxy_zip(env, name="Better Boxy-91-1-7-1761600000.zip"):
    files = {}
    for part in ("0000_BoxyAwareness_P", "0000_BoxyInventory_P"):
        for ext, body in PAK.items():
            files[f"BetterBoxy/{part}.{ext}"] = body
    return mkzip(env.dl / name, files)


def loose(env, stem):
    d = env.dl / stem
    d.mkdir()
    for ext, body in PAK.items():
        (d / f"{stem}.{ext}").write_text(body)
    return d / f"{stem}.pak"


def test_part_names():
    assert part_key(("Content", "Paks", "0000_BoxyAwareness_P.utoc")) == "pak:0000_boxyawareness_p"
    assert part_name(("Content", "Paks", "0000_BoxyAwareness_P.pak")) == "Boxy Awareness"
    assert part_key(("Binaries", "Win64", "ue4ss", "Mods", "FasterCrafting", "Scripts", "main.lua")) == "ue4ss:fastercrafting"
    assert part_key(("Binaries", "Win64", "ue4ss", "Mods", "shared", "x.lua")) is None


def test_parts_switch_on_and_off(env):
    m = env.m
    bb = m.add(boxy_zip(env))
    assert [n for _k, n, _on in m.parts(bb)] == ["Boxy Awareness", "Boxy Inventory"]
    m.set_enabled(bb, True)
    paks = env.g / "Content/Paks"
    m.set_part(bb, "pak:0000_boxyawareness_p", False)
    assert not (paks / "0000_BoxyAwareness_P.pak").exists() and (paks / "0000_BoxyInventory_P.utoc").exists()
    assert [on for *_x, on in m.parts(bb)] == [False, True]
    m.set_enabled(bb, False); m.set_enabled(bb, True)          # remembered while off
    assert not (paks / "0000_BoxyAwareness_P.pak").exists()
    m.new_profile("Everything", copy=False); m.switch_profile("Everything")
    assert not bb.enabled
    m.set_enabled(bb, True); assert (paks / "0000_BoxyAwareness_P.pak").exists()   # other profile: all parts
    m.switch_profile("Default"); assert not (paks / "0000_BoxyAwareness_P.pak").exists() and bb.enabled


def test_merge_found_copies_into_nexus_mod(env):
    m = env.m
    aw = m.add(loose(env, "0000_BoxyAwareness_P")); inv = m.add(loose(env, "0000_BoxyInventory_P"))
    m.set_enabled(inv, True)                                    # the broken Awareness part was off
    bb = m.add(boxy_zip(env))
    assert set(x.id for x in m.duplicates(bb)) == {aw.id, inv.id} and m.duplicate_of(aw) is bb
    assert m.duplicates(aw) == []
    with pytest.raises(Problem):
        m.set_enabled(bb, True)                                 # same files as Boxy Inventory
    errs = m.merge(bb, m.duplicates(bb))
    assert errs == [] and [x.name for x in m.mods] == ["Better Boxy"]
    paks = env.g / "Content/Paks"
    assert bb.enabled and (paks / "0000_BoxyInventory_P.pak").exists() and not (paks / "0000_BoxyAwareness_P.pak").exists()
    assert [on for *_x, on in m.parts(bb)] == [False, True]
    assert m.profiles["Default"]["mods"] == [bb.id]


def test_crash_finder_narrows_to_a_part(env):
    from containment import bisect as BI
    m = env.m
    bb = m.add(boxy_zip(env)); m.set_enabled(bb, True)
    b = BI.start_parts(m, bb)
    assert b["testing"] == ["pak:0000_boxyawareness_p"]
    paks = env.g / "Content/Paks"
    assert (paks / "0000_BoxyAwareness_P.pak").exists() and not (paks / "0000_BoxyInventory_P.pak").exists()
    b = BI.answer(m, crashed=True)
    assert b["done"] == "pak:0000_boxyawareness_p"
    BI.finish(m, True)                                          # turn that part off, keep the rest
    assert [on for *_x, on in m.parts(bb)] == [False, True] and (paks / "0000_BoxyInventory_P.pak").exists()


def test_crash_report_names_the_part(env):
    import time
    from containment import sessions as SS
    m = env.m
    files = {}
    for part, body in (("0000_BoxyAwareness_P", b"\0NPC_Boxy.uasset\0"), ("0000_BoxyInventory_P", b"\0Inv\0")):
        files[f"BetterBoxy/{part}.utoc"] = body
        files[f"BetterBoxy/{part}.pak"] = "p" * 400
    bb = m.add(mkzip(env.dl / "Better Boxy-91-1-7-1761600000.zip", files)); m.set_enabled(bb, True)
    t = SS.Tracker(m)
    s = SS.Session(id="c", start=time.time(), result="crashed", reason="ObjectSerializationError: "
                   "/Game/Blueprints/Characters/NPCs/NPC_Boxy (0x1) Bad name index",
                   mods=[{"id": bb.id, "name": bb.name, "files": list(bb.files), "dirs": [], "version": "", "file_id": 0}])
    sus = t.suspects(s)
    assert sus[0].startswith("Better Boxy — Boxy Awareness part: contains NPC_Boxy")
    assert s.suspect_parts == {bb.id: "pak:0000_boxyawareness_p"}
    m.set_part(bb, "pak:0000_boxyawareness_p", False)          # its files leave the game folder…
    assert t.suspects(s)[0].startswith("Better Boxy — Boxy Awareness part")  # …and the library copy is checked


def test_guess_side_from_contents(env):
    m = env.m
    hud = m.add(mkzip(env.dl / "Clean HUD.zip", {"CleanHUD_P.utoc": b"\0Widgets\0WBP_HUD_Main.uasset\0",
                                                 "CleanHUD_P.pak": "p" * 400, "CleanHUD_P.ucas": "c"}))
    m.guess_side(hud)
    assert (hud.side_guess, hud.side_guess_how) == ("client", "files") and "WBP_HUD_Main" in hud.side_guess_why
    plain = m.add(mkzip(env.dl / "Mystery.zip", {"Mystery_P.utoc": b"\0x\0", "Mystery_P.pak": "p" * 400}))
    m.guess_side(plain, "Gameplay")
    assert (plain.side_guess, plain.side_guess_how) == ("both", "category")


def test_server_gets_only_parts_that_are_on(env, tmp_path):
    from containment import server as SV
    import test_features as T
    m = env.m
    bb = m.add(boxy_zip(env)); m.set_enabled(bb, True)
    m.set_part(bb, "pak:0000_boxyawareness_p", False)
    r = T.server(tmp_path); s = SV.add_server(m, r)
    SV.sync(m, s)
    paks = r / "Content/Paks"
    assert (paks / "0000_BoxyInventory_P.pak").exists() and not (paks / "0000_BoxyAwareness_P.pak").exists()
    assert SV.check(m, s)[0][bb.id] == "same"
    m.set_part(bb, "pak:0000_boxyawareness_p", True); SV.sync(m, s)
    assert (paks / "0000_BoxyAwareness_P.pak").exists()
    m.set_part(bb, "pak:0000_boxyawareness_p", False); SV.sync(m, s)    # switched off again: taken back off the server
    assert not (paks / "0000_BoxyAwareness_P.pak").exists()
