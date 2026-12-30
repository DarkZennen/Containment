"""Sharing a profile with the mod files included, for friends without Nexus Premium."""
import json, zipfile
import pytest
from test_core import env  # noqa: F401
import test_features as T
from containment import share
from containment.core import Manager
from containment.steam import Problem


def friend(env):
    """A second Containment on another PC: its own data, the same game."""
    return Manager(env.tmp / "friend-data", env.home)


def test_pack_round_trip(env):
    a, b, c = T.three(env); m = env.m
    for x in (a, b, c):
        m.set_enabled(x, True)
    m.set_part(a, m.part_keys(a)[0], False) if len(m.part_keys(a)) > 1 else None
    pack = env.tmp / "Default.containment.zip"
    share.save_pack(m, "Default", pack)
    assert share.pack_size(m, "Default") > 0

    # Turn everything off on this PC and import on a fresh install.
    for x in (a, b, c):
        m.set_enabled(x, False)
    f = friend(env)
    data = share.load(pack)
    p = share.plan(f, data)
    assert len(p.packed) == 3 and not p.get and not p.manual
    assert share.unpack(f, p) == [] and len(p.have) == 3
    name = share.apply(f, p, "From Will")
    assert f.switch_profile(name) == []
    got = {x.name: x for x in f.mods}
    assert got["Alpha"].nexus_id == "10" and got["Alpha"].file_id == 100 and got["Alpha"].version == "1"
    assert got["Bravo"].kind == "UE4SS" and all(x.enabled for x in f.mods)
    assert (env.g / "Content/Paks/A_P.ucas").read_text() == "a" * 9
    assert (env.g / "Binaries/Win64/ue4ss/Mods/B/Scripts/main.lua").read_text() == "b"


def test_already_installed_mods_are_not_added_twice(env):
    a, b, c = T.three(env); m = env.m
    for x in (a, b):
        m.set_enabled(x, True)
    pack = env.tmp / "p.zip"
    share.save_pack(m, "Default", pack)
    p = share.plan(m, share.load(pack))
    assert not p.packed and {x.id for x in p.have} == {a.id, b.id}


def test_plain_list_still_works(env):
    a, b, c = T.three(env); m = env.m
    m.set_enabled(a, True)
    lst = env.tmp / "list.json"
    share.save(share.export(m, "Default"), lst)
    p = share.plan(friend(env), share.load(lst))
    assert not p.packed and len(p.get) == 1


def test_pack_cannot_write_outside(env):
    pack = env.tmp / "evil.zip"
    with zipfile.ZipFile(pack, "w") as z:
        z.writestr(share.LIST, json.dumps({"containment": 1, "game": "abioticfactor", "name": "x",
                                           "mods": [{"name": "Evil", "pack": "mods/evil"}]}))
        z.writestr("mods/evil/files/../../../../escaped.txt", "no")
        z.writestr("mods/evil/files/ok.pak", "fine")
    f = friend(env)
    p = share.plan(f, share.load(pack))
    errs = share.unpack(f, p)
    assert errs and "unsafe" in errs[0]
    assert not list(env.tmp.rglob("escaped.txt")) and not f.mods


def test_bad_pack_folder_ignored(env):
    pack = env.tmp / "odd.zip"
    with zipfile.ZipFile(pack, "w") as z:
        z.writestr(share.LIST, json.dumps({"containment": 1, "game": "abioticfactor", "name": "x",
                                           "mods": [{"name": "Odd", "pack": "../outside"}]}))
    p = share.plan(friend(env), share.load(pack))
    assert not p.packed and p.manual


def test_zip_that_isnt_a_pack(env):
    z = T.mkzip(env.tmp / "random.zip", {"a.txt": "x"})
    with pytest.raises(Problem, match="not a Containment mod pack"):
        share.load(z)


def test_pack_carries_changed_settings(env):
    a, b, c = T.three(env); m = env.m
    m.set_enabled(b, True)
    cfg = env.g / "Binaries/Win64/ue4ss/Mods/B/config.lua"
    cfg.write_text("speed = 10")                      # edited by hand or in the config editor
    (cfg.parent / "Scripts/state.json").write_text("{}")  # a file the mod made itself
    pack = env.tmp / "p.zip"
    share.save_pack(m, "Default", pack)
    assert "mods/" + b.id + "/settings/Binaries/Win64/ue4ss/Mods/B/config.lua" in zipfile.ZipFile(pack).namelist()
    assert cfg.read_text() == "speed = 10"            # saving didn't touch the game folder
    m.set_enabled(b, False)

    f = friend(env)
    p = share.plan(f, share.load(pack))
    assert p.packed[0]["settings"]
    assert share.unpack(f, p) == []
    f.switch_profile(share.apply(f, p, "Will's"))
    assert cfg.read_text() == "speed = 10"
    assert (cfg.parent / "Scripts/main.lua").read_text() == "b"   # the mod's own files still from the download
    # The download in the friend's library is untouched; only the settings are theirs to change.
    bravo = next(x for x in f.mods if x.name == "Bravo")
    assert (f.library / bravo.id / "files/B/config.lua").read_text() == "c"


def test_settings_of_mod_switched_off(env):
    a, b, c = T.three(env); m = env.m
    m.set_enabled(b, True)
    (env.g / "Binaries/Win64/ue4ss/Mods/B/config.lua").write_text("kept")
    m.set_enabled(b, False)                           # the edit is saved when it's switched off
    pack = env.tmp / "p.zip"
    share.save_pack(m, "Default", pack, include_off=True)
    f = friend(env)
    p = share.plan(f, share.load(pack))
    share.unpack(f, p)
    bravo = next(x for x in f.mods if x.name == "Bravo")
    f.set_enabled(bravo, True)
    assert (env.g / "Binaries/Win64/ue4ss/Mods/B/config.lua").read_text() == "kept"


def test_switched_off_mods_come_along_switched_off(env):
    a, b, c = T.three(env); m = env.m
    m.set_enabled(a, True)                            # b and c are off
    pack = env.tmp / "p.zip"
    assert share.pack_size(m, "Default", True) > share.pack_size(m, "Default")
    share.save_pack(m, "Default", pack, include_off=True)
    m.set_enabled(a, False)
    f = friend(env)
    p = share.plan(f, share.load(pack))
    assert len(p.packed) == 3
    assert share.unpack(f, p) == [] and len(p.have) == 1 and len(p.added_off) == 2
    f.switch_profile(share.apply(f, p, "Will's"))
    on = {x.name for x in f.mods if x.enabled}
    assert on == {"Alpha"} and {x.name for x in f.mods} == {"Alpha", "Bravo", "C"}
    # Without the tick box, switched-off mods stay out.
    share.save_pack(m, "Default", pack)
    assert len(share.load(pack)["mods"]) == 0 or all(not x["off"] for x in share.load(pack)["mods"])
