"""Windows for Containment's own updates: the update dialog and What's new."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QProgressBar, QPushButton, QTextBrowser, QVBoxLayout

from . import __version__, updater
from .widgets import FitDialog


def _notes_box(text: str) -> QTextBrowser:
    box = QTextBrowser()
    box.setOpenExternalLinks(True)
    box.setMarkdown(text or "No notes for this version.")
    box.setMinimumHeight(220)
    return box


class WhatsNewDialog(FitDialog):
    def __init__(self, win, since: str = ""):
        super().__init__(win)
        self.setWindowTitle("What's new in Containment")
        self.resize(600, 520)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(10)
        head = QLabel(f"<b>Updated to {__version__}</b>" if since else f"You're on version {__version__}")
        head.setStyleSheet("font-size:16px")
        v.addWidget(head)
        text = (updater.changelog_since(since) if since else "") or updater.changelog()
        v.addWidget(_notes_box(text.replace("# Changelog", "", 1).strip()), 1)
        row = QHBoxLayout()
        full = QPushButton("Full changelog on GitHub")
        full.clicked.connect(lambda: win.open_url(updater.CHANGELOG_URL))
        ok = QPushButton("Close")
        ok.setObjectName("primary")
        ok.clicked.connect(self.accept)
        row.addWidget(full)
        row.addStretch()
        row.addWidget(ok)
        v.addLayout(row)


class UpdateDialog(FitDialog):
    """Shows a new version's notes and installs it."""

    def __init__(self, win, rel: updater.Release):
        super().__init__(win)
        self.win, self.rel = win, rel
        self.setWindowTitle("Containment update")
        self.resize(600, 520)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(10)
        head = QLabel(f"<b>Containment {rel.version} is available</b>")
        head.setStyleSheet("font-size:16px")
        sub = QLabel(f"You have {__version__}." + (f" The download is {rel.size / 1e6:.0f} MB." if rel.size else ""))
        sub.setObjectName("small")
        v.addWidget(head)
        v.addWidget(sub)
        v.addWidget(QLabel("What's changed:"))
        v.addWidget(_notes_box(rel.notes), 1)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.hide()
        v.addWidget(self.bar)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setObjectName("small")
        self.status.hide()
        v.addWidget(self.status)
        self.auto = QCheckBox("Check for updates when Containment starts")
        self.auto.setChecked(win.m.extra.get("update_checks", True))
        self.auto.toggled.connect(self.set_auto)
        v.addWidget(self.auto)
        row = QHBoxLayout()
        self.skip = QPushButton("Skip this version")
        self.skip.clicked.connect(self.skip_version)
        self.later = QPushButton("Later")
        self.later.clicked.connect(self.reject)
        self.go = QPushButton()
        self.go.setObjectName("primary")
        self.appimage = updater.running_appimage()
        if self.appimage:
            self.go.setText("Update now")
            self.go.clicked.connect(self.install)
        else:
            self.go.setText("Download from GitHub")
            self.go.clicked.connect(lambda: (win.open_url(updater.DOWNLOAD_URL), self.accept()))
        row.addWidget(self.skip)
        row.addStretch()
        row.addWidget(self.later)
        row.addWidget(self.go)
        v.addLayout(row)
        self.done_path = None

    def set_auto(self, on):
        self.win.m.extra["update_checks"] = bool(on)
        self.win.m.save()

    def skip_version(self):
        self.win.m.extra["update_skip"] = self.rel.version
        self.win.m.save()
        self.win.hide_update_banner()
        self.reject()

    def install(self):
        if self.win.updating:
            return
        self.win.updating = True
        for b in (self.go, self.skip):
            b.setEnabled(False)
        self.later.setText("Hide")
        self.bar.setRange(0, 0)
        self.bar.show()
        self.status.setText("Downloading…")
        self.status.show()

        def progress(d, t):
            if t:
                self.bar.setRange(0, t)
                self.bar.setValue(d)
                self.status.setText(f"Downloading… {d / 1e6:.0f} of {t / 1e6:.0f} MB")

        def ok(path):
            self.win.updating = False
            self.win.update_ready(self.rel, path)
            self.done_path = path
            self.bar.hide()
            self.status.setText(f"Containment {self.rel.version} is installed. It starts the next time you open "
                                "Containment, or restart now.")
            self.go.setText("Restart now")
            self.go.setEnabled(True)
            self.go.clicked.disconnect()
            self.go.clicked.connect(lambda: self.win.restart_into(path))
            self.later.setText("Later")

        def bad(e):
            self.win.updating = False
            self.bar.hide()
            self.status.setText(e)
            self.go.setEnabled(True)
            self.go.setText("Try again")
            self.skip.setEnabled(True)
            self.later.setText("Later")
        self.win.background(lambda p: updater.install(self.rel, p), ok, bad, progress)

    def reject(self):
        super().reject()

