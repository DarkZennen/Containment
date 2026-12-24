"""Windows for sharing lists, servers, world backups, Nexus links and config files."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QMessageBox,
                               QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QRadioButton,
                               QScrollArea, QSplitter, QStackedWidget, QTabWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget, QButtonGroup)

from . import backups, configs, server, share, sides
from .steam import Problem
from .widgets import AMBER, DIM, GREEN, RED, FitDialog


def label(t, name="", wrap=True, color=""):
    x = QLabel(t)
    x.setObjectName(name)
    x.setWordWrap(wrap)
    x.setTextFormat(Qt.PlainText)
    if color:
        x.setStyleSheet(f"color:{color}")
    return x


def no_default(dlg):
    for b in dlg.findChildren(QPushButton):
        b.setAutoDefault(False)


def size_text(b: float) -> str:
    return f"{b / 1e9:.1f} GB" if b >= 1e9 else f"{b / 1e6:.1f} MB" if b >= 1e5 else f"{max(1, int(b / 1e3))} KB"


# ---------------------------------------------------------------- import a shared list
class ImportDialog(FitDialog):
    def __init__(self, win, plan: share.Plan):
        super().__init__(win)
        self.setWindowTitle("Import a mod list")
        self.setMinimumWidth(560)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(9)
        v.addWidget(label(f"“{plan.name}”", "h2"))
        total = len(plan.have) + len(plan.get) + len(plan.manual)
        v.addWidget(label(f"{total} mods: {len(plan.have)} you already have, {len(plan.get)} to get from Nexus"
                          + (f", {len(plan.manual)} not on Nexus." if plan.manual else "."), "dim"))
        body = []
        body += [f"✓ {x.name}" for x in plan.have]
        body += [f"↓ {x['name']}" + (f" v{x['version']}" if x["version"] else "") for x in plan.get]
        body += [f"✗ {x['name']} — not from Nexus; ask whoever shared the list for it" for x in plan.manual]
        box = QPlainTextEdit("\n".join(body))
        box.setReadOnly(True)
        box.setMaximumHeight(220)
        v.addWidget(box)
        row = QHBoxLayout()
        row.addWidget(QLabel("Profile name"))
        self.name = QLineEdit(plan.name)
        row.addWidget(self.name, 1)
        v.addLayout(row)
        how = ("Downloads start right here." if win.nx.premium and win.nx.key else
               "Nexus will open each missing mod in your browser; Containment adds them as they finish.")
        v.addWidget(label("Containment makes a profile from this list and switches to it. Your current profile isn't "
                          f"changed. {how if plan.get else ''}", "small"))
        row = QHBoxLayout()
        cancel, go = QPushButton("Cancel"), QPushButton("Make the profile" + (f" and get {len(plan.get)}" if plan.get else ""))
        go.setObjectName("primary")
        cancel.clicked.connect(self.reject)
        go.clicked.connect(self.accept)
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(go)
        v.addLayout(row)
        no_default(self)
        go.setDefault(True)


# ---------------------------------------------------------------- Nexus link
class LinkDialog(QDialog):
    """Match a mod to its Nexus page so it gets update checks."""
    def __init__(self, win, mod):
        super().__init__(win)
        self.win, self.mod, self.files, self.picked = win, mod, [], None
        self.setWindowTitle(f"Link {mod.name} to Nexus")
        self.resize(760, 520)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        v.addWidget(label("Find the mod on Nexus, then pick the file you have. Containment uses this to tell you "
                          "about updates.", "dim"))
        row = QHBoxLayout()
        self.q = QLineEdit(mod.name)
        self.q.returnPressed.connect(self.search)
        b = QPushButton("Search")
        b.clicked.connect(self.search)
        row.addWidget(self.q, 1)
        row.addWidget(b)
        v.addLayout(row)
        split = QSplitter()
        self.results = QListWidget()
        self.results.currentItemChanged.connect(lambda *_: self.load_files())
        self.filebox = QWidget()
        self.fl = QVBoxLayout(self.filebox)
        self.fl.setAlignment(Qt.AlignTop)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setWidget(self.filebox)
        split.addWidget(self.results)
        split.addWidget(sc)
        split.setSizes([330, 400])
        v.addWidget(split, 1)
        self.note = label("", "small")
        v.addWidget(self.note)
        row = QHBoxLayout()
        cancel, self.ok = QPushButton("Cancel"), QPushButton("Link")
        self.ok.setObjectName("primary")
        self.ok.setEnabled(False)
        cancel.clicked.connect(self.reject)
        self.ok.clicked.connect(self.accept)
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(self.ok)
        v.addLayout(row)
        no_default(self)
        self.group = QButtonGroup(self)
        QTimer.singleShot(0, self.search)

    def search(self):
        self.note.setText("Searching Nexus…")
        q = self.q.text()

        def ok(res):
            nodes, _ = res
            self.results.clear()
            for m in nodes:
                it = QListWidgetItem(f"{m['name']}\n{m.get('author') or ''} · {m['endorsements']} endorsements")
                it.setData(Qt.UserRole, m)
                self.results.addItem(it)
            self.note.setText("" if nodes else "Nothing found. Try fewer or different words.")
            if nodes:
                self.results.setCurrentRow(0)
        self.win.background(lambda _p: self.win.nx.search(q, "endorsements", 0, 15), ok, self.note.setText)

    def load_files(self):
        it = self.results.currentItem()
        if not it:
            return
        m = it.data(Qt.UserRole)
        self.note.setText("Loading files…")

        def ok(files):
            if self.results.currentItem() is not it:
                return
            while self.fl.count():
                w = self.fl.takeAt(0).widget()
                if w:
                    w.deleteLater()
            self.files = [f for f in files if f.current] or files
            self.group = QButtonGroup(self)
            best = self.guess(self.files)
            for f in self.files:
                r = QRadioButton(f"{f.name}  ·  {f.category.capitalize()}  ·  v{f.version or '?'}  ·  "
                                 f"{time.strftime('%Y-%m-%d', time.gmtime(f.date))}")
                r.toggled.connect(lambda on, f=f, mm=m: on and self.pick(mm, f))
                self.group.addButton(r)
                self.fl.addWidget(r)
                if f is best:
                    r.setChecked(True)
            self.note.setText("Picked the file that looks like yours. If you're not sure, pick the newest main file."
                              if self.files else "This mod has no files.")
        self.win.background(lambda _p: self.win.nx.files(m["modId"]), ok, self.note.setText)

    def guess(self, files):
        from .browse import guess_file
        return guess_file(self.mod, files)

    def pick(self, m, f):
        self.picked = (m, f)
        self.ok.setEnabled(True)


# ---------------------------------------------------------------- world backups
class BackupsDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("World backups")
        self.resize(760, 500)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        v.addWidget(label("Containment copies your worlds when you start the game with different mods than last "
                          f"time, and keeps the latest {backups.KEEP}. The game also keeps its own rolling backups "
                          "in your save folder.", "dim"))
        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda *_: self.sel())
        v.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.b_now, self.b_open, self.b_del, self.b_res = (QPushButton("Back up now"), QPushButton("Open folder"),
                                                           QPushButton("Delete"), QPushButton("Restore…"))
        self.b_res.setObjectName("primary")
        self.b_del.setObjectName("danger")
        close = QPushButton("Close")
        self.b_now.clicked.connect(self.now)
        self.b_open.clicked.connect(lambda: win.open_url(self.cur()["path"]))
        self.b_del.clicked.connect(self.delete)
        self.b_res.clicked.connect(self.restore)
        close.clicked.connect(self.accept)
        for b in (self.b_now, self.b_open, self.b_del):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(close)
        row.addWidget(self.b_res)
        v.addLayout(row)
        no_default(self)
        self.fill()

    def fill(self):
        self.list.clear()
        for meta in backups.listing(self.win.m):
            when = time.strftime("%a %b %d, %I:%M %p", time.localtime(meta["time"]))
            ws = ", ".join(meta.get("worlds", [])) or "no worlds"
            it = QListWidgetItem(f"{when}  ·  {size_text(meta.get('size', 0))}\n{meta.get('reason', '')} · "
                                 f"{ws} · {len(meta.get('mods', []))} mods on")
            it.setData(Qt.UserRole, meta)
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)
        self.sel()

    def cur(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def sel(self):
        for b in (self.b_open, self.b_del, self.b_res):
            b.setEnabled(bool(self.cur()))

    def now(self):
        self.win.run(lambda _p: backups.backup(self.win.m, "Backed up by hand"),
                     lambda r: (self.fill(), self.win.say("Worlds backed up." if r else
                                                          "No save folder found yet. Play once first.")))

    def delete(self):
        meta = self.cur()
        if meta and self.win.ask("Delete backup", "Delete this backup?", "Delete"):
            backups.delete(meta)
            self.fill()

    def restore(self):
        meta = self.cur()
        when = time.strftime("%b %d, %I:%M %p", time.localtime(meta["time"]))
        if self.win.ask("Restore worlds", f"Put your worlds back the way they were on {when}? Your current worlds are "
                        "backed up first, so you can undo this.", "Restore"):
            self.win.run(lambda _p: backups.restore(self.win.m, meta),
                         lambda _r: (self.fill(), self.win.say(f"Worlds restored to {when}.")))


# ---------------------------------------------------------------- dedicated servers
class ServersDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win, self.m = win, win.m
        self.setWindowTitle("Dedicated servers")
        self.resize(880, 560)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        v.addWidget(label("Send the mods from one of your profiles to an Abiotic Factor dedicated server. Use a folder "
                          "on this computer or a mounted share, like your Unraid server's appdata. Restart the server "
                          "afterwards; it only loads mods when it starts.", "dim"))
        split = QSplitter()
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda *_: self.show_one())
        add, rm = QPushButton("Add server…"), QPushButton("Remove")
        add.clicked.connect(self.add)
        rm.clicked.connect(self.remove)
        lv.addWidget(self.list, 1)
        r = QHBoxLayout()
        r.addWidget(add)
        r.addWidget(rm)
        lv.addLayout(r)
        self.right = QWidget()
        self.rv = QVBoxLayout(self.right)
        self.rv.setContentsMargins(6, 0, 0, 0)
        split.addWidget(left)
        split.addWidget(self.right)
        split.setSizes([260, 600])
        v.addWidget(split, 1)
        row = QHBoxLayout()
        close = QPushButton("Close")
        self.go = QPushButton("Send mods to server")
        self.go.setObjectName("primary")
        close.clicked.connect(self.accept)
        self.go.clicked.connect(lambda: self.sync())
        row.addStretch()
        row.addWidget(close)
        row.addWidget(self.go)
        v.addLayout(row)
        no_default(self)
        self.fill()

    def fill(self, keep=None):
        self.list.clear()
        for s in server.servers(self.m):
            it = QListWidgetItem(f"{s['name']}\n{s['path']}")
            it.setData(Qt.UserRole, s["path"])
            self.list.addItem(it)
            if keep and s["path"] == keep:
                self.list.setCurrentItem(it)
        if self.list.count() and not self.list.currentItem():
            self.list.setCurrentRow(0)
        self.show_one()

    def cur(self):
        it = self.list.currentItem()
        return next((s for s in server.servers(self.m) if it and s["path"] == it.data(Qt.UserRole)), None)

    def show_one(self):
        old = getattr(self, "panel", None)
        if old is not None:
            self.rv.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.panel = QWidget()
        self.rv.addWidget(self.panel, 1)
        outer = self.rv
        self.rv = QVBoxLayout(self.panel)
        self.rv.setContentsMargins(0, 0, 0, 0)
        try:
            self._show_one()
        finally:
            self.rv = outer

    def _show_one(self):
        s = self.cur()
        self.go.setEnabled(bool(s))
        if not s:
            self.rv.addWidget(label("No servers yet. Add the folder your server is installed in.", "dim"))
            return
        root = Path(s["path"])
        ok = server.server_root(root) is not None
        head = QHBoxLayout()
        head.addWidget(label(s["name"], "h2"), 1)
        chk = QPushButton("Check server")
        chk.setToolTip("Compare the mods on the server with yours")
        chk.setEnabled(ok)
        chk.clicked.connect(lambda: self.check_server(s))
        head.addWidget(chk)
        self.rv.addLayout(head)
        self.rv.addWidget(label(("UE4SS is installed on this server." if server.has_ue4ss(root) else
                                 "UE4SS isn't on this server, so only pak mods can go there. For UE4SS mods, install "
                                 "UE4SS on the server with the version.dll loader.") if ok else
                                "Can't reach this folder right now. Is the share mounted?", "small",
                                color="" if ok else AMBER))
        row = QHBoxLayout()
        row.addWidget(QLabel("Mods from profile"))
        prof = QComboBox()
        prof.addItems(list(self.m.profiles))
        prof.setCurrentText(s["profile"] if s["profile"] in self.m.profiles else self.m.profile)
        prof.currentTextChanged.connect(lambda t: (s.update(profile=t), self.m.save(), self.show_one()))
        row.addWidget(prof, 1)
        self.rv.addLayout(row)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setAlignment(Qt.AlignTop)
        on_server = set(s.get("files", {}))
        items = server.plan(self.m, s) if ok else []
        self.status_labels, self.items = {}, {it.mod_id: it for it in items}
        for it in items:
            line = QHBoxLayout()
            cb = QCheckBox(it.name)
            cb.setChecked(it.send)
            cb.toggled.connect(lambda on, i=it.mod_id: self.toggle(s, i, on))
            if it.blocked:
                st, col = "Can't go: " + it.blocked, AMBER
            elif not it.send:
                st = ("Players' PCs only" + (" (set by you)" if it.how == "you" else " (guess)"
                                             if it.how in sides.GUESSES else "") if it.side == "client" else "Left out")
                col = ""
            else:
                st = "On the server" if it.mod_id in on_server else "Will be sent"
                if it.side == "server":
                    st += " · server only"
                if it.how in sides.GUESSES:
                    st += " · not stated"  # the page doesn't say; worth checking before sending
                if it.parts_off:
                    st += " · without " + ", ".join(it.parts_off)
                col = GREEN if it.mod_id in on_server else ""
            lab = label(st, "small", color=col)
            if it.side == "client" or it.how != "guess":
                cb.setToolTip(f"Where it goes: {sides.LABELS[it.side]} ({sides.HOW[it.how]}). Change it in the mod's "
                              "details under Installed.")
            line.addWidget(cb, 1)
            line.addWidget(lab)
            bl.addLayout(line)
            self.status_labels[it.mod_id] = lab
        if not items and ok:
            bl.addWidget(label("That profile has no mods on.", "dim"))
        self.extra = label("", "small", color=AMBER)
        self.extra.hide()
        bl.addWidget(self.extra)
        sc.setWidget(body)
        self.rv.addWidget(sc, 1)
        if ok and items:
            QTimer.singleShot(0, lambda: self.check_server(s, quiet=True))
        self.rv.addWidget(label("Mods for players' PCs only are left out. “Not stated” means the mod's Nexus page "
                                "doesn't say, so Containment guessed from what's inside it; check those. Change where "
                                "a mod goes in its details under Installed, or tick and untick here.", "small"))

    def check_server(self, s, quiet=False):
        """Compare the server's mod files with Containment's copies, and show it per mod."""
        token = self._check_token = object()
        for lab in self.status_labels.values():
            lab.setToolTip("")

        def ok(res):
            if token is not self._check_token or self.cur() is not s:
                return  # the window moved on
            states, extra = res
            mine = set(s.get("files", {}))
            for mid, lab in self.status_labels.items():
                it, st = self.items[mid], states.get(mid, "")
                mod = next((x for x in self.m.mods if x.id == mid), None)
                ver = f"v{mod.version} " if mod and mod.version else ""
                if st == "blocked" or it.blocked:
                    continue
                if it.send:
                    without = (" · without " + ", ".join(it.parts_off)) if it.parts_off else ""
                    text, col = {
                        "same": (f"On the server · {ver}same as yours{without}", GREEN),
                        "different": ("Different version on the server", AMBER),
                        "partial": ("Partly on the server", AMBER),
                        "missing": ("Not on the server yet", ""),
                    }.get(st, (lab.text(), ""))
                    tip = {"different": "The server's files don't match yours. Send mods to replace them.",
                           "partial": "Some of this mod's files are missing on the server. Send mods to fix it."}
                else:
                    if st == "missing":
                        continue
                    text, col = (("On the server · will be removed when you send", AMBER) if mid in mine else
                                 ("On the server · put there by hand", AMBER))
                    tip = {}
                lab.setText(text)
                lab.setStyleSheet(f"color:{col}" if col else "")
                lab.setToolTip(tip.get(st, ""))
            if extra:
                self.extra.setText("Also on the server, not from this profile: " + ", ".join(extra) + ". Players "
                                   "usually need the same mods as the server, or they may not be able to join.")
            self.extra.setVisible(bool(extra))
            if not quiet:
                diff = sum(v in ("different", "partial") for v in states.values())
                self.win.say(f"Checked {s['name']}: " + (f"{diff} mod{'s differ' if diff != 1 else ' differs'} from "
                             "yours." if diff else "everything that's sent matches your copies."))

        def bad(e):
            if not quiet:
                self.win.error(e)
        self.win.background(lambda _p: server.check(self.m, s), ok, bad)

    def toggle(self, s, mod_id, on):
        skip, force = s.setdefault("skip", []), s.setdefault("force", [])
        if on:
            if mod_id in skip:
                skip.remove(mod_id)
            if mod_id not in force:
                force.append(mod_id)  # also sends mods meant for players' PCs
        else:
            if mod_id not in skip:
                skip.append(mod_id)
            if mod_id in force:
                force.remove(mod_id)
        self.m.save()

    def add(self):
        d = QFileDialog.getExistingDirectory(self, "Select the dedicated server's install folder", str(Path.home()))
        if not d:
            return
        name, ok = QInputDialog.getText(self, "Name the server", "Name", text=Path(d).name)
        if not ok:
            return
        try:
            s = server.add_server(self.m, Path(d), name)
            self.fill(s["path"])
        except Problem as e:
            self.win.error(str(e))

    def remove(self):
        s = self.cur()
        if not s:
            return
        if self.win.ask("Remove server", f"Stop managing {s['name']}? Mods Containment sent there will be taken off "
                        "it.", "Remove"):
            try:
                server.remove_server(self.m, s, clean=True)
            except OSError as e:
                self.win.error(f"Couldn't tidy the server folder: {e}")
            self.fill()

    def sync(self, take_over=()):
        s = self.cur()

        def done(r):
            msg = (f"{s['name']}: sent {r.copied} file{'s' if r.copied != 1 else ''}, removed {r.removed}. "
                   "Restart the server to load them.")
            self.win.say(msg)
            self.show_one()
            if not r.notes:
                return
            b = QMessageBox(QMessageBox.NoIcon, "Sent to " + s["name"], msg, parent=self)
            b.setInformativeText("\n\n".join(r.notes) + (
                "\n\nThose files may be an older copy of the same mod that was put on the server by hand. Replace "
                "them with Containment's copy, and Containment will look after them from now on." if r.clashes else ""))
            rep = b.addButton("Replace them", QMessageBox.AcceptRole) if r.clashes else None
            b.addButton("Leave them" if r.clashes else "OK", QMessageBox.RejectRole)
            b.exec()
            if rep is not None and b.clickedButton() is rep:
                self.sync(take_over=list(r.clashes))
        self.win.run(lambda _p: server.sync(self.m, s, take_over), done)


# ---------------------------------------------------------------- config editor
class ConfigDialog(QDialog):
    def __init__(self, win, focus_group: str = ""):
        super().__init__(win)
        self.win, self.cf, self.ini, self.dirty = win, None, None, False
        self.setWindowTitle("Config files")
        self.resize(1000, 640)
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(10)
        split = QSplitter()
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter files")
        self.filter.textChanged.connect(self.fill)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.currentItemChanged.connect(self.open_item)
        lv.addWidget(self.filter)
        lv.addWidget(self.tree, 1)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(6, 0, 0, 0)
        self.title = label("", "h2")
        self.note = label("", "small")
        self.path = label("", "small", color=DIM)
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.tabs = QTabWidget()
        self.form_area = QScrollArea()
        self.form_area.setWidgetResizable(True)
        self.form_area.setFrameShape(QFrame.NoFrame)
        self.text = QPlainTextEdit()
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text.setStyleSheet("font-family:monospace; font-size:13px")
        self.text.textChanged.connect(self.mark)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a setting")
        self.search.textChanged.connect(self.build_form)
        form_page = QWidget()
        fp = QVBoxLayout(form_page)
        fp.setContentsMargins(0, 6, 0, 0)
        fp.addWidget(self.search)
        fp.addWidget(self.form_area, 1)
        self.tabs.addTab(form_page, "Settings")
        self.tabs.addTab(self.text, "Text")
        self.tabs.currentChanged.connect(self.tab_changed)
        self.stack = QStackedWidget()
        self.empty = label("Pick a file on the left.", "dim")
        self.empty.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.tabs)
        for w in (self.title, self.note, self.path):
            rv.addWidget(w)
        rv.addWidget(self.stack, 1)
        row = QHBoxLayout()
        self.b_undo, self.b_open, self.b_rev, self.b_save = (QPushButton("Undo last save"), QPushButton("Open in editor"),
                                                             QPushButton("Discard changes"), QPushButton("Save"))
        self.b_save.setObjectName("primary")
        self.b_undo.clicked.connect(self.undo)
        self.b_open.clicked.connect(lambda: self.cf and self.win.open_url(str(self.cf.path)))
        self.b_rev.clicked.connect(lambda: self.load(self.cf))
        self.b_save.clicked.connect(self.save)
        for b in (self.b_undo, self.b_open):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(self.b_rev)
        row.addWidget(self.b_save)
        rv.addLayout(row)
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([300, 700])
        v.addWidget(split, 1)
        no_default(self)
        self.files = configs.find(win.m)
        self.fill(focus=focus_group)
        self.buttons()

    def fill(self, *_a, focus=""):
        q = self.filter.text().strip().lower()
        self.tree.clear()
        groups: dict[str, QTreeWidgetItem] = {}
        first, first_code = None, False
        for cf in self.files:
            if q and q not in f"{cf.group} {cf.label}".lower():
                continue
            g = groups.get(cf.group)
            if not g:
                g = groups[cf.group] = QTreeWidgetItem(self.tree, [cf.group])
                g.setFlags(g.flags() & ~Qt.ItemIsSelectable)
                g.setExpanded(not cf.group.startswith("Mod:") or bool(q) or cf.group == focus)
            it = QTreeWidgetItem(g, [cf.label + ("  (code)" if cf.script else "")])
            it.setData(0, Qt.UserRole, str(cf.path))
            if focus and cf.group == focus and (not first or (first_code and not cf.script)):
                first, first_code = it, cf.script
        if not self.files:
            QTreeWidgetItem(self.tree, ["No config files found yet. Play once so the game creates them."])
        if first:
            self.tree.setCurrentItem(first)

    def open_item(self, it, _prev=None):
        if not it or not it.data(0, Qt.UserRole):
            return
        cf = next((c for c in self.files if str(c.path) == it.data(0, Qt.UserRole)), None)
        if cf is self.cf:
            return
        if self.dirty and not self.win.ask("Unsaved changes", f"Discard your changes to {self.cf.label}?", "Discard"):
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(_prev)
            self.tree.blockSignals(False)
            return
        self.load(cf)

    def load(self, cf):
        if not cf:
            return
        self.cf = cf
        try:
            raw = configs.read(cf)
        except OSError as e:
            self.win.error(f"Couldn't read {cf.path.name}: {e}")
            return
        self.title.setText(f"{cf.group.removeprefix('Mod: ')} · {cf.label}")
        self.note.setText(cf.note)
        self.note.setStyleSheet(f"color:{AMBER}" if cf.script or cf.game_owned else "")
        self.path.setText(str(cf.path))
        self.text.blockSignals(True)
        self.text.setPlainText(raw)
        self.text.blockSignals(False)
        is_ini = cf.path.suffix.lower() == ".ini"
        self.ini = configs.Ini.parse(raw) if is_ini else None
        self.tabs.setTabVisible(0, bool(self.ini and self.ini.entries))
        self.tabs.setCurrentIndex(0 if self.ini and self.ini.entries else 1)
        self.build_form()
        self.stack.setCurrentIndex(1)
        self.dirty = False
        self.buttons()

    def build_form(self):
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setAlignment(Qt.AlignTop)
        bl.setSpacing(6)
        if not self.ini:
            self.form_area.setWidget(body)
            return
        q = self.search.text().strip().lower()
        section = None
        for e in self.ini.entries:
            if q and q not in f"{e.section} {e.key} {e.value} {e.comment}".lower():
                continue
            if e.section != section:
                section = e.section
                h = label(section or "(no section)")
                h.setStyleSheet("font-weight:600; padding-top:8px")
                bl.addWidget(h)
            row = QHBoxLayout()
            k = label(e.key, wrap=True)
            k.setToolTip(e.comment or e.key)
            k.setMinimumWidth(240)
            row.addWidget(k, 2)
            if e.kind == "bool":
                w = QCheckBox("On" if e.value.strip().lower() == "true" else "Off")
                w.setChecked(e.value.strip().lower() == "true")

                def flip(on, e=e, w=w):
                    v = e.value.strip()
                    new = ("True" if on else "False") if v[:1].isupper() else ("true" if on else "false")
                    self.ini.set(e, new)
                    w.setText("On" if on else "Off")
                    self.sync_text()
                w.toggled.connect(flip)
            else:
                w = QLineEdit(e.value)
                w.textEdited.connect(lambda t, e=e, w=w: self.edit(e, t, w))
            row.addWidget(w, 3)
            bl.addLayout(row)
            if e.comment:
                bl.addWidget(label(e.comment, "small", color=DIM))
        self.form_area.setWidget(body)

    def edit(self, e, t, w):
        try:
            if e.kind in ("int", "float") and t.strip():
                float(t)
            w.setStyleSheet("")
        except ValueError:
            w.setStyleSheet(f"border-color:{RED}")
        try:
            self.ini.set(e, t)
        except Problem as err:
            self.win.say(str(err))
            return
        self.sync_text()

    def sync_text(self):
        self.text.blockSignals(True)
        self.text.setPlainText(self.ini.text())
        self.text.blockSignals(False)
        self.mark()

    def tab_changed(self, i):
        if i == 0 and self.ini is not None:  # text may have been edited by hand
            self.ini = configs.Ini.parse(self.text.toPlainText())
            self.build_form()

    def mark(self):
        self.dirty = True
        self.buttons()

    def buttons(self):
        has = self.cf is not None
        self.b_save.setEnabled(has and self.dirty)
        self.b_rev.setEnabled(has and self.dirty)
        self.b_open.setEnabled(has)
        self.b_undo.setEnabled(has and self.cf.path.with_name(self.cf.path.name + ".containment-bak").exists())

    def save(self):
        try:
            configs.write(self.cf, self.text.toPlainText())
        except (Problem, OSError) as e:
            return self.win.error(str(e))
        self.dirty = False
        self.buttons()
        self.win.say(f"Saved {self.cf.label}. The previous version is kept; use Undo last save to go back.")

    def undo(self):
        try:
            if configs.undo(self.cf):
                cf, self.cf = self.cf, None
                self.load(cf)
                self.win.say(f"Put back the previous version of {cf.label}.")
        except Problem as e:
            self.win.error(str(e))

    def reject(self):
        if self.dirty and not self.win.ask("Unsaved changes", "Close without saving your changes?", "Close"):
            return
        super().reject()

    def accept(self):
        self.reject()
