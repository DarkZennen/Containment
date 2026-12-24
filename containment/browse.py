"""The Browse Nexus page and the Nexus account dialog."""
from __future__ import annotations

import re
import time
import urllib.parse
import urllib.request
from html import escape

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QScrollArea, QSizePolicy, QSplitter, QVBoxLayout, QWidget)

from . import __version__, nexus, sides
from .net import opener
from .steam import Problem
from .widgets import AMBER, DIM, GREEN, Elide, FitDialog

THUMB = QSize(112, 63)


def compact(n: int) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e3 else str(n)


def size_text(b: int) -> str:
    return f"{b / 2**20:.1f} MB" if b >= 2**20 else f"{max(1, b // 1024)} KB" if b else ""


class Thumbs(QObject):
    ready = Signal(str, QImage)

    def __init__(self, parent):
        super().__init__(parent)
        self.cache: dict[str, QPixmap | None] = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(4)
        self.ready.connect(self._store)
        self.wanted: dict[str, list[QLabel]] = {}

    def show(self, label: QLabel, url: str | None):
        host = urllib.parse.urlsplit(url or "").hostname or ""
        if not url or not (host.endswith("nexusmods.com") or nexus.API.startswith("http://127.0.0.1")):
            return
        if url in self.cache:
            if self.cache[url]:
                label.setPixmap(self.cache[url])
            return
        first = url not in self.wanted
        self.wanted.setdefault(url, []).append(label)
        if first:
            job = QRunnable.create(lambda: self._load(url))
            self.pool.start(job)

    def _load(self, url):
        img = QImage()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": f"Containment/{__version__} (Linux)"})
            with opener().open(req, timeout=20) as r:
                img.loadFromData(r.read(6 << 20))
        except (OSError, ValueError):
            pass
        try:
            self.ready.emit(url, img)
        except RuntimeError:  # window already gone
            pass

    def _store(self, url, img: QImage):
        pm = None
        if not img.isNull():
            s = img.scaled(THUMB, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            pm = QPixmap(THUMB)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            path = QPainterPath()
            path.addRoundedRect(0, 0, THUMB.width(), THUMB.height(), 4, 4)
            p.setClipPath(path)
            p.drawImage((THUMB.width() - s.width()) // 2, (THUMB.height() - s.height()) // 2, s)
            p.end()
        self.cache[url] = pm
        for lab in self.wanted.pop(url, []):
            try:
                if pm:
                    lab.setPixmap(pm)
            except RuntimeError:  # row was replaced meanwhile
                pass


class BrowsePage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.linked = {}  # Nexus mod id -> mod linked automatically while looking at its page
        self.win, self.nx = win, win.nx
        self.thumbs = Thumbs(self)
        self.items: list[dict] = []
        self.total, self.gen, self.loaded, self.loading = 0, 0, False, False
        self.sel: int | None = None
        self.cache: dict[int, tuple[dict, list]] = {}
        out = QVBoxLayout(self)
        out.setContentsMargins(0, 0, 0, 0)
        out.setSpacing(10)
        bar = QHBoxLayout()
        self.q = QLineEdit()
        self.q.setPlaceholderText("Search Abiotic Factor mods on Nexus")
        self.q.setClearButtonEnabled(True)
        self.sort = QComboBox()
        self.sort.addItems(nexus.SORTS)
        self.acct = QPushButton()
        self.acct.clicked.connect(win.account)
        bar.addWidget(self.q, 1)
        bar.addWidget(self.sort)
        bar.addWidget(self.acct)
        out.addLayout(bar)
        self.delay = QTimer(self, singleShot=True, interval=450, timeout=self.reload)
        self.q.textChanged.connect(lambda: self.delay.start())
        self.q.returnPressed.connect(self.reload)
        self.sort.currentIndexChanged.connect(lambda _i: self.reload())

        split = QSplitter()
        split.setHandleWidth(10)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(self._picked)
        self.list.verticalScrollBar().valueChanged.connect(self._scrolled)
        self.note = QLabel()
        self.note.setObjectName("small")
        self.note.setWordWrap(True)
        self.retry = QPushButton("Try again")
        self.retry.clicked.connect(self.reload)
        self.retry.hide()
        lv.addWidget(self.list, 1)
        foot = QHBoxLayout()
        foot.addWidget(self.note, 1)
        foot.addWidget(self.retry)
        lv.addLayout(foot)
        split.addWidget(left)
        self.side = QFrame()
        self.side.setObjectName("panel")
        sv = QVBoxLayout(self.side)
        sv.setContentsMargins(1, 1, 1, 1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.NoFrame)
        sv.addWidget(self.scroll)
        split.addWidget(self.side)
        split.setSizes([560, 460])
        split.setChildrenCollapsible(False)
        out.addWidget(split, 1)
        self.pick_delay = QTimer(self, singleShot=True, interval=180, timeout=self._load_detail)
        self.render_account()
        self._message("Pick a mod to see its files.")

    def opened(self):
        if not self.loaded and not self.loading:
            self.reload()

    def render_account(self):
        nx = self.nx
        self.acct.setText(f"{nx.user} ({'Premium' if nx.premium else 'free'})" if nx.key else "Nexus account…")

    # ---- list
    def reload(self):
        self.delay.stop()
        self.gen += 1
        self.items, self.total, self.sel = [], 0, None
        self.list.clear()
        self._message("Pick a mod to see its files.")
        self.loading = False
        self._fetch()

    def _fetch(self):
        if self.loading:
            return
        self.loading, gen = True, self.gen
        self.note.setText("Loading…")
        self.retry.hide()
        text, sort, off = self.q.text(), nexus.SORTS[self.sort.currentText()], len(self.items)

        def ok(res):
            if gen != self.gen:
                return
            self.loading, self.loaded = False, True
            nodes, self.total = res
            have = {m["modId"] for m in self.items}
            for m in nodes:
                if m["modId"] not in have:
                    self.items.append(m)
                    self._row(m)
            if not nodes:
                self.total = len(self.items)
            self.note.setText(f"Showing {len(self.items)} of {self.total}" if self.items else "No mods match that search.")
            QTimer.singleShot(0, lambda: self._scrolled(self.list.verticalScrollBar().value()))

        def bad(e):
            if gen == self.gen:
                self.loading = False
                self.note.setText(e)
                self.retry.show()
        self.win.background(lambda _p: self.nx.search(text, sort, off), ok, bad)

    def _scrolled(self, v):
        if not self.loading and self.items and len(self.items) < self.total and self.retry.isHidden() and \
                v >= self.list.verticalScrollBar().maximum() - 300:
            self._fetch()

    def _row(self, m):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(12, 9, 14, 9)
        h.setSpacing(13)
        pic = QLabel("Adult" if m.get("adultContent") else "")
        pic.setAlignment(Qt.AlignCenter)
        pic.setFixedSize(THUMB)
        pic.setStyleSheet(f"background:#12181a; border-radius:4px; color:{DIM}; font-size:12px")
        if not m.get("adultContent"):
            self.thumbs.show(pic, m.get("thumbnailUrl"))
        v = QVBoxLayout()
        v.setSpacing(2)
        name, summ = Elide(), Elide("", "small")
        name.set(m["name"])
        name.setStyleSheet("font-weight:600")
        summ.set(" ".join(nexus.plain(m["summary"]).split()))
        stats = Elide("", "small")
        mine = any(x.nexus_id == str(m["modId"]) for x in self.win.m.mods)
        stats.set(("Installed · " if mine else "") +
                  f"{compact(m['endorsements'])} endorsements · {compact(m['downloads'])} downloads · {m['updatedAt'][:10]}")
        if mine:
            stats.setStyleSheet(f"color:{GREEN}; font-size:13px")
        for x in (name, summ, stats):
            v.addWidget(x)
        h.addWidget(pic)
        h.addLayout(v, 1)
        it = QListWidgetItem()
        it.setData(Qt.UserRole, m["modId"])
        it.setData(Qt.AccessibleTextRole, m["name"])
        it.setSizeHint(QSize(0, 84))
        self.list.addItem(it)
        self.list.setItemWidget(it, w)

    def refresh_marks(self):
        """Redraw after the installed set changes."""
        y, sel = self.list.verticalScrollBar().value(), self.sel
        self.list.blockSignals(True)
        self.list.clear()
        for m in self.items:
            self._row(m)
            if m["modId"] == sel:
                self.list.setCurrentRow(self.list.count() - 1)
        self.list.blockSignals(False)
        self.list.verticalScrollBar().setValue(y)
        if sel in self.cache:
            self._detail(*self.cache[sel], keep=True)

    # ---- details
    def _picked(self, it, _old=None):
        if it:
            self.sel = it.data(Qt.UserRole)
            self.pick_delay.start()

    def _load_detail(self):
        mid = self.sel
        if mid in self.cache:
            return self._detail(*self.cache[mid])
        self._message("Loading…")

        def ok(res):
            self.cache[mid] = res
            if mid == self.sel:
                self._detail(*res)
        self.win.background(lambda _p: (self.nx.info(mid), self.nx.files(mid)), ok,
                            lambda e: mid == self.sel and self._message(e))

    def _message(self, t):
        lab = QLabel(t)
        lab.setObjectName("dim")
        lab.setWordWrap(True)
        lab.setAlignment(Qt.AlignCenter)
        lab.setMargin(24)
        self.scroll.setWidget(lab)

    def _detail(self, m, files, keep=False):
        y = self.scroll.verticalScrollBar().value() if keep else 0
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(9)

        def text(t, name="", sel=False):
            x = QLabel(t)
            x.setTextFormat(Qt.PlainText)
            x.setIndent(0)
            x.setObjectName(name)
            x.setWordWrap(True)
            if sel:
                x.setTextInteractionFlags(Qt.TextSelectableByMouse)
            v.addWidget(x)
            return x
        text(m["name"], "h2")
        by = m.get("author") or (m.get("uploader") or {}).get("name", "")
        text(f"By {by} · version {m['version']} · updated {m['updatedAt'][:10]}", "small")
        text(nexus.plain(m["summary"]))
        page = QPushButton("Open on Nexus")
        page.clicked.connect(lambda: self.win.open_url(nexus.mod_url(m["modId"])))
        v.addWidget(page, 0, Qt.AlignLeft)

        twin = same_mod(m["name"], self.win.m.mods) if not any(
            x.nexus_id == str(m["modId"]) for x in self.win.m.mods) else None
        if twin and (f := guess_file(twin, files)):
            self.win.link_to(twin, m, f, quiet=True)
            self.linked[m["modId"]] = twin
        if (mine := self.linked.get(m["modId"])) and mine.nexus_id == str(m["modId"]):
            box = QFrame()
            box.setObjectName("panel")
            bh = QHBoxLayout(box)
            bh.setContentsMargins(12, 8, 8, 8)
            note = QLabel(f"You already had this as <b>{escape(mine.name)}</b>, so Containment linked it to this "
                          "page. It now gets update checks here, and you don't need a second copy.")
            note.setWordWrap(True)
            undo = QPushButton("Not the same mod")
            undo.clicked.connect(lambda: (self.linked.pop(m["modId"], None), self.win.unlink(mine)))
            bh.addWidget(note, 1)
            bh.addWidget(undo, 0, Qt.AlignVCenter)
            v.addWidget(box)

        reqs = m["modRequirements"]["nexusRequirements"]["nodes"]
        if reqs:
            text("Needs").setStyleSheet("font-weight:600; padding-top:8px")
            have = {x.nexus_id for x in self.win.m.mods}
            for r in reqs:
                ue = nexus.is_ue4ss(r)
                ok = str(r["modId"]) in have or (ue and self.win.m.ue4ss_installed())
                row = QHBoxLayout()
                lab = QLabel(r["modName"])
                lab.setTextFormat(Qt.PlainText)
                lab.setWordWrap(True)
                st = QLabel("Installed" if ok else "Not installed")
                st.setStyleSheet(f"color:{GREEN if ok else AMBER}; font-size:13px")
                row.addWidget(lab, 1)
                row.addWidget(st)
                if not ok and ue:
                    b = QPushButton("Install UE4SS")
                    b.clicked.connect(lambda: (self.win.go(0), self.win.ue4ss_action()))
                    row.addWidget(b)
                elif not ok and not r["externalRequirement"] and str(r["modId"]).isdigit():
                    b = QPushButton("View")
                    b.clicked.connect(lambda _=0, i=int(r["modId"]): self.show_mod(i))
                    row.addWidget(b)
                v.addLayout(row)

        side, said = sides.detect(nexus.plain(f"{m.get('summary') or ''}\n{m.get('description') or ''}"))
        cat = (m.get("modCategory") or {}).get("name") or ""
        guess = "" if side else sides.from_category(cat)
        text("Where it goes").setStyleSheet("font-weight:600; padding-top:8px")
        text(sides.LABELS[side] if side else
             f"Probably {sides.LABELS[guess].lower()} (the page doesn't say; guessed from its “{cat}” category)"
             if guess else "Server and players (the page doesn't say, so assume everyone needs it)")
        if said:
            text(f"“{said}”", "small")

        now = [f for f in files if f.current]
        order = {"MAIN": 0, "UPDATE": 1, "OPTIONAL": 2, "MISCELLANEOUS": 3}
        now.sort(key=lambda f: (order[f.category], -f.date))
        text("Files" if now else "This mod has no files to download.").setStyleSheet("font-weight:600; padding-top:8px")
        got = {x.file_id for x in self.win.m.mods} | {x.uploaded for x in self.win.m.mods if x.uploaded}
        for f in now:
            row = QHBoxLayout()
            row.setSpacing(10)
            col = QVBoxLayout()
            col.setSpacing(1)
            a = QLabel(f.name)
            a.setTextFormat(Qt.PlainText)
            a.setWordWrap(True)
            b = QLabel(" · ".join(x for x in (f.category.capitalize() if f.category != "MAIN" else "Main file",
                                             f"v{f.version}" if f.version else "", size_text(f.size),
                                             time.strftime("%Y-%m-%d", time.gmtime(f.date))) if x))
            b.setObjectName("small")
            col.addWidget(a)
            col.addWidget(b)
            btn = QPushButton()
            busy = self.win.getting(f.id)
            installed = f.id in got or f.date in got
            btn.setText("Waiting…" if busy else "Reinstall" if installed else "Get")
            btn.setEnabled(not busy)
            if not installed:
                btn.setObjectName("primary")
            btn.clicked.connect(lambda _=0, f=f: self.win.get_file(m["name"], f))
            row.addLayout(col, 1)
            row.addWidget(btn, 0, Qt.AlignVCenter)
            v.addLayout(row)
        body = nexus.plain(m.get("description", ""))
        if body:
            text("Description").setStyleSheet("font-weight:600; padding-top:8px")
            text(body[:20000], "dim", True)
        v.addStretch(1)
        w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.scroll.setWidget(w)
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(y))

    def show_mod(self, mod_id: int):
        self.list.blockSignals(True)
        self.list.clearSelection()
        self.list.setCurrentItem(None)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == mod_id:
                self.list.setCurrentRow(i)
        self.list.blockSignals(False)
        self.sel = mod_id
        self._load_detail()


class AccountDialog(FitDialog):
    def __init__(self, win, why=""):
        super().__init__(win)
        self.win, self.nx = win, win.nx
        self.setWindowTitle("Nexus account")
        self.setMinimumWidth(560)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 20)
        v.setSpacing(11)

        def text(t, name=""):
            x = QLabel(t)
            x.setObjectName(name)
            x.setWordWrap(True)
            v.addWidget(x)
            return x
        if why:
            text(why).setStyleSheet(f"color:{AMBER}")
        text("API key", "h2")
        self.state = text("", "dim")
        row = QHBoxLayout()
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Paste your personal API key")
        get, self.save = QPushButton("Get my key"), QPushButton("Connect")
        self.save.setObjectName("primary")
        get.clicked.connect(lambda: win.open_url(nexus.KEY_PAGE))
        self.save.clicked.connect(self.connect_key)
        self.key.returnPressed.connect(self.connect_key)
        row.addWidget(self.key, 1)
        row.addWidget(get)
        row.addWidget(self.save)
        v.addLayout(row)
        text("The personal key is at the bottom of that page. It's stored only on this computer and sent only to Nexus.", "small")
        self.out = QPushButton("Disconnect")
        self.out.clicked.connect(lambda: (self.nx.sign_out(), self.render()))
        v.addWidget(self.out, 0, Qt.AlignLeft)
        v.addSpacing(8)
        text("“Mod manager download” links", "h2")
        self.links = text("", "dim")
        self.reg = QPushButton()
        self.reg.clicked.connect(self.toggle_links)
        v.addWidget(self.reg, 0, Qt.AlignLeft)
        self.err = text("")
        self.err.setStyleSheet(f"color:{AMBER}")
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        v.addWidget(close, 0, Qt.AlignRight)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        self.render()

    def render(self):
        nx = self.nx
        if nx.key:
            self.state.setText(f"Connected as {nx.user}. " + (
                "Premium: downloads start right here." if nx.premium else
                "Free account: Nexus has you start each download on its website, and Containment takes it from there."))
        else:
            self.state.setText("Optional. Without a key you can still browse and get mods: the download happens in your "
                               "browser and Containment picks it up. With one, Premium members download in the app, and "
                               "“Mod manager download” links work for everyone.")
        self.out.setVisible(bool(nx.key))
        self.on = nexus.handler(self.win.env) == nexus.ENTRY
        prev = nexus.app_name(nx.prev_handler, self.win.env) if nx.prev_handler else ""
        h = nexus.handler(self.win.env)
        cur = nexus.app_name(h, self.win.env) if h else ""
        if self.on:
            self.links.setText("Containment opens these links for Abiotic Factor." +
                               (f" Links for other games are passed to {prev}." if prev else ""))
        else:
            self.links.setText("Let the button on the Nexus website send Abiotic Factor mods here. " + (
                f"{cur} handles these links now, and will keep getting them for every other game." if cur else
                "No other app handles these links now."))
        self.reg.setText("Stop handling links" if self.on else "Handle these links")
        self.reg.setEnabled(self.on or bool(self.win.exe))
        self.win.browse.render_account()
        self.changed()

    def connect_key(self):
        k = self.key.text()
        self.err.setText("")
        self.save.setEnabled(False)
        self.save.setText("Checking…")

        def done(e=""):
            self.save.setEnabled(True)
            self.save.setText("Connect")
            self.err.setText(e)
            self.changed()
            if not e:
                self.key.clear()
                self.render()
        self.win.background(lambda _p: self.nx.sign_in(k), lambda _r: done(), done)

    def toggle_links(self):
        try:
            if self.on:
                nexus.unregister(self.nx, self.win.env)
            else:
                self.reg.setText("Setting up…")
                self.reg.setEnabled(False)
                self.repaint()
                nexus.register(self.nx, self.win.exe, self.win.env)
            self.err.setText("")
        except (Problem, OSError) as e:
            self.err.setText(str(e))
        self.render()


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def same_mod(nexus_name: str, mods) -> object | None:
    """An installed mod with no Nexus link whose name matches this Nexus mod's
    (one name starting the other, like "Ammo Farming" and "Ammo Farming - Grayson Rebalance")."""
    k = _key(nexus_name)
    for x in mods:
        if x.nexus_id or x.kind == "UE4SS loader":
            continue
        n = _key(x.name)
        if len(n) >= 5 and (k.startswith(n) or n.startswith(k)):
            return x
    return None


def only_match(mod, nodes: list[dict]) -> dict | None:
    """The one Nexus search result that is this unlinked mod, or None when
    none or several fit, so a link is never a guess between two pages."""
    hits = [n for n in nodes if same_mod(n["name"], [mod])]
    return hits[0] if len(hits) == 1 else None


def guess_file(mod, files: list):
    """The Nexus file this copy most likely came from: the same version (older
    files too, so an outdated copy still gets its update), then the same file
    name, then the newest main file uploaded before it was added."""
    from .core import parse_name
    now = [f for f in files if f.current] or files
    mine = _key(mod.file_name or mod.name)
    by_ver = [f for f in files if mod.version and f.version == mod.version]
    by_name = [f for f in now if (k := _key(parse_name(f.name)[0])) and (k.startswith(mine) or mine.startswith(k))]
    mains = [f for f in files if f.category in ("MAIN", "OLD_VERSION")]
    before = [f for f in mains if mod.added and f.date <= mod.added]
    for group in (by_ver, by_name, before, [f for f in now if f.category == "MAIN"], now):
        if group:
            return max(group, key=lambda f: f.date)
    return None
