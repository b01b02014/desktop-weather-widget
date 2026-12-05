"""
Vector weather icons drawn with QPainter.

Emoji render inconsistently (and often monochrome) in Qt on Windows, so the
widget draws its own icons. Every icon is drawn inside a square QRectF and
scales cleanly to any size.
"""

import math

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

SUN = QColor("#FFC94D")
SUN_EDGE = QColor("#FF9F1C")
MOON = QColor("#E8E4FF")
CLOUD_TOP = QColor("#F4F7FB")
CLOUD_BOTTOM = QColor("#C9D3E1")
DARK_CLOUD_TOP = QColor("#AEB9C9")
DARK_CLOUD_BOTTOM = QColor("#7D8AA0")
RAIN = QColor("#4FC3F7")
SNOW = QColor("#FFFFFF")
BOLT = QColor("#FFD54F")
FOG = QColor("#CFD8DC")


def icon_kind(code):
    """Map a WMO weather code to an icon kind."""
    if code is None:
        return "cloudy"
    code = int(code)
    if code == 0:
        return "clear"
    if code == 1:
        return "mostly_clear"
    if code == 2:
        return "partly"
    if code == 3:
        return "cloudy"
    if code in (45, 48):
        return "fog"
    if code in (51, 53, 55, 56, 57):
        return "drizzle"
    if code in (61, 63, 66, 80, 81):
        return "rain"
    if code in (65, 67, 82):
        return "heavy_rain"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code in (95, 96, 99):
        return "thunder"
    return "cloudy"


def _sun(p, cx, cy, r, rays=True):
    if rays:
        pen = QPen(SUN, r * 0.22, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        for i in range(8):
            a = i * math.pi / 4
            p.drawLine(QPointF(cx + math.cos(a) * r * 1.35, cy + math.sin(a) * r * 1.35),
                       QPointF(cx + math.cos(a) * r * 1.75, cy + math.sin(a) * r * 1.75))
    grad = QLinearGradient(cx, cy - r, cx, cy + r)
    grad.setColorAt(0, SUN)
    grad.setColorAt(1, SUN_EDGE)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(grad))
    p.drawEllipse(QPointF(cx, cy), r, r)


def _moon(p, cx, cy, r):
    path = QPainterPath()
    path.addEllipse(QPointF(cx, cy), r, r)
    cut = QPainterPath()
    cut.addEllipse(QPointF(cx + r * 0.55, cy - r * 0.35), r * 0.85, r * 0.85)
    p.setPen(Qt.NoPen)
    p.setBrush(MOON)
    p.drawPath(path.subtracted(cut))


def _cloud(p, rect, dark=False):
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    path = QPainterPath()
    path.addRoundedRect(QRectF(x, y + h * 0.45, w, h * 0.55), h * 0.27, h * 0.27)
    path.addEllipse(QRectF(x + w * 0.12, y + h * 0.18, w * 0.42, h * 0.72))
    path.addEllipse(QRectF(x + w * 0.36, y, w * 0.5, h * 0.85))
    path = path.simplified()
    grad = QLinearGradient(x, y, x, y + h)
    grad.setColorAt(0, DARK_CLOUD_TOP if dark else CLOUD_TOP)
    grad.setColorAt(1, DARK_CLOUD_BOTTOM if dark else CLOUD_BOTTOM)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(grad))
    p.drawPath(path)


def _drops(p, s, ox, oy, count, heavy=False, color=RAIN):
    pen = QPen(color, s * (0.07 if heavy else 0.055), Qt.SolidLine, Qt.RoundCap)
    p.setPen(pen)
    step = s * 0.2
    length = s * (0.2 if heavy else 0.14)
    start = ox + s * 0.5 - step * (count - 1) / 2
    for i in range(count):
        x = start + i * step
        y = oy + (s * 0.05 if i % 2 else 0)
        p.drawLine(QPointF(x, y), QPointF(x - length * 0.35, y + length))


def _flakes(p, s, ox, oy):
    p.setPen(Qt.NoPen)
    p.setBrush(SNOW)
    r = s * 0.045
    for dx, dy in ((0.3, 0.0), (0.5, 0.08), (0.7, 0.0), (0.4, 0.17), (0.6, 0.17)):
        p.drawEllipse(QPointF(ox + s * dx, oy + s * dy), r, r)


def draw_weather_icon(p: QPainter, rect: QRectF, code, is_day=True):
    """Draw the icon for WMO `code` inside `rect`."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    s = min(rect.width(), rect.height())
    ox = rect.x() + (rect.width() - s) / 2
    oy = rect.y() + (rect.height() - s) / 2
    kind = icon_kind(code)

    def celestial(cx, cy, r, rays=True):
        if is_day:
            _sun(p, cx, cy, r, rays)
        else:
            _moon(p, cx, cy, r * 1.1)

    if kind == "clear":
        celestial(ox + s * 0.5, oy + s * 0.5, s * 0.24)
    elif kind in ("mostly_clear", "partly"):
        celestial(ox + s * 0.38, oy + s * 0.36, s * 0.19)
        cloud_w = 0.62 if kind == "partly" else 0.5
        _cloud(p, QRectF(ox + s * (0.92 - cloud_w), oy + s * 0.46, s * cloud_w, s * cloud_w * 0.62))
    elif kind == "cloudy":
        _cloud(p, QRectF(ox + s * 0.06, oy + s * 0.18, s * 0.62, s * 0.4), dark=True)
        _cloud(p, QRectF(ox + s * 0.22, oy + s * 0.34, s * 0.72, s * 0.46))
    elif kind == "fog":
        _cloud(p, QRectF(ox + s * 0.14, oy + s * 0.12, s * 0.72, s * 0.44))
        pen = QPen(FOG, s * 0.06, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        for i, (a, b) in enumerate(((0.12, 0.78), (0.24, 0.9), (0.1, 0.7))):
            y = oy + s * (0.66 + i * 0.11)
            p.drawLine(QPointF(ox + s * a, y), QPointF(ox + s * b, y))
    else:
        dark = kind in ("heavy_rain", "thunder")
        if kind == "drizzle" and is_day:
            _sun(p, ox + s * 0.36, oy + s * 0.3, s * 0.15)
        _cloud(p, QRectF(ox + s * 0.12, oy + s * 0.14, s * 0.76, s * 0.48), dark=dark)
        base = oy + s * 0.68
        if kind == "drizzle":
            _drops(p, s, ox, base, 2)
        elif kind == "rain":
            _drops(p, s, ox, base, 3)
        elif kind == "heavy_rain":
            _drops(p, s, ox, base, 4, heavy=True)
        elif kind == "snow":
            _flakes(p, s, ox, base)
        elif kind == "thunder":
            bolt = QPainterPath()
            pts = [(0.52, 0.56), (0.38, 0.78), (0.5, 0.78), (0.42, 0.96), (0.64, 0.7), (0.52, 0.7), (0.6, 0.56)]
            bolt.moveTo(ox + s * pts[0][0], oy + s * pts[0][1])
            for x, y in pts[1:]:
                bolt.lineTo(ox + s * x, oy + s * y)
            bolt.closeSubpath()
            p.setPen(Qt.NoPen)
            p.setBrush(BOLT)
            p.drawPath(bolt)
    p.restore()


def weather_pixmap(code, size, is_day=True, device_pixel_ratio=1.0):
    """Return a transparent pixmap with the icon (for QLabel use)."""
    pm = QPixmap(int(size * device_pixel_ratio), int(size * device_pixel_ratio))
    pm.setDevicePixelRatio(device_pixel_ratio)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    draw_weather_icon(p, QRectF(0, 0, size, size), code, is_day)
    p.end()
    return pm
