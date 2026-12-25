"""The game sessions and crash reports window."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QPushButton, QSplitter, QVBoxLayout, QWidget, QDialog)

from .scan import game_log
from .widgets import copy_button, AMBER, DIM, GREEN, RED

COLORS = {"clean": GREEN, "crashed": RED, "unknown": AMBER, "running": DIM}


class SessionsDialog(QDialog):
    def __init__(self, win, select: str = ""):
        super().__init__(win)
        self.win, self.tr = win, win.tracker
        self.setWindowTitle("Game sessions and crash reports")
        self.resize(940, 600)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        head = QLabel("Each time you play, Containment notes which mods were on and how the game ended.")
        head.setObjectName("dim")
        head.setWordWrap(True)
        v.addWidget(head)
        split = QSplitter()
        split.setHandleWidth(10)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda *_: self.show_one())
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setStyleSheet("font-family:monospace; font-size:12px")
        split.addWidget(self.list)
        split.addWidget(self.text)
        split.setSizes([300, 640])
        split.setChildrenCollapsible(False)
        v.addWidget(split, 1)
        row = QHBoxLayout()
        self.b_save = QPushButton("Save report…")
        self.b_save.setObjectName("primary")
        self.b_off = QPushButton("Turn off likely causes")
        self.b_crash = QPushButton("Open crash folder")
        b_game = QPushButton("Open game log")
        b_me = QPushButton("Open Containment log")
        self.b_find = QPushButton("Find the crashing mod…")
        self.b_find.clicked.connect(self.find)
        close = QPushButton("Close")
        self.b_save.clicked.connect(self.save)
        self.b_off.clicked.connect(self.turn_off)
        self.b_crash.clicked.connect(lambda: self.win.open_url(self.cur().crash_dir))
        b_game.clicked.connect(self.open_game_log)
        b_me.clicked.connect(lambda: self.win.open_url(str(self.win.log_file)))
        close.clicked.connect(self.accept)
        for b in (self.b_find, self.b_off, self.b_crash, b_game, b_me):
            row.addWidget(b)
        row.addStretch()
        self.b_copy = copy_button(self.text.toPlainText, "Copy report")
        row.addWidget(self.b_copy)
        row.addWidget(close)
        row.addWidget(self.b_save)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        v.addLayout(row)
        self.fill(select)

    def fill(self, select=""):
        self.list.clear()
        for s in reversed(self.tr.sessions):
            when = time.strftime("%b %d, %I:%M %p", time.localtime(s.start)).replace(" 0", " ")
            it = QListWidgetItem()
            it.setData(Qt.AccessibleTextRole, f"{when}, {s.title}")
            it.setData(Qt.UserRole, s.id)
            it.setToolTip(s.title)
            self.list.addItem(it)
            lab = QWidget()
            h = QHBoxLayout(lab)
            h.setContentsMargins(10, 6, 10, 6)
            dot = QLabel("●")
            dot.setStyleSheet(f"color:{COLORS[s.result]}")
            t = QLabel(f"<b>{when}</b><br><span style='color:{DIM}'>{s.title} · {len(s.mods)} mods</span>")
            h.addWidget(dot, 0, Qt.AlignTop)
            h.addWidget(t, 1)
            hint = lab.sizeHint()
            it.setSizeHint(QSize(hint.width(), hint.height() + 14))  # room for the list's own padding
            self.list.setItemWidget(it, lab)
            if s.id == select:
                self.list.setCurrentItem(it)
        if not self.list.currentItem() and self.list.count():
            self.list.setCurrentRow(0)
        if not self.list.count():
            self.text.setPlainText("No games recorded yet. Play Abiotic Factor and they'll show up here.")
        self.show_one()

    def cur(self):
        it = self.list.currentItem()
        return next((s for s in self.tr.sessions if it and s.id == it.data(Qt.UserRole)), None)

    def show_one(self):
        s = self.cur()
        self.b_save.setEnabled(bool(s))
        self.b_crash.setEnabled(bool(s and s.crash_dir and Path(s.crash_dir).is_dir()))
        live = {m.id for m in self.win.m.mods if m.enabled}
        self.b_off.setEnabled(bool(s and set(s.suspect_ids) & live))
        if s:
            s.seen = True
            self.tr.save()
            self.text.setPlainText(self.tr.describe(s))

    def find(self):
        self.accept()
        self.win.start_bisect()

    def save(self):
        s = self.cur()
        dl = Path.home() / "Downloads"
        name = f"containment-{s.result}-{s.id}.zip"
        f, _ = QFileDialog.getSaveFileName(self, "Save report", str((dl if dl.is_dir() else Path.home()) / name),
                                           "Zip files (*.zip)")
        if f:
            self.win.run(lambda _p: self.tr.report(s, Path(f)),
                         lambda p: self.win.say(f"Saved the report to {p}. Logs inside have your home folder shown as ~."))

    def turn_off(self):
        s = self.cur()
        mods = [m for m in self.win.m.mods if m.id in s.suspect_ids and m.enabled]
        parts = {m.id: dict((k, n) for k, n, _on in self.win.m.parts(m)).get(s.suspect_parts.get(m.id, ""))
                 for m in mods}
        names = ", ".join(f"the {parts[m.id]} part of {m.name}" if parts[m.id] else m.name for m in mods)
        if self.win.ask("Turn off likely causes", f"Turn off {names}? You can turn them back on one at a time to find "
                        "the one that crashes.", "Turn off"):
            def work(_p):
                for m in mods:
                    if parts[m.id]:
                        self.win.m.set_part(m, s.suspect_parts[m.id], False)
                    else:
                        self.win.m.set_enabled(m, False)
            self.win.run(work, lambda _r: (self.win.say(f"Turned off {names}."), self.show_one()))

    def open_game_log(self):
        g = game_log(self.win.m.game, self.win.m.home) if self.win.m.game else None
        if g:
            self.win.open_url(str(g))
        else:
            self.win.error("The game hasn't written a log yet.")
