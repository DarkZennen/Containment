"""Colours, stylesheet and small shared widgets."""
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QDialog, QLabel, QSizePolicy

INK, PANEL, RAISED, LINE = "#12181a", "#192124", "#212b2f", "#2f3c41"
TEXT, DIM, AMBER, GREEN, RED = "#e4e9e6", "#93a3a3", "#f0a830", "#62c58a", "#ef7260"

QSS = f"""
* {{ color:{TEXT}; font-size:14px; }}
QWidget#root, QDialog, QMessageBox {{ background:{INK}; }}
QToolTip {{ background:{RAISED}; color:{TEXT}; border:1px solid {LINE}; padding:4px; }}
QFrame#panel {{ background:{PANEL}; border:1px solid {LINE}; border-radius:6px; }}
QLabel {{ background:transparent; }}
QLabel#h1 {{ font-size:21px; font-weight:700; }}
QLabel#h2 {{ font-size:18px; font-weight:600; }}
QLabel#dim, QLabel#small {{ color:{DIM}; }}
QLabel#small {{ font-size:13px; }}
QPushButton, QToolButton {{ background:{RAISED}; border:1px solid {LINE}; border-radius:5px; padding:7px 13px; }}
QPushButton:hover, QToolButton:hover {{ border-color:{DIM}; }}
QPushButton:focus, QLineEdit:focus, QListWidget:focus {{ border-color:{AMBER}; }}
QPushButton:disabled {{ color:#62706f; border-color:#263034; }}
QPushButton#primary {{ background:{AMBER}; border-color:{AMBER}; color:#1b1404; font-weight:600; }}
QPushButton#primary:hover {{ background:#ffbd4d; }}
QPushButton#primary:disabled {{ background:#4a3b1c; border-color:#4a3b1c; color:#8d7a52; }}
QPushButton#danger {{ color:{RED}; }}
QPushButton::menu-indicator, QToolButton::menu-indicator {{ image:none; width:0; }}
QLineEdit, QPlainTextEdit {{ background:{INK}; border:1px solid {LINE}; border-radius:5px; padding:7px 10px; selection-background-color:{AMBER}; selection-color:#1b1404; }}
QPushButton#tab {{ background:transparent; border:0; border-bottom:2px solid transparent; border-radius:0; color:{DIM}; padding:7px 4px; margin-right:16px; font-size:15px; font-weight:600; }}
QPushButton#tab:hover, QPushButton#tab:focus {{ color:{TEXT}; }}
QPushButton#tab:checked {{ color:{TEXT}; border-bottom-color:{AMBER}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background:transparent; }}
QComboBox {{ background:{RAISED}; border:1px solid {LINE}; border-radius:5px; padding:7px 13px; }}
QComboBox:focus {{ border-color:{AMBER}; }}
QComboBox::drop-down {{ border:0; width:0; }}
QComboBox QAbstractItemView {{ background:{RAISED}; border:1px solid {LINE}; selection-background-color:{LINE}; selection-color:{TEXT}; outline:0; }}
QListWidget {{ background:{PANEL}; border:1px solid {LINE}; border-radius:6px; outline:0; }}
QListWidget::item {{ border-bottom:1px solid #243034; }}
QListWidget::item:selected {{ background:{RAISED}; color:{TEXT}; }}
QListWidget::item {{ padding:4px 6px; }}
QMenu {{ background:{RAISED}; border:1px solid {LINE}; padding:5px; }}
QMenu::item {{ padding:7px 20px; border-radius:4px; }}
QMenu::item:selected {{ background:{LINE}; }}
QMenu::separator {{ height:1px; background:{LINE}; margin:5px; }}
QProgressBar {{ background:{INK}; border:0; border-radius:2px; max-height:4px; }}
QProgressBar::chunk {{ background:{AMBER}; border-radius:2px; }}
QSplitter::handle {{ background:transparent; width:10px; }}
QScrollBar:vertical {{ background:transparent; width:11px; }}
QScrollBar::handle:vertical {{ background:{LINE}; border-radius:5px; min-height:30px; }}
QScrollBar:horizontal {{ background:transparent; height:11px; }}
QScrollBar::handle:horizontal {{ background:{LINE}; border-radius:5px; min-width:30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height:0; width:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
* {{ dialogbuttonbox-buttons-have-icons:0; }}
"""


class Switch(QAbstractButton):
    def __init__(self, on=False, label=""):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(on)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(44, 26)
        self.setAccessibleName(label)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(2, 3, 40, 20)
        on = self.isChecked()
        p.setPen(QPen(QColor(AMBER if self.hasFocus() else GREEN if on else "#5a6a6d"), 1.4))
        p.setBrush(QColor("#2c6545" if on else INK))
        p.drawRoundedRect(r, 10, 10)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#eafff2" if on else DIM))
        p.drawEllipse(QPointF(r.right() - 10 if on else r.left() + 10, r.center().y()), 6.5, 6.5)


class Elide(QLabel):
    """One-line label that shortens with an ellipsis rather than widening."""
    def __init__(self, text="", name="", mode=Qt.ElideRight):
        super().__init__()
        self.full, self.mode = text, mode
        self.setObjectName(name)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def set(self, t):
        self.full = t
        self.setToolTip(t)
        self.resizeEvent(None)

    def resizeEvent(self, _):
        self.setText(self.fontMetrics().elidedText(self.full, self.mode, max(20, self.width())))



class FitDialog(QDialog):
    """A dialog that is always at least as tall as its contents need at its
    current width, so wrapped text and buttons are never squeezed."""
    def fit(self):
        lay = self.layout()
        if not lay:
            return
        lay.activate()
        w = self.width()
        h = lay.totalHeightForWidth(w) if lay.hasHeightForWidth() else lay.totalSizeHint().height()
        h = max(h, lay.totalMinimumSize().height())
        if self.minimumHeight() != h:
            self.setMinimumHeight(h)
        if self.height() < h:
            self.resize(w, h)

    def showEvent(self, e):
        super().showEvent(e)
        self.fit()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.size().width() != e.oldSize().width():
            QTimer.singleShot(0, self.fit)

    def changed(self):
        """Call after text inside changes."""
        QTimer.singleShot(0, self.fit)
