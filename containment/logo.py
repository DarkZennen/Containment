"""The test-tube logo, drawn in code so it's sharp at any size, with a bubbling
animation for when the pointer is over it."""
from __future__ import annotations

import math
import random

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

TILE = QColor("#f4efe4")
INK = QColor("#8ec9cf")      # pale teal outline, readable on dark backgrounds
BUBBLE = QColor("#1d4348")   # dark bubbles, as in the original animation
ZOOM = 1.32                  # the tube fills the square now there is no tile
TOP, BOTTOM = QColor("#fcc12d"), QColor("#db780c")
FIZZ = QColor("#f7b928")
CYCLE = 2.8  # seconds per loop of the animation

# Tube in its own upright coordinates (64-unit tile), then tilted.
TX, TW, TY, TH = 26.0, 12.0, 15.0, 41.0   # left, width, top, height
LEVEL = 32.0                              # liquid surface at rest
TILT = -11.0


def _tube() -> QPainterPath:
    p = QPainterPath()
    r = TW / 2
    p.moveTo(TX, TY)
    p.lineTo(TX, TY + TH - r)
    p.arcTo(QRectF(TX, TY + TH - TW, TW, TW), 180, 180)
    p.lineTo(TX + TW, TY)
    return p


def _inside() -> QPainterPath:
    p = QPainterPath()
    r = TW / 2
    p.moveTo(TX, TY - 1)
    p.lineTo(TX, TY + TH - r)
    p.arcTo(QRectF(TX, TY + TH - TW, TW, TW), 180, 180)
    p.lineTo(TX + TW, TY - 1)
    p.closeSubpath()
    return p


# Fixed particle sets so every loop looks alike.
_rng = random.Random(7)
_DARK = [(_rng.uniform(TX + 2.8, TX + TW - 2.8), _rng.uniform(0, 1), _rng.uniform(0.8, 2.0), _rng.uniform(0.55, 0.9))
         for _ in range(6)]
_FIZZ = [(_rng.uniform(TX + 3, TX + TW - 3), _rng.uniform(0, 1), _rng.uniform(1.2, 2.6)) for _ in range(7)]


def _ease(x: float) -> float:
    return x * x * (3 - 2 * x)


def draw(p: QPainter, size: float, t: float | None = None, tile: bool = False, zoom: float = ZOOM,
         edge: QColor | None = None):
    """Draw the logo into a size×size square. t is seconds into the
    animation, or None for the still icon."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 64, size / 64)
    if tile:
        p.setPen(Qt.NoPen)
        p.setBrush(TILE)
        p.drawRoundedRect(QRectF(2, 2, 60, 60), 13, 13)
    if zoom != 1.0:
        p.translate(32, 33)
        p.scale(zoom, zoom)
        p.translate(-32, -33)
    p.translate(32, 33)
    p.rotate(TILT)
    p.translate(-32, -33)

    # How lively the liquid is: ramps up and settles each loop.
    ph = (t % CYCLE) / CYCLE if t is not None else 0.0
    energy = 0.0 if t is None else math.sin(math.pi * ph) ** 0.6
    clock = t or 0.0

    # Liquid with a wobbling, foamy surface.
    inside = _inside()
    p.save()
    p.setClipPath(inside)
    level = LEVEL - 1.5 * energy
    surf = QPainterPath()
    surf.moveTo(TX - 2, level)
    steps = 14
    for i in range(steps + 1):
        x = TX - 2 + (TW + 4) * i / steps
        y = level + energy * (1.1 * math.sin(clock * 9 + i * 0.9) - 0.9 * abs(math.sin(clock * 5.3 + i * 1.7)))
        surf.lineTo(x, y)
    surf.lineTo(TX + TW + 2, TY + TH + 2)
    surf.lineTo(TX - 2, TY + TH + 2)
    surf.closeSubpath()
    g = QLinearGradient(0, LEVEL - 2, 0, TY + TH)
    g.setColorAt(0, TOP)
    g.setColorAt(1, BOTTOM)
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawPath(surf)

    if t is not None:
        # Dark bubbles rising through the liquid.
        p.setBrush(BUBBLE)
        for x, off, r, speed in _DARK:
            k = (clock * speed + off) % 1.0
            y = (TY + TH - 4) - k * (TY + TH - 4 - level)
            fade = min(1.0, (1 - k) * 4) * min(1.0, k * 5) * min(1.0, energy * 2)
            if fade > 0.02:
                p.setOpacity(fade)
                wob = 0.8 * math.sin(clock * 6 + off * 9)
                p.drawEllipse(QPointF(x + wob, y), r * (0.7 + 0.3 * k), r * (0.7 + 0.3 * k))
        p.setOpacity(1)
    p.restore()

    # Glass: a faint sheen, then the outline and lip.
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 45))
    p.drawRoundedRect(QRectF(TX + 2.4, TY + 4, 1.4, TH - 14), 0.7, 0.7)
    lip = QPainterPath()
    lip.moveTo(TX - 1.2, TY + 2.2)
    lip.quadTo(TX - 3.6, TY + 0.2, TX - 1.6, TY - 1.4)
    lip.lineTo(TX + TW + 1.6, TY - 1.4)
    lip.quadTo(TX + TW + 3.6, TY + 0.2, TX + TW + 1.2, TY + 2.2)
    p.setBrush(Qt.NoBrush)
    if edge is not None:  # a pale rim so the dark outline shows on dark backgrounds
        p.setPen(QPen(edge, 4.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(_tube())
        p.drawPath(lip)
    p.setPen(QPen(INK, 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPath(_tube())
    p.drawPath(lip)

    if t is not None and energy > 0.05:
        # Fizz: yellow bubbles climbing out of the mouth and popping.
        p.setPen(Qt.NoPen)
        top = TY - 4
        for x, off, r in _FIZZ:
            k = (clock * 0.62 + off) % 1.0
            y = level - k * (level - top)
            if k < 0.82:
                a = min(1.0, k * 6) * energy
                p.setOpacity(a)
                p.setBrush(FIZZ)
                rr = r * (0.6 + 0.5 * k)
                p.drawEllipse(QPointF(x + 1.2 * math.sin(clock * 5 + off * 7), y), rr, rr)
            else:  # burst into specks
                q = (k - 0.82) / 0.18
                p.setOpacity((1 - q) * energy)
                p.setBrush(FIZZ)
                for j in range(6):
                    ang = j / 6 * 2 * math.pi + off * 5
                    d = 1.2 + 3 * _ease(q)
                    p.drawEllipse(QPointF(x + d * math.cos(ang), y - 1 + d * math.sin(ang)), 0.75, 0.75)
        p.setOpacity(1)
    p.restore()


def icon(size: int = 256) -> QIcon:
    ic = QIcon()
    for s in (16, 24, 32, 48, 64, 128, size):
        pm = QPixmap(s, s)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        draw(p, s)
        p.end()
        ic.addPixmap(pm)
    return ic


class Logo(QWidget):
    """The logo, bubbling while the pointer is over it."""
    def __init__(self, size: int = 40):
        super().__init__()
        self.setFixedSize(QSize(size, size))
        self.setAttribute(Qt.WA_Hover)
        self.setToolTip("Containment")
        self.clock = QElapsedTimer()
        self.t: float | None = None
        self.hover = False
        self.timer = QTimer(self, interval=33, timeout=self._tick)

    def enterEvent(self, e):
        self.hover = True
        if self.t is None:
            self.clock.start()
            self.t = 0.0
        self.timer.start()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.hover = False  # let the current loop settle, then stop
        super().leaveEvent(e)

    def _tick(self):
        t = self.clock.elapsed() / 1000
        if not self.hover and int(t // CYCLE) != int((self.t or 0) // CYCLE):
            self.t = None
            self.timer.stop()
        else:
            self.t = t
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        draw(p, self.width(), self.t)
        p.end()
