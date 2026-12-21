"""Opens the windows offscreen with real data, so UI code paths run in tests."""
import os
import pytest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtW = pytest.importorskip("PySide6.QtWidgets")
from test_core import env  # noqa: F401,E402
from test_scan import setup  # noqa: E402
from containment import scan as S  # noqa: E402

@pytest.fixture(scope="module")
def app():
    return QtW.QApplication.instance() or QtW.QApplication([])

def test_review_and_window(env, app, monkeypatch):
    from containment.ui import Window
    from containment.review import ReviewDialog
    setup(env); found, general = S.scan(env.m)
    d = ReviewDialog(None, found, general); d.show(); app.processEvents()
    assert d.go.isEnabled() and len(d.chosen()) == sum(f.adoptable for f in found)
    w = Window(env.m); w.show(); app.processEvents()
    assert w.banner.isVisibleTo(w) and "15 mods" in w.banner_text.text()
    S.adopt_all(env.m, d.chosen()); w.refresh(); app.processEvents()
    assert not w.banner.isVisibleTo(w) and w.list.count() == 15
    for i in range(w.list.count()):
        w.list.setCurrentRow(i); app.processEvents()
    w.close()

def test_sessions_window(env, app, monkeypatch):
    from containment.ui import Window
    from containment.sessions_ui import SessionsDialog
    import test_sessions as T
    from containment import sessions as SS
    T.mods(env); w = Window(env.m)
    T.play(env, w.tracker, monkeypatch, "LogExit: Exiting.\n")
    T.play(env, w.tracker, monkeypatch, "=== Critical error: ===\n", T.XML)
    w.update_crash(); assert w.crash.isVisibleTo(w) and "crashed" in w.crash_text.text()
    d = SessionsDialog(w); d.show(); app.processEvents()
    assert d.list.count() == 2 and "Likely causes" in d.text.toPlainText() and d.b_off.isEnabled()
    d.close(); w.update_crash(); assert not w.crash.isVisibleTo(w); w.close()

def test_new_windows(env, app, monkeypatch, tmp_path):
    from containment.ui import Window
    from containment import features_ui as F, share, bisect, backups
    import test_features as T
    a, b, c = T.three(env); env.m.add(T.mkzip(env.dl / "U.zip", T.UE)); env.m.set_enabled(a, True); env.m.set_enabled(b, True)
    sv = T.saves(env); T.W(sv.parent / "Config/Windows/GameUserSettings.ini", T.INI); T.W(sv / "765/Worlds/Cascade/SandboxSettings.ini", "[S]\nX=1\n")
    T.W(sv.parent / "Logs/AbioticFactor.log", "x"); backups.backup(env.m, "test")
    w = Window(env.m); w.show(); app.processEvents()
    assert w.prof.currentText() == "Default" and w.prof.count() == 1
    d = F.ConfigDialog(w, "Mod: Bravo"); d.show(); app.processEvents()
    assert d.cf and d.cf.group == "Mod: Bravo"
    gus = next(c for c in d.files if c.label == "GameUserSettings.ini"); d.load(gus); app.processEvents()
    assert d.tabs.isTabVisible(0) and d.form_area.widget().findChildren(QtW.QCheckBox)
    d.form_area.widget().findChildren(QtW.QCheckBox)[0].setChecked(True); assert d.dirty and "True" in d.text.toPlainText()
    d.dirty = False; d.close()
    bd = F.BackupsDialog(w); bd.show(); app.processEvents(); assert bd.list.count() == 1; bd.close()
    r = T.server(tmp_path); from containment import server; server.add_server(env.m, r)
    sd = F.ServersDialog(w); sd.show(); app.processEvents(); assert sd.list.count() == 1 and sd.go.isEnabled(); sd.close()
    p = share.plan(env.m, share.export(env.m, "Default")); idlg = F.ImportDialog(w, p); idlg.show(); app.processEvents(); idlg.close()
    ld = F.LinkDialog.__new__(F.LinkDialog)  # needs Nexus; constructing is covered by the app run
    bisect.start(env.m); w.refresh(); app.processEvents()
    assert w.bis.isVisibleTo(w) and "test 1" in w.bis_text.text() and not w.prof.isEnabled()
    bisect.finish(env.m, False); w.refresh(); assert not w.bis.isVisibleTo(w)
    env.m.extra["game_build"] = "1"
    (env.g.parents[2] / "appmanifest_427410.acf").write_text('"AppState"\n{\n"installdir" "AbioticFactor"\n"buildid" "2"\n"LastUpdated" "1766000000"\n}')
    w.refresh(); assert w.gb.isVisibleTo(w) and "updated" in w.gb_text.text(); w.ack_build(); assert not w.gb.isVisibleTo(w)
    w.close()
