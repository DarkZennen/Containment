"""The window."""
from __future__ import annotations

import os
import socket
import json
import subprocess
import sys
import time
from collections import deque
from html import escape
from pathlib import Path

from PySide6.QtCore import QObject, QSize, QSocketNotifier, QStandardPaths, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (QScrollArea, QApplication, QSizePolicy, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QButtonGroup, QCheckBox, QComboBox, QInputDialog, QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from . import __version__, logo, nexus, steam
from .browse import AccountDialog, BrowsePage
from .review import ReviewDialog
from . import backups, bisect, profiles, share, sides, updater
from .update_ui import UpdateDialog, WhatsNewDialog
from .features_ui import size_text, BackupsDialog, ConfigDialog, ImportDialog, LinkDialog, ServersDialog
from .sessions import Tracker
from .sessions_ui import SessionsDialog
from .logs import log, setup as setup_logging
from . import scan as scanner
from .core import ARCHIVES, BUILTIN, PAKS, Manager, Mod, Origin, parse_name
from .steam import APP_ID, Problem
from .widgets import copy_button, FlowLayout, FitDialog, AMBER, DIM, GREEN, INK, PANEL, QSS, RAISED, RED, TEXT, Elide, Switch

def app_icon(size=256) -> QIcon:
    return logo.icon(size)


def clean_env() -> dict:
    """Environment for host programs, without the AppImage's own settings."""
    e = dict(os.environ)
    for k in ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "PYTHONHOME", "PYTHONPATH", "LD_LIBRARY_PATH",
              "APPDIR", "APPIMAGE", "ARGV0", "OWD", "CONTAINMENT_7ZZ"):
        e.pop(k, None)
    if "CONTAINMENT_HOST_LD" in e:
        e["LD_LIBRARY_PATH"] = e.pop("CONTAINMENT_HOST_LD")
    return e


def open_external(target: str):
    try:
        subprocess.Popen(["xdg-open", target], env=clean_env(), start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        QDesktopServices.openUrl(QUrl.fromUserInput(target))


class Station(QFrame):
    """One prerequisite: a light, what it is, its state, and the fix."""
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("panel")
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 11, 12, 11)
        h.setSpacing(11)
        self.lamp = QLabel()
        self.lamp.setFixedSize(10, 10)
        v = QVBoxLayout()
        v.setSpacing(1)
        t = QLabel(title)
        t.setStyleSheet("font-weight:600")
        self.state = Elide("", "small")
        v.addWidget(t)
        v.addWidget(self.state)
        self.btn = QPushButton()
        h.addWidget(self.lamp)
        h.addLayout(v, 1)
        h.addWidget(self.btn)

    def show_state(self, level: str, text: str, action: str, primary=False):
        c = {"ok": GREEN, "warn": AMBER, "bad": RED, "off": DIM}[level]
        self.lamp.setStyleSheet(f"background:{c}; border-radius:5px")
        self.state.set(text)
        self.btn.setText(action)
        self.btn.setObjectName("primary" if primary else "")
        self.btn.style().unpolish(self.btn)
        self.btn.style().polish(self.btn)


class Row(QWidget):
    def __init__(self, win: "Window", m: Mod):
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 9, 14, 9)
        h.setSpacing(13)
        sw = Switch(m.enabled, f"Enable {m.name}")
        sw.clicked.connect(lambda on: win.toggle(m, on))
        v = QVBoxLayout()
        v.setSpacing(1)
        a = Elide(m.name)
        a.set(m.name)
        a.setStyleSheet("font-weight:600" if m.enabled else f"font-weight:600; color:{DIM}")
        b = Elide("", "small")
        parts = win.m.parts(m)
        on_parts = sum(on for *_x, on in parts)
        b.set(" · ".join(x for x in (m.kind, f"v{m.version}" if m.version else "",
                                     f"{on_parts} of {len(parts)} parts on" if parts and on_parts < len(parts)
                                     else "") if x))
        v.addWidget(a)
        v.addWidget(b)
        h.addWidget(sw)
        h.addLayout(v, 1)
        if m.update:
            u = QPushButton("Update" + (f" to v{m.update['version']}" if m.update.get("version") else ""))
            u.setStyleSheet("padding:4px 10px; font-size:13px")
            u.setEnabled(not win.getting(m.update["id"]))
            u.clicked.connect(lambda: win.update_mod(m))
            h.addWidget(u)
        word, col = win.mod_state(m)
        s = QLabel(word)
        s.setStyleSheet(f"color:{col}; font-size:13px")
        h.addWidget(s)


class Worker(QThread):
    progress = Signal(int, int)
    ok = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent: QObject):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            self.ok.emit(self.fn(self.progress.emit))
        except Problem as e:
            log.warning("%s", e)
            self.failed.emit(str(e))
        except Exception as e:  # shown rather than swallowed
            log.exception("Unexpected error")
            self.failed.emit(f"Something unexpected went wrong ({type(e).__name__}: {e}).")


class Window(QWidget):
    def __init__(self, mgr: Manager):
        super().__init__()
        self.m, self.busy, self.worker, self.latest = mgr, False, None, None
        self.logs = None
        self.played = 0.0
        self.env, self.exe = clean_env(), os.environ.get("APPIMAGE", "")
        self.nx = nexus.Nexus(mgr.data)
        self.log_file = setup_logging(mgr.data)
        self.tracker = Tracker(mgr)
        self.tasks: set[Worker] = set()
        self.queue: deque = deque()      # downloads waiting their turn
        self.imports: deque = deque()    # finished downloads to add
        self.active_dl: int | None = None
        self.watching: dict[int, tuple[nexus.Watcher, str, nexus.File]] = {}
        self.setObjectName("root")
        self.setWindowTitle("Containment")
        self.setAcceptDrops(True)
        self.resize(1060, 700)
        self.setMinimumSize(820, 540)
        out = QVBoxLayout(self)
        out.setContentsMargins(18, 16, 18, 14)
        out.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(12)
        mark = logo.Logo(42)
        t = QVBoxLayout()
        t.setSpacing(0)
        h1 = QLabel("Containment")
        h1.setObjectName("h1")
        sub = QLabel("Mods for Abiotic Factor on Linux")
        sub.setObjectName("small")
        t.addWidget(h1)
        t.addWidget(sub)
        self.master = Switch(True, "Mods active in game")
        self.master.clicked.connect(self.toggle_master)
        self.master_lbl = QLabel()
        self.play = QPushButton("Play")
        self.play.setObjectName("primary")
        self.play.setMinimumWidth(104)
        self.play.clicked.connect(self.launch)
        more = QToolButton()
        more.setText("More")
        more.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(more)
        for label, fn in (("Edit config files…", self.configs), ("World backups…", self.backups),
                          ("Dedicated servers…", self.servers), (None, None),
                          ("Game sessions and crash reports…", self.sessions), ("Find the crashing mod…", self.start_bisect),
                          (None, None), ("Import a mod list…", self.import_list), ("Share this profile…", self.share_profile),
                          (None, None), ("Nexus account…", self.account),
                          ("Check mods installed by hand…", self.review), ("Change game folder…", self.pick_game),
                          (None, None), ("Open UE4SS log", self.show_log),
                          ("Open Containment log", lambda: open_external(str(self.log_file))),
                          ("Open UE4SS mods folder", lambda: self.open_dir("Binaries", "Win64", "ue4ss", "Mods")),
                          ("Open Paks folder", lambda: self.open_dir("Content", "Paks")),
                          ("Open mod library", lambda: open_external(str(self.m.library))),
                          (None, None), ("Install UE4SS from a file…", self.ue4ss_file), ("Remove UE4SS…", self.ue4ss_remove),
                          (None, None), ("What's new", self.whats_new),
                          ("Check for Containment updates…", lambda: self.app_update_check(True)), ("About", self.about)):
            menu.addAction(label, fn) if label else menu.addSeparator()
        more.setMenu(menu)
        top.addWidget(mark)
        top.addLayout(t, 1)
        top.addWidget(self.master_lbl)
        top.addWidget(self.master)
        top.addSpacing(8)
        top.addWidget(more)
        top.addWidget(self.play)
        out.addLayout(top)

        tabs, grp = QHBoxLayout(), QButtonGroup(self)
        tabs.setSpacing(0)
        self.stack = QStackedWidget()
        self.tabs = []
        for i, label in enumerate(("Installed", "Browse Nexus")):
            b = QPushButton(label)
            b.setObjectName("tab")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.clicked.connect(lambda _=0, i=i: self.go(i))
            grp.addButton(b)
            tabs.addWidget(b)
            self.tabs.append(b)
        tabs.addStretch()
        out.addLayout(tabs)
        outer, home = out, QWidget()
        out = QVBoxLayout(home)
        out.setContentsMargins(0, 0, 0, 0)
        out.setSpacing(12)

        st = QHBoxLayout()
        st.setSpacing(10)
        self.s_game, self.s_ue, self.s_lo = Station("Game"), Station("UE4SS loader"), Station("Proton launch option")
        self.s_game.btn.clicked.connect(self.game_action)
        self.s_ue.btn.clicked.connect(self.ue4ss_action)
        self.s_lo.btn.clicked.connect(self.launch_option)
        for s in (self.s_game, self.s_ue, self.s_lo):
            st.addWidget(s, 1)
        out.addLayout(st)

        split = QSplitter()
        split.setHandleWidth(10)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(10)
        bar = QHBoxLayout()
        self.prof = QComboBox()
        self.prof.setMinimumWidth(150)
        self.prof.setToolTip("Profile: which mods are on, with their own mod settings")
        self.prof.activated.connect(self.pick_profile)
        pm = QToolButton()
        pm.setText("Profiles")
        pm.setPopupMode(QToolButton.InstantPopup)
        pmenu = QMenu(pm)
        pmenu.addAction("New profile…", lambda: self.new_profile(False))
        pmenu.addAction("Copy this profile…", lambda: self.new_profile(True))
        pmenu.addAction("Rename…", self.rename_profile)
        pmenu.addAction("Profile options…", self.profile_options)
        pmenu.addAction("Delete…", self.delete_profile)
        pmenu.addSeparator()
        pmenu.addAction("Share this profile…", self.share_profile)
        pmenu.addAction("Import a mod list…", self.import_list)
        pm.setMenu(pmenu)
        self.prof_btn = pm
        bar.addWidget(self.prof)
        bar.addWidget(pm)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter mods")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.fill)
        add = QPushButton("Add mods…")
        am = QMenu(add)
        am.addAction("From files…", self.pick_files)
        am.addAction("From a folder…", self.pick_folder)
        add.setMenu(am)
        self.upd = QPushButton("Check for updates")
        self.upd.clicked.connect(lambda: self.check_updates(True))
        bar.addStretch(1)
        right = FlowLayout()
        right.addWidget(self.upd)
        right.addWidget(add)
        holder = QWidget()
        holder.setLayout(right)
        holder.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        bar.addWidget(holder)
        lv.addLayout(bar)
        lv.addWidget(self.search)
        self.crash = QFrame()
        self.crash.setObjectName("panel")
        self.crash.setStyleSheet(f"QFrame#panel {{ border-color:{RED}; }}")
        ch = QHBoxLayout(self.crash)
        ch.setContentsMargins(14, 9, 10, 9)
        self.crash_text = QLabel()
        self.crash_text.setWordWrap(True)
        cv, cd = QPushButton("View report"), QPushButton("Dismiss")
        cv.setObjectName("primary")
        cv.clicked.connect(lambda: self.sessions(self.crash_id))
        cd.clicked.connect(self.dismiss_crash)
        ch.addWidget(self.crash_text, 1)
        ch.addWidget(cd)
        ch.addWidget(cv)
        self.crash.hide()
        self.crash_id = ""
        lv.addWidget(self.crash)
        self.ub = QFrame()
        self.ub.setObjectName("panel")
        self.ub.setStyleSheet(f"QFrame#panel {{ border-color:{GREEN}; }}")
        uh = QHBoxLayout(self.ub)
        uh.setContentsMargins(14, 9, 10, 9)
        self.ub_text = QLabel()
        self.ub_text.setWordWrap(True)
        u1, u2, u3 = QPushButton("Later"), QPushButton("What's new"), QPushButton("Update")
        u3.setObjectName("primary")
        u1.clicked.connect(self.hide_update_banner)
        u2.clicked.connect(self.show_update)
        u3.clicked.connect(self.show_update)
        self.ub_go = u3
        uh.addWidget(self.ub_text, 1)
        for b in (u1, u2, u3):
            uh.addWidget(b)
        self.ub.hide()
        lv.addWidget(self.ub)
        self.gb = QFrame()
        self.gb.setObjectName("panel")
        self.gb.setStyleSheet(f"QFrame#panel {{ border-color:{AMBER}; }}")
        gh = QHBoxLayout(self.gb)
        gh.setContentsMargins(14, 9, 10, 9)
        self.gb_text = QLabel()
        self.gb_text.setWordWrap(True)
        g1, g2, g3 = QPushButton("Check UE4SS"), QPushButton("Check mod updates"), QPushButton("Dismiss")
        g1.clicked.connect(self.ue4ss_action)
        g2.clicked.connect(lambda: self.check_updates(True))
        g3.clicked.connect(self.ack_build)
        gh.addWidget(self.gb_text, 1)
        for b in (g3, g2, g1):
            gh.addWidget(b)
        self.gb.hide()
        lv.addWidget(self.gb)
        self.bis = QFrame()
        self.bis.setObjectName("panel")
        self.bis.setStyleSheet(f"QFrame#panel {{ border-color:{AMBER}; }}")
        bv = QVBoxLayout(self.bis)
        bv.setContentsMargins(14, 10, 10, 10)
        self.bis_text = QLabel()
        self.bis_text.setWordWrap(True)
        self.bis.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        br = QHBoxLayout()
        self.bis_crash, self.bis_fine, self.bis_stop = QPushButton("It crashed"), QPushButton("It worked fine"), QPushButton("Stop")
        self.bis_crash.clicked.connect(lambda: self.bisect_answer(True))
        self.bis_fine.clicked.connect(lambda: self.bisect_answer(False))
        self.bis_stop.clicked.connect(self.stop_bisect)
        self.bis_parts = QPushButton("Narrow down to a part")
        self.bis_parts.clicked.connect(self.bisect_parts)
        br.addStretch()
        for b in (self.bis_stop, self.bis_parts, self.bis_fine, self.bis_crash):
            br.addWidget(b)
        bv.addWidget(self.bis_text)
        bv.addLayout(br)
        self.bis.hide()
        lv.addWidget(self.bis)
        self.banner = QFrame()
        self.banner.setObjectName("panel")
        self.banner.setStyleSheet(f"QFrame#panel {{ border-color:{AMBER}; }}")
        bh = QHBoxLayout(self.banner)
        bh.setContentsMargins(14, 9, 10, 9)
        self.banner_text = QLabel()
        self.banner_text.setWordWrap(True)
        rv = QPushButton("Review")
        rv.setObjectName("primary")
        rv.clicked.connect(self.review)
        bh.addWidget(self.banner_text, 1)
        bh.addWidget(rv)
        self.banner.hide()
        lv.addWidget(self.banner)
        self.list = QListWidget()
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.currentItemChanged.connect(lambda *_: self.details())
        self.empty = QLabel()
        self.empty.setObjectName("dim")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setParent(self.list.viewport())
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents)
        lv.addWidget(self.list, 1)
        split.addWidget(left)

        side = QFrame()
        side.setObjectName("panel")
        sl = QVBoxLayout(side)
        sl.setContentsMargins(1, 1, 1, 1)
        # Everything scrolls together when it doesn't fit, so text is never squeezed or cut off.
        d_scroll = QScrollArea()
        d_scroll.setWidgetResizable(True)
        d_scroll.setFrameShape(QFrame.NoFrame)
        d_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        d_scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        inner = QWidget()
        d_scroll.setWidget(inner)
        sl.addWidget(d_scroll)
        self.d_scroll = d_scroll
        sv = QVBoxLayout(inner)
        sv.setContentsMargins(17, 15, 17, 15)
        sv.setSpacing(9)
        self.d_name = QLabel()
        self.d_name.setObjectName("h2")
        self.d_name.setWordWrap(True)
        self.d_info = QLabel()
        self.d_info.setObjectName("dim")
        self.d_info.setWordWrap(True)
        self.d_side = QComboBox()
        self.d_side.setToolTip("Where this mod needs to be installed. Server sync uses this to leave out mods that "
                               "only matter on players' PCs.")
        self.d_side.activated.connect(self.set_side)
        self.d_side_note = QLabel()
        self.d_side_note.setObjectName("small")
        self.d_side_note.setWordWrap(True)
        self.d_side_note.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.d_merge = QFrame()
        self.d_merge.setObjectName("panel")
        self.d_merge.setStyleSheet(f"QFrame#panel {{ border-color:{AMBER}; }}")
        mh = QHBoxLayout(self.d_merge)
        mh.setContentsMargins(12, 8, 8, 8)
        self.d_merge_text = QLabel()
        self.d_merge_text.setWordWrap(True)
        self.d_merge_btn = QPushButton("Merge")
        self.d_merge_btn.setObjectName("primary")
        self.d_merge_btn.clicked.connect(self.merge_current)
        mh.addWidget(self.d_merge_text, 1)
        mh.addWidget(self.d_merge_btn, 0, Qt.AlignVCenter)
        self.d_merge.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.d_parts_lab = QLabel("Parts")
        self.d_parts_lab.setStyleSheet("font-weight:600")
        self.d_parts = QWidget()
        self.d_parts_v = QVBoxLayout(self.d_parts)
        self.d_parts_v.setContentsMargins(0, 0, 0, 0)
        self.d_parts_v.setSpacing(4)
        self.d_files = QPlainTextEdit()
        self.d_files.setReadOnly(True)
        self.d_files.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.d_files.setStyleSheet("font-family:monospace; font-size:12px;")
        self.d_fix = QPushButton("Put missing files back")
        self.d_fix.clicked.connect(lambda: self.act(lambda: self.m.repair(self.current()), "Files restored."))
        self.d_nexus = QPushButton("Nexus page")
        self.d_nexus.clicked.connect(lambda: open_external(nexus.mod_url(self.current().nexus_id)))
        self.d_open = QPushButton("Open files")
        self.d_open.clicked.connect(lambda: open_external(str(self.m.library / self.current().id / "files")))
        self.d_link = QPushButton("Link to Nexus…")
        self.d_link.clicked.connect(lambda: self.link(self.current()))
        self.d_cfg = QPushButton("Settings")
        self.d_cfg.clicked.connect(lambda: self.configs(f"Mod: {self.current().name}"))
        self.d_del = QPushButton("Remove…")
        self.d_del.setObjectName("danger")
        self.d_del.clicked.connect(self.remove)
        row = FlowLayout()  # wraps instead of squashing labels in a narrow window
        for b in (self.d_open, self.d_nexus, self.d_link, self.d_cfg, self.d_del):
            row.addWidget(b)
        sv.addWidget(self.d_name)
        sv.addWidget(self.d_info)
        sr = QHBoxLayout()
        self.d_side_lab = QLabel("Where it goes")
        sr.addWidget(self.d_side_lab)
        sr.addWidget(self.d_side, 1)
        sv.addLayout(sr)
        sv.addWidget(self.d_side_note)
        sv.addWidget(self.d_merge)
        sv.addWidget(self.d_parts_lab)
        sv.addWidget(self.d_parts)
        sv.addWidget(self.d_fix, 0, Qt.AlignLeft)
        sv.addWidget(self.d_files, 1)
        sv.addLayout(row)
        sv.addStretch(0)
        # Text keeps its full height; the file list gives way instead.
        self.d_info.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.d_name.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.d_files.setMinimumHeight(90)
        self.side = side
        split.addWidget(side)
        split.setSizes([620, 400])
        split.setChildrenCollapsible(False)
        out.addWidget(split, 1)
        self.stack.addWidget(home)
        self.browse = BrowsePage(self)
        self.stack.addWidget(self.browse)
        out = outer
        out.addWidget(self.stack, 1)

        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        out.addWidget(self.bar)
        self.msg = Elide("", "small")
        out.addWidget(self.msg)

        QShortcut(QKeySequence.Find, self, lambda: (self.browse.q if self.stack.currentIndex() else self.search).setFocus())
        QShortcut(QKeySequence.Open, self, self.pick_files)
        QShortcut(QKeySequence(Qt.Key_F5), self, self.refresh)
        self.refresh()
        self.timer = QTimer(self, interval=4000, timeout=lambda: (self.stations(), self.watch_game()))
        self.timer.start()
        self.watch_timer = QTimer(self, interval=2000, timeout=self.poll_watchers)
        for p in (mgr.data / "downloads").glob(".containment-*.part"):  # from a run that was cut short
            p.unlink(missing_ok=True)
        try:
            self.tracker.catch_up()
        except OSError as e:
            log.warning("Couldn't read the last game's logs: %s", e)
        self.update_crash()
        if time.time() - self.nx.checked > 6 * 3600:
            QTimer.singleShot(1500, lambda: self.check_updates(False))
        # Containment's own updates: checked shortly after start, then twice a day.
        self.updating, self.app_rel, self.app_installed = False, None, None
        QTimer.singleShot(3000, lambda: self.app_update_check(False))
        QTimer.singleShot(5000, lambda: self.learn_sides())  # where-it-goes guesses for new or changed mods
        self.app_timer = QTimer(self, interval=12 * 3600 * 1000, timeout=lambda: self.app_update_check(False))
        self.app_timer.start()
        if (img := updater.running_appimage()):
            img.with_name(img.name + ".update-download").unlink(missing_ok=True)
        seen = mgr.extra.get("seen_version", "")
        if seen != __version__:
            mgr.extra["seen_version"] = __version__
            mgr.save()
            if seen and updater.is_newer(__version__, seen):  # just updated: show what changed
                QTimer.singleShot(900, lambda: WhatsNewDialog(self, seen).open())

    # ---- Containment's own updates
    def app_update_check(self, manual: bool):
        if not manual and not self.m.extra.get("update_checks", True):
            return
        if self.app_installed:
            return self.show_update() if manual else None

        def ok(rel):
            if rel is None:
                if manual:
                    self.say(f"Containment {__version__} is the newest version.")
                return
            self.app_rel = rel
            if manual:
                return self.show_update()
            if self.m.extra.get("update_skip") == rel.version:
                return
            self.ub_text.setText(f"<b>Containment {rel.version} is available.</b> You have {__version__}.")
            self.ub_go.setText("Update" if updater.running_appimage() else "Download")
            self.ub.show()
            QTimer.singleShot(0, self.fit_banners)

        def bad(e):
            log.info("Update check: %s", e)
            if manual:
                self.error(e)
        if manual:
            self.say("Checking GitHub for a newer Containment…")
        self.background(lambda _p: updater.check(), ok, bad)

    def show_update(self):
        if self.app_installed:
            rel, path = self.app_installed
            if self.ask("Restart Containment", f"Containment {rel.version} is installed. Restart now to start "
                        "using it?", "Restart now"):
                self.restart_into(path)
            return
        if self.app_rel:
            UpdateDialog(self, self.app_rel).exec()

    def hide_update_banner(self):
        self.ub.hide()

    def update_ready(self, rel, path):
        self.app_installed = (rel, path)
        self.ub_text.setText(f"<b>Containment {rel.version} is installed.</b> Restart to start using it.")
        self.ub_go.setText("Restart now")
        self.ub.show()
        log.info("Updated Containment to %s at %s", rel.version, path)

    def restart_into(self, path):
        if self.busy or self.active_dl is not None or self.queue:
            return self.error("Wait for the current download or change to finish, then restart.")
        srv = getattr(self, "_server", None)
        if srv:  # let the new copy take over single-instance handling
            srv[1].setEnabled(False)
            srv[0].close()
            Path(_socket_path()).unlink(missing_ok=True)
        try:
            subprocess.Popen([str(path)], env=clean_env(), cwd=str(Path.home()), start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            return self.error(f"Couldn't start the new version ({e}). Open Containment again yourself.")
        QApplication.quit()

    def whats_new(self):
        WhatsNewDialog(self).exec()

    # ---- helpers
    def say(self, t):
        first = (t or "").strip().split("\n", 1)[0]
        self.msg.set(first)
        self.msg.setToolTip(t if t != first else "")

    def error(self, t):
        self.say(t)
        b = QMessageBox(QMessageBox.NoIcon, "Containment", t, QMessageBox.Ok, self)
        b.exec()

    def ask(self, title, text, yes) -> bool:
        b = QMessageBox(QMessageBox.NoIcon, title, text, parent=self)
        y = b.addButton(yes, QMessageBox.AcceptRole)
        c = b.addButton("Cancel", QMessageBox.RejectRole)
        b.setDefaultButton(c)
        b.setEscapeButton(c)
        b.exec()
        return b.clickedButton() is y

    def act(self, fn, done=""):
        """Run a library action off the UI thread; pak files can be large."""
        self.run(lambda _p: fn(), lambda _r: self.say(done))

    def run(self, fn, ok):
        if self.busy:
            self.refresh()
            return
        self.busy = True
        self.bar.setRange(0, 0)
        self.bar.show()
        for w in (self.list, self.side, self.play, self.master, self.s_game.btn, self.s_ue.btn):
            w.setEnabled(False)
        w = self.worker = Worker(fn, self)
        result = []
        w.progress.connect(lambda d, t: (self.bar.setRange(0, max(t, 1)), self.bar.setValue(d)))
        w.ok.connect(lambda r: result.append(("ok", r)))
        w.failed.connect(lambda e: result.append(("bad", e)))

        def finish():
            self.busy = False
            self.bar.hide()
            for x in (self.list, self.side, self.play, self.master, self.s_game.btn, self.s_ue.btn):
                x.setEnabled(True)
            self.refresh()
            how, val = result[0]
            ok(val) if how == "ok" else self.error(val)
            self.pump()
        w.finished.connect(finish)
        w.start()

    def background(self, fn, ok, bad=lambda e: None, progress=None):
        """Network work that shouldn't block the window."""
        w = Worker(fn, self)
        res = []
        w.ok.connect(lambda r: res.append((ok, r)))
        w.failed.connect(lambda e: res.append((bad, e)))
        if progress:
            w.progress.connect(progress)

        def finish():
            self.tasks.discard(w)
            w.deleteLater()
            for f, v in res:
                f(v)
        w.finished.connect(finish)
        self.tasks.add(w)
        w.start()

    # ---- Nexus
    def go(self, i):
        self.tabs[i].setChecked(True)
        self.stack.setCurrentIndex(i)
        if i:
            self.browse.opened()

    def open_url(self, u):
        open_external(u)

    def account(self, why=""):
        AccountDialog(self, why if isinstance(why, str) else "").exec()

    def getting(self, file_id: int) -> bool:
        return file_id in self.watching or file_id == self.active_dl or any(q[1] == file_id for q in self.queue)

    def changed(self):
        self.fill()
        self.browse.refresh_marks()

    def get_file(self, mod_name: str, f: nexus.File):
        if self.getting(f.id):
            return
        if self.nx.key and self.nx.premium:
            return self.enqueue(f.mod_id, f.id, None, mod_name, f)
        links = bool(self.nx.key) and nexus.handler(self.env) == nexus.ENTRY
        folder = Path(QStandardPaths.writableLocation(QStandardPaths.DownloadLocation) or Path.home() / "Downloads")
        self.watching[f.id] = (nexus.Watcher(folder, f), mod_name, f)
        self.watch_timer.start()
        open_external(nexus.file_url(f.mod_id, f.id, links))
        self.say(f"Start the download in your browser. {mod_name} will be added when it finishes"
                 + ("." if links else f" in {folder}."))
        self.changed()

    def poll_watchers(self):
        stop = []
        for fid, (w, name, f) in self.watching.items():
            if p := w.poll():
                self.imports.append((p, self._origin(name, f), False))
                stop.append(fid)
            elif w.expired:
                stop.append(fid)
        for fid in stop:
            del self.watching[fid]
        if not self.watching:
            self.watch_timer.stop()
        if stop:
            self.changed()
            self.pump()

    @staticmethod
    def _origin(name: str, f: nexus.File) -> Origin:
        return Origin(f.mod_id, f.id, name, f.name, f.version, f.date, f.category == "MAIN")

    def enqueue(self, mod_id, file_id, link, name="", f=None):
        self.queue.append((mod_id, file_id, link, name, f))
        self.pump()
        self.changed()

    def pump(self):
        """Run the next download, and add finished ones to the library."""
        if self.imports and not self.busy:
            p, origin, ours = self.imports.popleft()

            def work(_p):
                try:
                    return self.m.add(p, origin)
                finally:
                    if ours:
                        p.unlink(missing_ok=True)

            def done(mod):
                QTimer.singleShot(0, self.learn_sides)
                if mod and (dups := self.m.duplicates(mod)):
                    QTimer.singleShot(0, lambda: self.offer_merge(mod, dups))
                self.say(f"{mod.name} is ready. Switch it on under Installed." if mod and not mod.enabled else
                         f"{mod.name} is updated." if mod else "UE4SS is installed.")
                self.browse.refresh_marks()
            return self.run(work, done)
        if self.queue and self.active_dl is None:
            mod_id, fid, link, name, f = self.queue.popleft()
            self.active_dl = fid

            def work(progress):
                file = f or self.nx.file(mod_id, fid)
                title = name or self.nx.info(mod_id)["name"]
                d = self.m.data / "downloads"
                d.mkdir(exist_ok=True)
                return self.nx.download(file, d, link, progress), self._origin(title, file)

            def end():
                self.active_dl = None
                if not self.busy:
                    self.bar.hide()

            def ok(res):
                end()
                self.imports.append((*res, True))
                self.changed()
                self.pump()

            def bad(e):
                end()
                self.changed()
                self.error(e)
                self.pump()

            def prog(done, total):
                if not self.busy:
                    self.bar.show()
                    self.bar.setRange(0, 1000)
                    self.bar.setValue(int(1000 * done / max(total, 1)))
            self.say(f"Downloading {name or 'from Nexus'}…")
            self.background(work, ok, bad, prog)

    def check_updates(self, loud):
        def after():
            self.learn_sides(lambda: self._check_updates(loud))
        if self.nx.key:
            return self.auto_link(after)
        after()

    def learn_sides(self, then=lambda: None):
        """Read where each Nexus-linked mod goes (players, server or both) from
        its mod page. Each page is read once per link."""
        if getattr(self, "_learning", False):
            return then()
        todo = [m for m in self.m.mods if m.kind != "UE4SS loader" and (
            (m.nexus_id and m.side_checked != m.nexus_id) or m.side_guess_stamp != self.m.guess_stamp(m))]
        if not todo:
            return then()

        def work(_p):
            out = []
            for m in todo:
                said, category = None, self.m.extra.get("categories", {}).get(m.nexus_id, "")
                if m.nexus_id and m.side_checked != m.nexus_id:
                    try:
                        info = self.nx.info(int(m.nexus_id))
                        text = nexus.plain(f"{info.get('summary') or ''}\n{info.get('description') or ''}")
                        said = sides.detect(text)
                        category = (info.get("modCategory") or {}).get("name") or ""
                    except (Problem, ValueError):
                        pass
                out.append((m, m.nexus_id, said, category))
            return out

        self._learning = True

        def ok(res):
            self._learning = False
            cats = self.m.extra.setdefault("categories", {})
            for m, nid, said, category in res:
                if m.nexus_id != nid:
                    continue
                if said is not None:
                    m.side_auto, m.side_note, m.side_checked = *said, nid
                if category and nid:
                    cats[nid] = category
                try:
                    self.m.guess_side(m, category)
                except OSError:
                    pass
            self.m.save()
            self.details()
            then()
        self.background(work, ok, lambda _e: then())

    def auto_link(self, then=lambda: None):
        """Find the Nexus page of mods added from the game folder or a file, by
        name. Each mod is looked up once; a link is only made when exactly one
        Nexus mod fits."""
        tried = self.m.extra.setdefault("link_tried", [])
        todo = [m for m in self.m.mods if not m.nexus_id and m.kind != "UE4SS loader" and m.id not in tried
                and m.name.lower().replace(" ", "") not in BUILTIN]
        if not todo:
            return then()
        from .browse import guess_file, only_match

        def work(_p):
            found = []
            for m in todo:
                try:
                    hit = only_match(m, self.nx.search(m.name, "endorsements", 0, 10)[0])
                    if hit and (f := guess_file(m, self.nx.files(hit["modId"]))):
                        found.append((m, hit, f))
                except Problem:
                    pass
            return found

        def ok(found):
            tried.extend(m.id for m in todo)
            for m, hit, f in found:
                if not m.nexus_id:
                    self.link_to(m, hit, f, quiet=True, recheck=False)
            self.m.save()
            if found:
                names = ", ".join(m.name for m, _h, _f in found)
                self.say(f"Linked {names} to Nexus so {'they get' if len(found) > 1 else 'it gets'} update checks. "
                         "If one is wrong, use Change Nexus link under Installed.")
                self.changed()
            then()
        self.background(work, ok, lambda _e: (setattr(self, "_learning", False), then()))

    def _check_updates(self, loud):
        known = [m for m in self.m.mods if m.nexus_id]
        if not known:
            if loud:
                self.say("None of your mods came from Nexus, so there's nothing to check.")
            return
        self.upd.setEnabled(False)
        self.upd.setText("Checking…")
        args = [(m.id, int(m.nexus_id), m.file_id, m.uploaded, m.file_name or m.name, m.version) for m in known]
        was = {m.id: (m.file_id, m.uploaded, m.version) for m in known}

        def end():
            self.upd.setEnabled(True)
            self.upd.setText("Check for updates")

        def ok(res):
            end()
            for m in self.m.mods:
                if m.id in res and was[m.id] == (m.file_id, m.uploaded, m.version):
                    f = res[m.id]
                    m.update = {k: getattr(f, k) for k in nexus.File.__dataclass_fields__} if f else {}
            self.m.save()
            self.nx.checked = time.time()
            self.nx.save()
            n = sum(bool(m.update) for m in self.m.mods)
            self.fill()
            if n or loud:
                self.say(f"{n} mod{'s have' if n > 1 else ' has'} an update." if n else "Your Nexus mods are up to date.")
        self.background(lambda _p: self.nx.check(args), ok, lambda e: (end(), loud and self.error(e)))

    def update_mod(self, m: Mod):
        f = nexus.File(**m.update)
        self.get_file(m.name if f.category == "MAIN" else m.name.rsplit(" – ", 1)[0], f)

    def receive(self, args: list[str]):
        """Links and files passed on the command line or by a second launch."""
        paths = []
        for a in args:
            if not a.lower().startswith("nxm:"):
                paths.append(Path(a))
                continue
            link = nexus.parse_nxm(a)
            if link and link.domain == nexus.DOMAIN:
                if not self.nx.key:
                    self.account("To use “Mod manager download” links, connect your Nexus account first.")
                    if not self.nx.key:
                        continue
                self.watching.pop(link.file_id, None)
                if not self.getting(link.file_id):
                    self.enqueue(link.mod_id, link.file_id, link)
            elif link or not a.lower().startswith(f"nxm://{nexus.DOMAIN}/"):
                if not nexus.forward(self.nx, a, self.env):
                    self.error("That Nexus link is for another game, and no other app was handling those links before.")
            else:
                self.error("Containment can't install Nexus collections, only single mods.")
        if paths:
            self.add_paths(paths)
        self.showNormal() if self.isMinimized() else None
        self.raise_()
        self.activateWindow()

    def current(self) -> Mod | None:
        it = self.list.currentItem()
        return next((m for m in self.m.mods if it and m.id == it.data(Qt.UserRole)), None)

    def mod_state(self, m: Mod):
        if not m.enabled:
            return "Off", DIM
        if not self.m.active:
            return "Paused", DIM
        if not m.files or self.m.missing(m):
            return "Files missing", RED
        if "UE4SS" in m.kind and not self.m.ue4ss_installed():
            return "Needs UE4SS", AMBER
        if scanner.incomplete(self.m, m):
            return "Incomplete", RED
        if self.logs is None:
            try:
                self.logs = scanner.read_logs(self.m)
            except OSError:
                self.logs = scanner.Logs()
        if scanner.loaded(self.m, m, self.logs) is False:
            return "Didn't load", AMBER
        return "In game", GREEN

    # ---- drawing state
    def refresh(self):
        if not self.m.game:
            self.m.game = steam.find_game(self.m.home)
        self.stations()
        self.fill_profiles()
        self.update_build()
        self.update_bisect()
        self.fill()

    def fill_profiles(self):
        self.prof.blockSignals(True)
        self.prof.clear()
        self.prof.addItems(list(self.m.profiles))
        self.prof.setCurrentText(self.m.profile)
        self.prof.blockSignals(False)
        b = bisect.state(self.m)
        self.prof.setEnabled(not b and not self.busy)
        self.prof_btn.setEnabled(not b)

    def update_build(self):
        if not self.m.game:
            return self.gb.hide()
        build, when = steam.game_build(self.m.game)
        seen = self.m.extra.get("game_build", "")
        if build and not seen:
            self.m.extra["game_build"] = build
            self.m.save()
        changed = bool(build and seen and build != seen)
        if changed:
            day = time.strftime("%b %d", time.localtime(when)) if when else "recently"
            uses = any(m.enabled and "UE4SS" in m.kind for m in self.m.mods) or self.m.ue4ss_installed()
            self.gb_text.setText(f"Abiotic Factor updated on {day}. " + (
                "UE4SS and mods that change game code often break after an update, so check for updates before "
                "playing." if uses else "Some mods may need updating."))
        self.gb.setVisible(changed)
        QTimer.singleShot(0, self.fit_banners)

    def ack_build(self):
        self.m.extra["game_build"] = steam.game_build(self.m.game)[0]
        self.m.save()
        self.update_build()

    def update_bisect(self):
        QTimer.singleShot(0, self.fit_banners)
        b = bisect.state(self.m)
        self.bis.setVisible(bool(b))
        if not b:
            return
        parts_mode = b.get("mode") == "parts"
        target = next((x for x in self.m.mods if x.id == b.get("mod")), None) if parts_mode else None
        names = dict((k, n) for k, n, _on in self.m.parts(target)) if target else {}
        if b.get("done") is not None and "done" in b:
            self.bis_stop.hide()
            if parts_mode:
                part = names.get(b["done"], "")
                self.bis_text.setText(f"Found it: the {part} part of {target.name if target else 'the mod'} crashes the "
                                      "game." if part else "That didn't narrow it to one part. The crash may need two "
                                      "parts together.")
                self.bis_crash.setText("Turn that part off, put the rest back")
                self.bis_parts.hide()
                self.bis_crash.setVisible(bool(part))
            else:
                mod = next((x for x in self.m.mods if x.id == b["done"]), None)
                self.bis_text.setText(f"Found it: {mod.name} is the mod that crashes the game." if mod else
                                      "That didn't narrow it to one mod. The crash may need two mods together, or not "
                                      "come from a mod at all.")
                self.bis_crash.setText("Turn it off, put the rest back")
                self.bis_crash.setVisible(bool(mod))
                many = bool(mod) and sum(on for *_x, on in self.m.parts(mod)) > 1
                self.bis_parts.setVisible(many)
                if many:
                    self.bis_text.setText(self.bis_text.text() + " It has several parts, so you can also find out "
                                          "which part, and keep the rest.")
            self.bis_fine.setText("Put everything back")
            return
        self.bis_parts.hide()
        self.bis_stop.show()
        self.bis_crash.show()
        self.bis_crash.setText("It crashed")
        self.bis_fine.setText("It worked fine")
        last = next((s for s in reversed(self.tracker.sessions) if s.start > b.get("since", 0)), None)
        hint = ("Your last game crashed, so press “It crashed”." if last and last.result == "crashed" else
                "Your last game closed normally. If it got past where it used to crash, press “It worked fine”."
                if last and last.result == "clean" else "Play until you'd normally crash, then tell Containment how it went.")
        what = f"the crashing part of {target.name}" if target else "the crashing mod"
        self.bis_text.setText(f"Finding {what} — test {b['round']}, about {bisect.rounds_left(b)} more to go. "
                              f"{len(b['candidates'])} suspects left, {len(b['testing'])} of them on for this test. "
                              + hint)

    def stations(self):
        if self.busy:
            return
        g = self.m.game if self.m.game and steam.game_root(self.m.game) else None
        if g:
            self.s_game.show_state("ok", str(g), "Open")
        else:
            self.s_game.show_state("bad", "Not found", "Locate…", True)
        inst = self.m.ue4ss_installed()
        v = self.m.ue4ss_version
        if not g:
            self.s_ue.show_state("off", "Waiting for the game", "Install")
        elif not inst:
            self.s_ue.show_state("warn", "Not installed", "Install", True)
        elif not self.m.active:
            self.s_ue.show_state("off", "Paused", "Check")
        elif self.latest and v and v != self.latest:
            self.s_ue.show_state("warn", f"{v} installed, {self.latest} available", "Update", True)
        else:
            self.s_ue.show_state("ok", f"Version {v}" if v else "Installed, version unknown", "Check")
        self.s_ue.btn.setEnabled(bool(g))
        lo = steam.read_launch_options(self.m.home)
        if lo is None:
            self.s_lo.show_state("warn", "Can't read Steam's settings", "Set up…")
        elif lo.ok:
            self.s_lo.show_state("ok", "Set", "View")
        else:
            self.s_lo.show_state("warn" if inst else "off", "Not set, so UE4SS won't load", "Set up…", inst)
        self.master.setChecked(self.m.active)
        self.master_lbl.setText("Mods active" if self.m.active else "Mods paused")
        self.master_lbl.setStyleSheet("" if self.m.active else f"color:{AMBER}")
        self.play.setText("Play" if self.m.active else "Play vanilla")

    def update_banner(self):
        try:
            found = [f for f in scanner.scan(self.m, logs=False)[0] if f.adoptable]
        except OSError:
            found = []
        n = len(found)
        self.banner_text.setText(f"Found {n} mod{'s' if n != 1 else ''} in the game folder that Containment doesn't "
                                 "manage yet. Review them to check they're installed right and take them over.")
        self.banner.setVisible(bool(n) and not self.busy)

    def sessions(self, select=""):
        SessionsDialog(self, select if isinstance(select, str) else "").exec()
        self.update_crash()

    def dismiss_crash(self):
        for s in self.tracker.sessions:
            s.seen = True
        self.tracker.save()
        self.update_crash()

    def update_crash(self):
        s = next((x for x in reversed(self.tracker.sessions) if x.result == "crashed" and not x.seen), None)
        self.crash_id = s.id if s else ""
        if s:
            when = time.strftime("%I:%M %p", time.localtime(s.end or s.start)).lstrip("0")
            day = "" if time.localtime(s.end).tm_yday == time.localtime().tm_yday else \
                time.strftime(" on %b %d", time.localtime(s.end))
            first = s.suspects[0].split(":")[0] if s.suspects else ""
            self.crash_text.setText(f"Abiotic Factor crashed at {when}{day}." +
                                    (f" Likely cause: {first}." if first else " No mod was named in the crash."))
        self.crash.setVisible(bool(s))

    def watch_game(self):
        was_open = self.tracker.open
        try:
            done = self.tracker.poll()
        except OSError as e:
            log.warning("Couldn't check the game: %s", e)
            return
        if not was_open and self.tracker.open and time.time() - self.played > 120 and not self.busy:
            # Started from Steam rather than Play: back up now, before a world loads.
            self.background(lambda _p: backups.backup_if_changed(self.m),
                            lambda meta: meta and self.say("Mods changed since your last game, so your worlds were backed up."))
        if done:
            self.update_crash()
            self.update_bisect()
            if done.result == "crashed":
                self.say("Abiotic Factor crashed. A report is ready.")
                self.showNormal() if self.isMinimized() else None
                self.raise_()

    # ---- profiles
    def pick_profile(self, _i=None):
        name = self.prof.currentText()
        if name == self.m.profile:
            return

        def done(errs):
            self.say(f"Switched to {name}.")
            if errs:
                self.error("Switched, but some mods had problems:\n\n" + "\n".join(errs))
        self.run(lambda _p: profiles.switch(self.m, name), done)

    def new_profile(self, copy: bool):
        name, ok = QInputDialog.getText(self, "Copy this profile" if copy else "New profile",
                                        "Name" + ("" if copy else " (starts with every mod off)"))
        if ok and name.strip():
            try:
                self.m.new_profile(name, copy)
            except Problem as e:
                return self.error(str(e))
            self.prof.addItem(name.strip())
            self.prof.setCurrentText(name.strip())
            self.pick_profile()

    def rename_profile(self):
        old = self.m.profile
        name, ok = QInputDialog.getText(self, "Rename profile", "Name", text=old)
        if ok and name.strip() and name.strip() != old:
            try:
                self.m.rename_profile(old, name)
            except Problem as e:
                return self.error(str(e))
            self.refresh()

    def delete_profile(self):
        others = [p for p in self.m.profiles if p != self.m.profile]
        if not others:
            return self.error("You need at least one profile.")
        name, ok = QInputDialog.getItem(self, "Delete profile", "Delete which profile? (Switch away from a profile "
                                        "to delete it.)", others, 0, False)
        if ok and self.ask("Delete profile", f"Delete the profile {name}? Its mod settings go too; the mods stay "
                           "installed.", "Delete"):
            try:
                self.m.delete_profile(name)
            except Problem as e:
                return self.error(str(e))
            self.refresh()

    def profile_options(self):
        p = self.m.profiles[self.m.profile]
        d = FitDialog(self)
        d.setWindowTitle(f"Profile options — {self.m.profile}")
        d.setMinimumWidth(520)
        v = QVBoxLayout(d)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(10)
        t = QLabel("Every profile has its own mods switched on and its own UE4SS mod settings. These are optional "
                   "extras:")
        t.setWordWrap(True)
        v.addWidget(t)
        ini = QCheckBox("Its own game settings (graphics, sound, keybinds)")
        sav = QCheckBox("Its own worlds")
        ini.setChecked(bool(p.get("own_ini")))
        sav.setChecked(bool(p.get("own_saves")))
        v.addWidget(ini)
        v.addWidget(sav)
        n = QLabel("Each starts as a copy of what you have now. Switching between profiles swaps them over, and your "
                   "worlds are backed up before every swap.")
        n.setObjectName("small")
        n.setWordWrap(True)
        v.addWidget(n)
        row = QHBoxLayout()
        c, ok = QPushButton("Cancel"), QPushButton("Save")
        ok.setObjectName("primary")
        c.clicked.connect(d.reject)
        ok.clicked.connect(d.accept)
        row.addStretch()
        row.addWidget(c)
        row.addWidget(ok)
        v.addLayout(row)
        if d.exec():
            profiles.set_options(self.m, self.m.profile, ini.isChecked(), sav.isChecked())
            self.say("Profile options saved.")

    def share_profile(self):
        data = share.export(self.m, self.m.profile)
        d = FitDialog(self)
        d.setWindowTitle("Share this profile")
        d.setMinimumWidth(560)
        v = QVBoxLayout(d)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(10)
        n = len(data['mods'])
        t = QLabel(f"“{self.m.profile}” has {n} mod{'' if n == 1 else 's'}. Save it as a file a friend can import into "
                   "Containment, or copy a list with Nexus links to paste in Discord.\n\n"
                   "A plain list makes your friend download each mod from Nexus, which only happens by itself with "
                   "Nexus Premium. To skip that, save it with the mod files included: one bigger file they import "
                   "and they're done. Settings you changed in your mods come along too.")
        t.setWordWrap(True)
        v.addWidget(t)
        box = QPlainTextEdit(share.as_text(data))
        box.setReadOnly(True)
        box.setMaximumHeight(200)
        v.addWidget(box)
        row = QHBoxLayout()
        cp, sv, cl = QPushButton("Copy text"), QPushButton("Save list…"), QPushButton("Close")
        n_off = len(self.m.mods) - len(self.m.profiles[self.m.profile]["mods"])
        with_off = QCheckBox(f"Include the {n_off} mod{'s' if n_off != 1 else ''} switched off in this profile "
                             "(they arrive switched off)")
        with_off.setVisible(n_off > 0)
        v.addWidget(with_off)
        pk = QPushButton()
        pk.setObjectName("primary")

        def size_label():
            size = share.pack_size(self.m, self.m.profile, with_off.isChecked())
            pk.setText(f"Save with mod files ({size_text(size)})…")
        size_label()
        with_off.toggled.connect(size_label)
        note = QLabel("Mod authors set their own sharing rules. Send packs to friends you play with; don't upload them "
                      "to other sites.")
        note.setObjectName("small")
        note.setWordWrap(True)
        v.addWidget(note)
        cp.clicked.connect(lambda: (QApplication.clipboard().setText(share.as_text(data)), cp.setText("Copied")))

        def save():
            f, _ = QFileDialog.getSaveFileName(d, "Save mod list", str(Path(self._downloads()) / f"{self.m.profile}.containment.json"),
                                               "Containment mod lists (*.json)")
            if f:
                share.save(data, Path(f))
                self.say(f"Saved the mod list to {f}.")
                d.accept()
        sv.clicked.connect(save)

        def save_pack():
            f, _ = QFileDialog.getSaveFileName(d, "Save mod pack",
                                               str(Path(self._downloads()) / f"{self.m.profile}.containment.zip"),
                                               "Containment mod packs (*.zip)")
            if not f:
                return
            if not f.lower().endswith(".zip"):
                f += ".zip"
            d.accept()
            prof, inc = self.m.profile, with_off.isChecked()
            self.background(lambda prog: share.save_pack(self.m, prof, Path(f), prog, inc),
                            lambda _r: self.say(f"Saved the mod pack to {f}. Send it to your friend; they choose "
                                                "Import a mod list and pick it."),
                            self.error, self._pack_progress)
            self.say("Saving the mod pack…")
        pk.clicked.connect(save_pack)
        cl.clicked.connect(d.reject)
        row.addWidget(cp)
        row.addStretch()
        row.addWidget(cl)
        row.addWidget(sv)
        row.addWidget(pk)
        v.addLayout(row)
        d.exec()

    def import_list(self):
        f, _ = QFileDialog.getOpenFileName(self, "Import a mod list", self._downloads(),
                                           "Containment mod lists and packs (*.json *.zip)")
        if not f:
            return
        try:
            plan = share.plan(self.m, share.load(Path(f)))
        except Problem as e:
            return self.error(str(e))
        d = ImportDialog(self, plan)
        if not d.exec():
            return
        if plan.packed:
            def unpacked(errs):
                self.refresh()
                if errs:
                    self.error("Some mods couldn't be added from the pack:\n" + "\n".join(errs))
                self._finish_import(plan, d.name.text())
            self.say(f"Adding {len(plan.packed)} mods from the pack…")
            return self.background(lambda prog: share.unpack(self.m, plan, prog), unpacked, self.error,
                                   self._pack_progress)
        self._finish_import(plan, d.name.text())

    def _pack_progress(self, done, total):
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)
        self.bar.setVisible(done < total)

    def _finish_import(self, plan, name):
        name = share.apply(self.m, plan, name)
        self.fill_profiles()

        def fetch():
            for x in plan.get:
                if self.nx.key and self.nx.premium:
                    self.enqueue(int(x["nexus_id"]), x["file_id"], None, x["name"])
                else:
                    self.background(lambda _p, x=x: self.nx.file(int(x["nexus_id"]), x["file_id"]),
                                    lambda f, x=x: self.get_file(x["name"], f), self.error)

        def switch():
            if self.busy:  # another change is still going; switch once it's done
                return QTimer.singleShot(300, switch)
            # Refreshing the profile in use: switching would do nothing, so put its mods in place directly.
            go = (lambda _p: self.m.switch_profile(name)) if name == self.m.profile else \
                (lambda _p: profiles.switch(self.m, name))
            self.run(go, lambda errs: (
                self.say(f"Switched to {name}." + (f" Getting {len(plan.get)} mods from Nexus…" if plan.get else "")),
                fetch() if plan.get else None, errs and self.error("\n".join(errs))))
        switch()

    # ---- other windows
    def configs(self, focus=""):
        if not self.m.game:
            return self.error("Set the game folder first.")
        ConfigDialog(self, focus if isinstance(focus, str) else "").exec()
        self.refresh()

    def backups(self):
        BackupsDialog(self).exec()

    def servers(self):
        ServersDialog(self).exec()

    def link(self, mod):
        if not mod:
            return
        d = LinkDialog(self, mod)
        if d.exec() and d.picked:
            self.link_to(mod, *d.picked)

    def link_to(self, mod, info, f, quiet=False, recheck=True):
        """Tie a mod to its Nexus page and file so it gets update checks."""
        mod._before_link = (mod.nexus_id, mod.file_id, mod.uploaded, mod.file_name, mod.version)
        mod.nexus_id, mod.file_id, mod.uploaded = str(info["modId"]), f.id, f.date
        mod.file_name = parse_name(f.name)[0]
        mod.version = mod.version or f.version
        mod.update = {}
        mod.side_checked = ""  # read the new page's notes on where it goes
        self.m.save()
        if not quiet:
            self.say(f"Linked {mod.name} to {info['name']} on Nexus.")
        if recheck:
            QTimer.singleShot(0, lambda: (self.changed(), self.learn_sides(lambda: self._check_updates(False))))

    def unlink(self, mod):
        mod.nexus_id, mod.file_id, mod.uploaded, mod.file_name, mod.version = getattr(
            mod, "_before_link", ("", 0, 0, "", mod.version))
        mod.update = {}
        self.m.save()
        self.say(f"{mod.name} isn't linked to Nexus any more.")
        self.changed()

    # ---- crash finder
    def start_bisect(self, only=None):
        on = [m for m in self.m.mods if m.enabled]
        if len(on) < 2:
            return self.error("There need to be at least two mods on to narrow down.")
        n = len(on) if only is None else len(only)
        if not self.ask("Find the crashing mod", f"Containment will switch off about half of your {n} mods, you play, "
                        "and tell it whether the game crashed. Repeating that about "
                        f"{max(1, (n - 1).bit_length())} times finds the mod. Your profile isn't changed, and everything "
                        "is put back at the end.", "Start"):
            return

        def done(b):
            b["since"] = time.time()
            self.m.save()
            self.say("Crash finder started. Play, then answer in the box above your mods.")
        self.go(0)
        self.run(lambda _p: bisect.start(self.m, only), done)

    def bisect_answer(self, crashed):
        b = bisect.state(self.m)
        if b and "done" in b:  # finished: the two buttons mean "turn it off" / "put everything back"
            return self.run(lambda _p: bisect.finish(self.m, crashed), lambda _r: self.say(
                "Turned it off and put your other mods back." if crashed else "Put all your mods back."))

        def done(b):
            b["since"] = time.time()
            self.m.save()
            self.say("Found it." if "done" in b else "Switched mods for the next test. Play again.")
        self.run(lambda _p: bisect.answer(self.m, crashed), done)

    def bisect_parts(self):
        b = bisect.state(self.m)
        mod = next((x for x in self.m.mods if b and x.id == b.get("done")), None)
        if not mod:
            return

        def work(_p):
            bisect.finish(self.m, False)    # everything back as it was…
            return bisect.start_parts(self.m, mod)  # …then test that mod's parts

        def done(b):
            b["since"] = time.time()
            self.m.save()
            self.say(f"Now testing the parts of {mod.name}. Play, then answer in the box above your mods.")
        self.run(work, done)

    def stop_bisect(self):
        if self.ask("Stop", "Stop looking and put every mod back as it was?", "Stop"):
            self.run(lambda _p: bisect.finish(self.m, False), lambda _r: self.say("Put all your mods back."))

    def review(self):
        if not self.m.game:
            return self.error("Set the game folder first.")

        def show(res):
            found, general = res
            if not found:
                return self.say("Every mod in the game folder is managed by Containment.")
            d = ReviewDialog(self, found, general)
            self.say("")
            if d.exec() and d.chosen():
                pick = d.chosen()

                def done(r):
                    mods, errs = r
                    self.say(f"Took over {len(mods)} mod{'s' if len(mods) != 1 else ''}.")
                    if errs:
                        self.error("\n\n".join(errs))
                self.run(lambda _p: scanner.adopt_all(self.m, pick), done)
        self.say("Checking the game folder…")
        self.run(lambda _p: scanner.scan(self.m), show)

    def fill(self):
        self.logs = None
        keep = self.current()
        y = self.list.verticalScrollBar().value()
        q = self.search.text().strip().lower()
        self.list.blockSignals(True)
        self.list.clear()
        for m in self.m.mods:
            if q and q not in f"{m.name} {m.kind} {m.source}".lower():
                continue
            it = QListWidgetItem()
            it.setData(Qt.UserRole, m.id)
            it.setData(Qt.AccessibleTextRole, f"{m.name}, {self.mod_state(m)[0]}")
            it.setSizeHint(QSize(0, 62))
            self.list.addItem(it)
            self.list.setItemWidget(it, Row(self, m))
            if keep and m.id == keep.id:
                self.list.setCurrentItem(it)
        if self.list.count() and not self.list.currentItem():
            self.list.setCurrentRow(0)
        self.list.verticalScrollBar().setValue(y)
        self.list.blockSignals(False)
        self.empty.setText("No mods match that filter." if self.m.mods else
                           "Find mods under Browse Nexus, or drop downloads here\n\n.zip, .7z, .rar, .pak or a folder")
        self.empty.setVisible(not self.list.count())
        self.empty.setGeometry(self.list.viewport().rect())
        self.update_banner()
        self.details()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, lambda: self.empty.setGeometry(self.list.viewport().rect()))
        QTimer.singleShot(0, self.fit_banners)

    def fit_banners(self):
        # Wrapped labels in banners don't always get their full height from Qt; give it to them.
        for lab in (self.bis_text, self.gb_text, self.ub_text):
            if lab.isVisibleTo(self) and lab.width() > 50:
                lab.setMinimumHeight(lab.heightForWidth(lab.width()))

    def details(self):
        m = self.current()
        for w in (self.d_files, self.d_open, self.d_del):
            w.setVisible(bool(m))
        self.d_nexus.setVisible(bool(m and m.nexus_id))
        self.d_link.setVisible(bool(m) and m.kind != "UE4SS loader")
        self.d_link.setText("Change Nexus link…" if m and m.nexus_id else "Link to Nexus…")
        self.d_cfg.setVisible(bool(m and m.dirs and self.m.game and any((self.m.game / d).exists() for d in m.dirs)))
        self.d_fix.setVisible(bool(m and m.enabled and self.m.active and self.m.missing(m)))
        self.fill_parts(m)
        show_side = bool(m) and m.kind != "UE4SS loader"
        for w in (self.d_side, self.d_side_lab, self.d_side_note):
            w.setVisible(show_side)
        if show_side:
            self.fill_side(m)
        if not m:
            self.d_name.setText("No mod selected")
            self.d_info.setText("Get mods under Browse Nexus, or add ones you've already downloaded. They stay off "
                                "until you switch them on.")
            return
        self.d_name.setText(m.name)
        bits = [f"{m.kind} mod" + (f", version {m.version}" if m.version else ""), f"Added from {m.source}"]
        if m.native:
            bits.append("Includes a Windows DLL, which runs with full access to your files. "
                        "Only use it if you trust the author.")
        if self.logs is None:
            try:
                self.logs = scanner.read_logs(self.m)
            except OSError:
                self.logs = scanner.Logs()
        if why := scanner.incomplete(self.m, m):
            bits.append(why + " Get it again from Nexus, or remove it.")
        ld = scanner.loaded(self.m, m, self.logs)
        if ld is not None:
            bits.append("Loaded in your last game." if ld else
                        "Didn't load in your last game. Check the UE4SS log under More.")
        if "UE4SS" in m.kind and m.enabled and self.m.active and not self.m.ue4ss_installed():
            bits.append("This mod won't load until UE4SS is installed.")
        self.d_info.setText("\n\n".join(bits))
        if m.files:
            self.d_files.setPlainText("In the game folder:\n" + "\n".join(m.files))
        else:
            root = self.m.library / m.id / "files"
            self.d_files.setPlainText("In the library:\n" + "\n".join(
                sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())[:500]))

    def fill_parts(self, m):
        while self.d_parts_v.count():
            w = self.d_parts_v.takeAt(0).widget()
            if w:
                w.deleteLater()
        parts = self.m.parts(m) if m else []
        self.d_parts_lab.setVisible(bool(parts))
        self.d_parts.setVisible(bool(parts))
        for key, name, on in parts:
            cb = QCheckBox(name)
            cb.setChecked(on)
            cb.setToolTip("Switch this part of the mod on or off. Your choice is kept through updates, per profile.")
            cb.setEnabled(not bisect.state(self.m))  # the crash finder is switching parts
            cb.toggled.connect(lambda v, k=key, n=name: self.act(lambda: self.m.set_part(m, k, v),
                                                                 f"{n} is {'on' if v else 'off'}."))
            self.d_parts_v.addWidget(cb)
        dups = self.m.duplicates(m) if m else []
        into = None if dups or not m else self.m.duplicate_of(m)
        self.d_merge.setVisible(bool(dups or into))
        if dups:
            names = ", ".join(f"<b>{escape(d.name)}</b>" for d in dups)
            self.d_merge_text.setText(f"{names} {'have' if len(dups) > 1 else 'has'} the same files as part of this "
                                      "mod. Merge them in to keep one copy; what they had on or off carries over to "
                                      "this mod's parts.")
            self.d_merge_btn.setText("Merge into this mod")
        elif into:
            self.d_merge_text.setText(f"Its files are part of <b>{escape(into.name)}</b>, which you also have. Merge "
                                      "it in to keep one copy; whether it's on carries over to that mod's parts.")
            self.d_merge_btn.setText(f"Merge into {into.name}" if len(into.name) < 28 else "Merge")
        self._merge_target = (m, dups) if dups else (into, [m]) if into else None

    def offer_merge(self, mod, dups):
        names = ", ".join(d.name for d in dups)
        if self.ask("Same mod twice", f"{mod.name} has the same files as {names}, which you already have. Merge "
                    f"{'them' if len(dups) > 1 else 'it'} into {mod.name}? You keep one copy, and what was on or "
                    f"off carries over to {mod.name}'s parts.", "Merge"):
            self._merge_target = (mod, dups)
            self.merge_current()

    def select(self, mod):
        self.fill()
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == mod.id:
                self.list.setCurrentRow(i)
                break

    def merge_current(self):
        if not getattr(self, "_merge_target", None):
            return
        target, others = self._merge_target
        names = ", ".join(o.name for o in others)

        def done(errs):
            self.select(target)
            self.say(f"Merged {names} into {target.name}.")
            if errs:
                self.error("Merged, but some mods couldn't be switched on:\n\n" + "\n".join(errs))
        self.run(lambda _p: self.m.merge(target, others), done)

    def fill_side(self, m):
        auto = m.side_auto or m.side_guess or "both"
        self.d_side.blockSignals(True)
        self.d_side.clear()
        self.d_side.addItem(f"Automatic: {sides.LABELS[auto]}" + (" (guess)" if not m.side_auto and m.side_guess
                                                                 else ""), "")
        for k, v in sides.LABELS.items():
            self.d_side.addItem(v, k)
        self.d_side.setCurrentIndex(max(0, self.d_side.findData(m.side)))
        self.d_side.blockSignals(False)
        if m.side:
            note = "Set by you. Pick Automatic to go back to what its Nexus page says."
        elif m.side_auto:
            note = f"From its Nexus page: “{m.side_note}”"
        elif m.side_guess:
            why = "its Nexus page doesn't say" if m.nexus_id else "it isn't linked to Nexus"
            note = f"A guess: {why}, but {m.side_guess_why}. Change it if that's wrong."
        elif m.nexus_id and m.side_checked == m.nexus_id:
            note = "Its Nexus page doesn't say, so it's treated as needed on the server and every player's PC."
        elif m.nexus_id:
            note = "Containment reads this from its Nexus page at the next update check."
        else:
            note = "Not linked to Nexus, so it's treated as needed on the server and every player's PC."
        self.d_side_note.setText(note)

    def set_side(self, _i=None):
        m = self.current()
        if not m:
            return
        m.side = self.d_side.currentData() or ""
        self.m.save()
        self.fill_side(m)
        side, _how = sides.effective(m)
        self.say(f"{m.name}: {sides.LABELS[side].lower()}." + (" Server sync will leave it out." if side == "client"
                                                                 else ""))

    # ---- actions
    def toggle(self, m, on):
        self.act(lambda: self.m.set_enabled(m, on), f"{m.name} is {'on' if on else 'off'}.")

    def toggle_master(self, on):
        self.act(lambda: self.m.set_active(on), "Mods are back in the game." if on else
                 "Mods are out of the game folder. Your on/off choices are kept.")

    def add_paths(self, paths: list[Path]):
        def work(_p):
            added, errs = [], []
            for p in paths:
                try:
                    r = self.m.add(p)
                    added.append(r.name if r else "UE4SS")
                except Problem as e:
                    errs.append(f"{p.name}: {e}")
            return added, errs

        def done(res):
            added, errs = res
            if added:
                self.say(f"Added {', '.join(added)}.")
                for i in range(self.list.count()):
                    mm = next((x for x in self.m.mods if x.id == self.list.item(i).data(Qt.UserRole)), None)
                    if mm and mm.name == added[-1]:
                        self.list.setCurrentRow(i)
            if errs:
                self.error("\n\n".join(errs))
        if paths:
            self.run(work, done)

    def pick_files(self):
        pat = " ".join(f"*{e}" for e in sorted(ARCHIVES | {".pak"}))
        f, _ = QFileDialog.getOpenFileNames(self, "Add mods", self._downloads(), f"Mods ({pat});;All files (*)")
        self.add_paths([Path(x) for x in f])

    def pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Add a mod folder", self._downloads())
        if d:
            self.add_paths([Path(d)])

    @staticmethod
    def _downloads():
        d = Path.home() / "Downloads"
        return str(d if d.is_dir() else Path.home())

    def dragEnterEvent(self, e):
        if not self.busy and e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        e.acceptProposedAction()
        # Let the file manager finish its drag before any dialog opens.
        QTimer.singleShot(0, lambda: self.add_paths([p for p in paths if p.is_dir() or p.suffix.lower() in ARCHIVES | PAKS] or paths))

    def remove(self):
        m = self.current()
        if m and self.ask("Remove mod", f"Remove {m.name}? Its files and any settings it saved will be deleted.", "Remove"):
            self.act(lambda: self.m.remove(m), f"{m.name} removed.")

    def game_action(self):
        if self.m.game and steam.game_root(self.m.game):
            open_external(str(self.m.game))
        else:
            self.pick_game()

    def pick_game(self):
        d = QFileDialog.getExistingDirectory(self, "Select the AbioticFactor folder", str(self.m.game or Path.home()))
        if d:
            try:
                self.m.set_game(Path(d))
            except Problem as e:
                self.error(str(e))
            self.refresh()

    def open_dir(self, *parts):
        if not self.m.game:
            return self.error("Set the game folder first.")
        d = self.m.path(*parts)
        open_external(str(d)) if d.is_dir() else self.error("That folder doesn't exist yet. Install UE4SS first.")

    def ue4ss_action(self):
        def found(rel):
            self.latest = rel["version"]
            self.stations()
            have = self.m.ue4ss_version if self.m.ue4ss_installed() else None
            if have and have == rel["version"]:
                return self.say(f"UE4SS {have} is the latest version.")
            verb = "Update" if self.m.ue4ss_installed() else "Install"
            if self.ask("UE4SS", f"{verb} UE4SS for Abiotic Factor {rel['version']} by igromanru, from GitHub?\n\n"
                        "Your mods and mods.txt are kept.", verb):
                self.run(lambda p: self.m.download_ue4ss(rel, p), lambda _r: self.say(f"UE4SS {rel['version']} is installed."))
        self.say("Looking up the latest UE4SS…")
        self.run(lambda _p: self.m.latest_ue4ss(), found)

    def ue4ss_file(self):
        f, _ = QFileDialog.getOpenFileName(self, "Install UE4SS from a file", self._downloads(), "Archives (*.zip *.7z *.rar)")
        if f:
            self.add_paths([Path(f)])

    def ue4ss_remove(self):
        if not self.m.ue4ss_installed():
            return self.say("UE4SS isn't installed.")
        if self.ask("Remove UE4SS", "Remove UE4SS from the game? UE4SS mods will be switched off, and the old ue4ss "
                    "folder is kept as a backup in Containment's data folder.", "Remove"):
            self.act(self.m.remove_ue4ss, "UE4SS removed.")

    def launch_option(self):
        lo = steam.read_launch_options(self.m.home)
        cur = lo.value if lo else ""
        new = steam.with_override(cur)
        d = FitDialog(self)
        d.setWindowTitle("Proton launch option")
        d.setMinimumWidth(560)
        v = QVBoxLayout(d)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(12)
        txt = ("The game's launch options let UE4SS load." if lo and lo.ok else
               "Proton uses its own dwmapi.dll unless told otherwise, so UE4SS never starts. This launch "
               "option fixes that" + (", and keeps the options you already have." if cur else "."))
        lab = QLabel(txt)
        lab.setWordWrap(True)
        box = QLineEdit(new)
        box.setReadOnly(True)
        box.setStyleSheet("font-family:monospace")
        box.setCursorPosition(0)
        hint = QLabel("“Write it for me” needs Steam fully closed, and backs up the settings file first. Or paste it "
                      "in Steam under Properties → General → Launch Options.")
        hint.setObjectName("small")
        hint.setWordWrap(True)
        row = QHBoxLayout()
        cp, op, wr, cl = QPushButton("Copy"), QPushButton("Open Properties"), QPushButton("Write it for me"), QPushButton("Close")
        wr.setObjectName("primary")
        cp.clicked.connect(lambda: (QApplication.clipboard().setText(new), cp.setText("Copied")))
        op.clicked.connect(lambda: open_external(f"steam://gameproperties/{APP_ID}"))
        cl.clicked.connect(d.reject)

        def write():
            try:
                steam.set_launch_override(self.m.home)
                self.say("Launch option saved. Start Steam again to use it.")
                d.accept()
            except (Problem, OSError, ValueError) as e:
                self.error(str(e))
        wr.clicked.connect(write)
        row.addWidget(cp)
        row.addWidget(op)
        row.addStretch()
        row.addWidget(cl)
        v.addWidget(lab)
        v.addWidget(box)
        if not (lo and lo.ok):
            row.addWidget(wr)
            v.addWidget(hint)
        v.addLayout(row)
        d.exec()
        self.stations()

    def launch(self):
        lo = steam.read_launch_options(self.m.home)
        need = self.m.active and any(m.enabled and "UE4SS" in m.kind for m in self.m.mods)
        if need and not self.m.ue4ss_installed():
            if not self.ask("UE4SS isn't installed", "Some of your mods need UE4SS and won't load without it.", "Play anyway"):
                return
        elif need and lo and not lo.ok:
            if not self.ask("Launch option not set", "UE4SS mods won't load until the Proton launch option is set.", "Play anyway"):
                return
        def go(meta):
            self.played = time.time()
            open_external(f"steam://rungameid/{APP_ID}")
            self.say("Backed up your worlds and asked Steam to start Abiotic Factor." if meta else
                     "Asked Steam to start Abiotic Factor.")
        self.run(lambda _p: backups.backup_if_changed(self.m), go)

    def show_log(self):
        f = self.m.log_file()
        if not f or not f.exists():
            return self.error("There's no UE4SS log. If you've played since installing UE4SS, it isn't loading: "
                              "check the Proton launch option.")
        self.text_dialog("UE4SS log", f.read_text("utf-8", errors="replace")[-400_000:], True)

    def text_dialog(self, title, text, bottom=False):
        d = QDialog(self)
        d.setWindowTitle(title)
        d.resize(860, 540)
        v = QVBoxLayout(d)
        e = QPlainTextEdit(text)
        e.setReadOnly(True)
        e.setLineWrapMode(QPlainTextEdit.NoWrap)
        e.setStyleSheet("font-family:monospace; font-size:12px")
        v.addWidget(e)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(copy_button(e.toPlainText, "Copy all"))
        close = QPushButton("Close")
        close.clicked.connect(d.accept)
        row.addWidget(close)
        v.addLayout(row)
        if bottom:
            QTimer.singleShot(0, lambda: e.verticalScrollBar().setValue(e.verticalScrollBar().maximum()))
        d.exec()

    def about(self):
        QMessageBox.about(self, "About Containment",
                          f"<b>Containment {__version__}</b><br><br>An unofficial mod manager for Abiotic Factor on Linux. "
                          "Not affiliated with Deep Field Games or Playstack.<br><br>UE4SS is by the UE4SS contributors, with the Abiotic "
                          "Factor bundle by igromanru. Opens archives with 7-Zip. Built with Qt for Python.<br><br>"
                          "<b>Made by AI:</b> the code was written by Claude, Anthropic's AI. Idea, design direction and "
                          "testing by DarkZennen.")

    def closeEvent(self, e):
        if self.busy and not self.ask("Still working", "Containment is still in the middle of a change (copying "
                                      "mods, or sending them to a server). Quit anyway? It may be left half done; "
                                      "doing it again later finishes it.", "Quit"):
            e.ignore()
            return
        if self.updating and not self.ask("Update in progress", "Containment is still downloading its update. "
                                          "Quit anyway? You can update again next time.", "Quit"):
            e.ignore()
            return
        pending = (self.active_dl is not None) + len(self.queue) + len(self.imports)
        if pending and not self.ask("Downloads in progress",
                                    f"{pending} Nexus download{'s are' if pending > 1 else ' is'} still going. "
                                    "Quit anyway? You'll need to get them again.", "Quit"):
            e.ignore()


def _socket_path() -> str:
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base or not os.access(base, os.W_OK):
        from .core import data_dir
        base = str(data_dir())
        os.makedirs(base, exist_ok=True)
    return os.path.join(base, "containment.sock")


def _hand_over(args: list[str]) -> bool:
    """Give the arguments to a window that's already open."""
    try:
        with socket.socket(socket.AF_UNIX) as c:
            c.settimeout(3)
            c.connect(_socket_path())
            c.sendall(json.dumps(args).encode())
            c.shutdown(socket.SHUT_WR)
            return c.recv(2) == b"ok"
    except OSError:
        return False


def _listen(win: Window):
    path = _socket_path()
    Path(path).unlink(missing_ok=True)
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(path)
    os.chmod(path, 0o600)
    srv.listen(4)
    note = QSocketNotifier(srv.fileno(), QSocketNotifier.Read, win)

    def incoming():
        c, _ = srv.accept()
        with c:
            c.settimeout(2)
            data = b""
            try:
                while len(data) < 1 << 16 and (b := c.recv(4096)):
                    data += b
                args = [a for a in json.loads(data) if isinstance(a, str)]
                c.sendall(b"ok")
            except (OSError, ValueError, TypeError):
                return
        QTimer.singleShot(0, lambda: win.receive(args))
    note.activated.connect(incoming)
    win._server = (srv, note)


def main() -> int:
    from .core import data_dir
    args = [a if a.lower().startswith("nxm:") else os.path.abspath(a) for a in sys.argv[1:]]
    # Links for other games pass straight through without opening a window.
    if any(a.lower().startswith("nxm:") for a in args):
        data_dir().mkdir(parents=True, exist_ok=True)
        nx = nexus.Nexus(data_dir())
        left = [a for a in args if not (a.lower().startswith("nxm:") and
                not a.lower().startswith(f"nxm://{nexus.DOMAIN}/") and nexus.forward(nx, a, clean_env()))]
        if not left:
            return 0
        args = left
    if _hand_over(args):
        return 0
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Containment")
    app.setDesktopFileName("containment")
    app.setStyle("Fusion")
    pal = QPalette()
    for role, c in ((QPalette.Window, INK), (QPalette.Base, PANEL), (QPalette.AlternateBase, RAISED), (QPalette.Button, RAISED),
                    (QPalette.WindowText, TEXT), (QPalette.Text, TEXT), (QPalette.ButtonText, TEXT), (QPalette.PlaceholderText, DIM),
                    (QPalette.Highlight, AMBER), (QPalette.HighlightedText, "#1b1404"), (QPalette.Link, AMBER)):
        pal.setColor(role, QColor(c))
    app.setPalette(pal)
    app.setStyleSheet(QSS)
    app.setWindowIcon(app_icon())
    from .core import data_dir as _dd
    setup_logging(_dd())
    w = Window(Manager())
    w.show()
    _listen(w)
    if w.exe:
        nexus.refresh_entry(w.exe, w.env)
    if args:
        QTimer.singleShot(200, lambda: w.receive(args))
    code = app.exec()
    Path(_socket_path()).unlink(missing_ok=True)
    sys.stdout.flush()
    os._exit(code)  # don't wait on network threads
