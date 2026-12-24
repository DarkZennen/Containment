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
