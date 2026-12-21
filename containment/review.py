"""The 'mods found in the game folder' dialog."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .scan import Found
from .widgets import AMBER, DIM, GREEN, RED, FitDialog


class ReviewDialog(FitDialog):
    def __init__(self, win, found: list[Found], general: list[str]):
        super().__init__(win)
        self.win, self.found, self.boxes = win, found, []
        self.setWindowTitle("Mods in the game folder")
        self.resize(720, 640)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(10)

        def text(t, name="", color=""):
            x = QLabel(t)
            x.setObjectName(name)
            x.setWordWrap(True)
            x.setTextFormat(Qt.PlainText)
            if color:
                x.setStyleSheet(f"color:{color}")
            return x
        bad = sum(bool(f.problems) for f in found if f.adoptable)
        n = sum(f.adoptable for f in found)
        ok = sum(f.loaded is True for f in found)
        v.addWidget(text(f"{n} mod{'s' if n != 1 else ''} not managed by Containment", "h2"))
        summary = f"{bad} need attention." if bad else "No problems found."
        if ok:
            summary += f" {ok} confirmed loading in your last game."
        v.addWidget(text(summary, "dim"))
        for g in general:
            v.addWidget(text("• " + g, "small"))

        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 4, 8, 4)
        bl.setSpacing(4)
        order = sorted(found, key=lambda f: (not f.problems, f.kind, f.name.lower()))
        for f in order:
            row = QFrame()
            row.setObjectName("panel")
            h = QHBoxLayout(row)
            h.setContentsMargins(12, 9, 12, 9)
            h.setSpacing(11)
            cb = QCheckBox()
            cb.setChecked(f.adoptable)
            cb.setEnabled(f.adoptable)
            cb.setAccessibleName(f"Take over {f.name}")
            cb.toggled.connect(self._count)
            self.boxes.append((cb, f))
            col = QVBoxLayout()
            col.setSpacing(2)
            title = text(f.name)
            title.setStyleSheet("font-weight:600")
            col.addWidget(title)
            state = "On" if f.on else "Off"
            col.addWidget(text(f"{f.kind} · {state} · {f.where}", "small"))
            for p in f.problems:
                col.addWidget(text(p, "small", RED))
            for n in f.notes:
                col.addWidget(text(n, "small", AMBER if "problem" in n else DIM))
            if not f.problems:
                col.addWidget(text("Loaded in your last game" if f.loaded else
                                   "Files look complete" if f.on else "Files look complete, currently off",
                                   "small", GREEN))
            h.addWidget(cb, 0, Qt.AlignTop)
            h.addLayout(col, 1)
            bl.addWidget(row)
        bl.addStretch(1)
        area.setWidget(body)
        v.addWidget(area, 1)
        v.addWidget(text("Taking a mod over leaves it working exactly as it is now, and lets you switch it off, "
                         "pause it with the rest, and remove it here. Mods that are off move into Containment's "
                         "library, and the empty disabled-mods folders are tidied away.", "small"))
        row = QHBoxLayout()
        none = QPushButton("Select none")
        none.clicked.connect(lambda: [b.setChecked(False) for b, _ in self.boxes])
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        self.go = QPushButton()
        self.go.setObjectName("primary")
        self.go.clicked.connect(self.accept)
        row.addWidget(none)
        row.addStretch()
        row.addWidget(close)
        row.addWidget(self.go)
        v.addLayout(row)
        for b in (none, close):
            b.setAutoDefault(False)
        self.go.setDefault(True)
        self._count()

    def fit(self):  # the list scrolls, so only the rest needs room
        pass

    def _count(self):
        n = sum(b.isChecked() for b, _ in self.boxes)
        self.go.setText(f"Take over {n}" if n else "Take over")
        self.go.setEnabled(bool(n))

    def chosen(self) -> list[Found]:
        return [f for b, f in self.boxes if b.isChecked()]
