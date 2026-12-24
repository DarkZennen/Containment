from types import SimpleNamespace as N
from containment import sides


def test_detect_phrases():
    d = sides.detect
    assert d("Instant fishing. Don't install the mod on a dedicated server.")[0] == "client"
    assert d("Client-side only, purely visual.")[0] == "client"
    assert d("Works in multiplayer. Only the host needs it; clients don't need to install anything.")[0] == "server"
    assert d("Server side only.")[0] == "server"
    assert d("Works for the host, or the server has the mod for dedicated servers.")[0] == ""
    assert d("For multiplayer it must be installed on both the server and all clients.")[0] == "both"
    assert d("Every player needs to have the mod installed.")[0] == "both"
    assert d("Adds 10 new recipes to the fabricator.") == ("", "")


def test_detect_quotes_the_sentence():
    side, said = sides.detect("Makes fishing instant. Don't install the mod on a dedicated server. Enjoy!")
    assert side == "client" and said == "Don't install the mod on a dedicated server."


def test_effective():
    assert sides.effective(N(side="", side_auto="")) == ("both", "guess")
    assert sides.effective(N(side="", side_auto="client")) == ("client", "nexus")
    assert sides.effective(N(side="server", side_auto="client")) == ("server", "you")


def test_guess_from_names_and_category():
    assert sides.from_names({"AbioticFactor", "Content", "Blueprints", "Widgets", "WBP_HUD_Main"})[0] == "client"
    assert sides.from_names({"Widgets", "WBP_Inventory", "DT_Recipes"})[0] == "both"
    assert sides.from_names({"NPC_Boxy", "Blueprints"})[0] == "both"
    assert sides.from_names({"AbioticFactor", "Content"}) == ("", "")
    assert sides.from_category("User Interface") == "client" and sides.from_category("Gameplay") == "both"
    assert sides.from_category("Miscellaneous") == ""


def test_effective_prefers_words_over_guesses():
    assert sides.effective(N(side="", side_auto="", side_guess="client", side_guess_how="files")) == ("client", "files")
    assert sides.effective(N(side="", side_auto="both", side_guess="client", side_guess_how="files")) == ("both", "nexus")


def test_pak_names_and_guess_side(tmp_path):
    from types import SimpleNamespace
    (tmp_path / "x.utoc").write_bytes(b"\x00\x05AbioticFactor\x00Content\x00Widgets\x00WBP_HUD_Ammo.uasset\x00")
    assert {"Widgets", "WBP_HUD_Ammo"} <= sides.pak_names([tmp_path / "x.utoc"])
