"""Opens the windows offscreen with real data, so UI code paths run in tests."""
import os
import time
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

def test_app_update_ui(env, app, monkeypatch, tmp_path):
    from containment.ui import Window
    from containment import updater, update_ui
    monkeypatch.setattr(updater, "check", lambda: updater.Release("99.0.0", "- **New** thing", updater.ASSET, 5_000_000, ""))
    env.m.extra["seen_version"] = "0.4.2"
    w = Window(env.m); w.show()
    for _ in range(40): app.processEvents(); time.sleep(0.1)
    assert env.m.extra["seen_version"] != "0.4.2"
    shown = [x for x in app.topLevelWidgets() if type(x).__name__ == "WhatsNewDialog" and x.isVisible()]
    assert shown, "What's new should open after an update"
    [x.close() for x in shown]
    w.app_update_check(False)
    for _ in range(20): app.processEvents(); time.sleep(0.05)
    assert w.ub.isVisibleTo(w) and "99.0.0" in w.ub_text.text()
    d = update_ui.UpdateDialog(w, w.app_rel); d.show(); app.processEvents()
    assert "New" in d.findChild(QtW.QTextBrowser).toPlainText()
    d.skip_version(); assert env.m.extra["update_skip"] == "99.0.0" and not w.ub.isVisibleTo(w)
    wn = update_ui.WhatsNewDialog(w, "0.4.2"); txt = wn.findChild(QtW.QTextBrowser).toPlainText()
    assert "0.5.0" in txt and "0.4.1" not in txt
    w.close()


def test_send_button_sends(env, app, tmp_path, monkeypatch):
    from containment.ui import Window
    from containment import features_ui as F, server as SV
    import test_features as T
    a, b, c = T.three(env); env.m.set_enabled(a, True)
    r = T.server(tmp_path); SV.add_server(env.m, r)
    w = Window(env.m); w.show()
    d = F.ServersDialog(w); d.show(); app.processEvents()
    d.go.click()                                     # the real button, as the user presses it
    for _ in range(60):
        app.processEvents(); time.sleep(0.05)
        if not w.busy:
            break
    assert (r / "Content/Paks/A_P.pak").exists()
    d.close(); w.close()


def test_server_crash_finder_window(env, app, tmp_path, monkeypatch):
    import functools
    from containment.ui import Window
    from containment import features_ui as F, server as SV, serverfind, panel as P
    import test_features as T
    from test_serverfind import FakePanel
    monkeypatch.setenv("NO_PROXY", "127.0.0.1"); monkeypatch.setenv("no_proxy", "127.0.0.1")
    a, b, c = T.three(env)
    for x in (a, c):
        env.m.set_enabled(x, True)
    r = T.server(tmp_path); s = SV.add_server(env.m, r)
    fake = FakePanel(r, crashes_with=lambda paks: "C_P.pak" in paks)
    monkeypatch.setattr(serverfind, "find", functools.partial(serverfind.find, settle=0, poll=0.01))
    w = Window(env.m); w.show()
    pd = F.PanelDialog(F.ServersDialog(w), s)
    pd.url.setText(fake.url); pd.key.setText("good"); pd.ident.setText("1fc526ca")
    pd.test()
    for _ in range(100):
        app.processEvents(); time.sleep(0.02)
        if s.get("panel"):
            break
    assert s["panel"]["id"] == "1fc526ca" and P.load(env.m.data, s).key == "good"
    d = F.ServerFinderDialog(F.ServersDialog(w), s, P.load(env.m.data, s)); d.show()
    for _ in range(300):
        app.processEvents(); time.sleep(0.02)
        if d.over:
            break
    assert d.run.culprit == c.id and d.b_out.isVisibleTo(d), "\n".join(d.run.notes)
    d.wrap_up(True)
    for _ in range(200):
        app.processEvents(); time.sleep(0.02)
        if fake.state == "running" and c.id in s.get("skip", []):
            break
    assert c.id in s["skip"] and not (r / "Content/Paks/C_P.pak").exists() and fake.state == "running"
    for _ in range(50):
        app.processEvents(); time.sleep(0.02)
    assert not d.isVisible()  # it closes by itself when done
    w.close()


def test_log_copy_button(env, app, monkeypatch):
    from PySide6.QtWidgets import QApplication, QDialog, QPushButton
    from containment.ui import Window
    w = Window(env.m)
    seen = {}

    def fake_exec(d):
        b = next(x for x in d.findChildren(QPushButton) if x.text() == "Copy all")
        b.click()
        seen["copied"] = QApplication.clipboard().text()
        return 0
    monkeypatch.setattr(QDialog, "exec", fake_exec)
    w.text_dialog("UE4SS log", "line one\nline two")
    assert seen["copied"] == "line one\nline two"
    w.close()


def test_import_mod_pack_from_window(env, app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from containment.ui import Window
    from containment import features_ui as F, share
    from containment.core import Manager
    import test_features as T
    a, b, c = T.three(env)
    for x in (a, b):
        env.m.set_enabled(x, True)
    pack = tmp_path / "Default.containment.zip"
    share.save_pack(env.m, "Default", pack)
    for x in (a, b):  # the two pretend PCs share one game folder
        env.m.set_enabled(x, False)
    f = Manager(tmp_path / "friend", env.home)
    w = Window(f); w.show()
    said = []
    monkeypatch.setattr(w, "error", lambda t: said.append(("error", t)))
    monkeypatch.setattr(w, "say", lambda t: said.append(("say", t)))
    monkeypatch.setattr(w, "ask", lambda *a, **k: said.append(("ask", a[:2])) or False)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(pack), ""))
    monkeypatch.setattr(F.ImportDialog, "exec", lambda self: 1)  # accepts the suggested name
    w.import_list()
    for _ in range(200):
        app.processEvents(); time.sleep(0.02)
        if len(f.mods) == 2 and all(x.enabled for x in f.mods) and any("Switched" in str(t) for _, t in said):
            break
    assert {x.name for x in f.mods} == {"Alpha", "Bravo"} and all(x.enabled for x in f.mods), said
    assert f.profile == "Default (shared)" and f.profiles["Default"]["mods"] == []  # their own profile untouched
    w.close()
