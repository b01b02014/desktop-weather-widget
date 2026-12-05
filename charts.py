"""
Custom painted widgets: the 24-hour day chart and the temperature range bar.
"""

from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import (QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen)
from PyQt5.QtWidgets import QSizePolicy, QWidget

from weather_icons import draw_weather_icon

TEMP_LINE = QColor("#FFB74D")
TEMP_FILL_TOP = QColor(255, 167, 38, 110)
TEMP_FILL_BOTTOM = QColor(255, 167, 38, 0)
RAIN_BAR = QColor("#4FC3F7")
GRID = QColor(255, 255, 255, 28)
TEXT_DIM = QColor(255, 255, 255, 150)
TEXT = QColor(255, 255, 255, 230)
NIGHT = QColor(10, 15, 35, 70)
MARKER = QColor("#FFFFFF")


def _smooth_path(points):
    """Catmull-Rom spline through points, as cubic Bézier segments."""
    path = QPainterPath()
    if not points:
        return path
    path.moveTo(points[0])
    if len(points) < 3:
        for pt in points[1:]:
            path.lineTo(pt)
        return path
    for i in range(len(points) - 1):
        p0 = points[i - 1] if i > 0 else points[i]
        p1, p2 = points[i], points[i + 1]
        p3 = points[i + 2] if i + 2 < len(points) else p2
        c1 = QPointF(p1.x() + (p2.x() - p0.x()) / 6, p1.y() + (p2.y() - p0.y()) / 6)
        c2 = QPointF(p2.x() - (p3.x() - p1.x()) / 6, p2.y() - (p3.y() - p1.y()) / 6)
        path.cubicTo(c1, c2, p2)
    return path


class DayChart(QWidget):
    """
    24 hours of one day: temperature curve (top) + precipitation bars (bottom),
    night shading, weather icons every 3 h and a marker on the current hour.
    Hovering moves the marker; `inspectChanged(index)` reports the hour shown.
    """

    inspectChanged = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hours = []
        self.now_index = None        # hour index matching "now" (or same hour on other days)
        self.now_fraction = 0.0      # minutes / 60 for the marker position
        self.hover_index = None
        self.scale = 1.0
        self.temp_fmt = lambda c: f"{round(c)}°"
        self.precip_fmt = lambda mm: f"{mm:.1f}"
        self.hour_label = lambda h: f"{h:02d}"
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_NoSystemBackground)

    # -- API ---------------------------------------------------------------
    def setScale(self, scale):
        self.scale = scale
        self.setFixedHeight(int(190 * scale))
        self.update()

    def setFormatters(self, temp_fmt, precip_fmt, hour_label):
        self.temp_fmt, self.precip_fmt, self.hour_label = temp_fmt, precip_fmt, hour_label
        self.update()

    def setData(self, hours, now_index=None, now_fraction=0.0):
        self.hours = list(hours or [])
        self.now_index = now_index
        self.now_fraction = now_fraction
        self.hover_index = None
        self.update()

    def inspectedIndex(self):
        if self.hover_index is not None:
            return self.hover_index
        return self.now_index

    # -- geometry ------------------------------------------------------------
    def _layout(self):
        s = self.scale
        w, h = self.width(), self.height()
        pad_x = 6 * s
        icon_h = 20 * s
        label_h = 16 * s
        axis_h = 16 * s
        plot = QRectF(pad_x, icon_h + 4 * s + label_h, w - 2 * pad_x, h - icon_h - 4 * s - label_h - axis_h)
        rain_h = plot.height() * 0.30
        temp_rect = QRectF(plot.x(), plot.y(), plot.width(), plot.height() - rain_h - 6 * s)
        rain_rect = QRectF(plot.x(), plot.bottom() - rain_h, plot.width(), rain_h)
        return plot, temp_rect, rain_rect, icon_h, axis_h

    def _x(self, plot, i):
        n = max(len(self.hours), 1)
        return plot.x() + (i + 0.5) * plot.width() / n

    def _index_at(self, x):
        if not self.hours:
            return None
        plot = self._layout()[0]
        n = len(self.hours)
        i = int((x - plot.x()) / (plot.width() / n))
        return max(0, min(n - 1, i))

    # -- events ----------------------------------------------------------------
    def mouseMoveEvent(self, event):
        idx = self._index_at(event.pos().x())
        if idx != self.hover_index:
            self.hover_index = idx
            self.inspectChanged.emit(-1 if idx is None else idx)
            self.update()
        event.ignore()  # let the window keep handling drags

    def leaveEvent(self, event):
        if self.hover_index is not None:
            self.hover_index = None
            self.inspectChanged.emit(-1 if self.now_index is None else self.now_index)
            self.update()
        super().leaveEvent(event)

    # -- painting ----------------------------------------------------------------
    def paintEvent(self, event):
        if not self.hours:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        s = self.scale
        plot, temp_rect, rain_rect, icon_h, axis_h = self._layout()
        n = len(self.hours)
        col_w = plot.width() / n

        small = QFont(self.font())
        small.setPixelSize(max(9, int(11 * s)))
        p.setFont(small)
        fm = QFontMetricsF(small)

        # Night shading
        p.setPen(Qt.NoPen)
        p.setBrush(NIGHT)
        i = 0
        while i < n:
            if not self.hours[i].is_day:
                j = i
                while j < n and not self.hours[j].is_day:
                    j += 1
                p.drawRoundedRect(QRectF(plot.x() + i * col_w, plot.y() - 2 * s, (j - i) * col_w,
                                         plot.height() + 2 * s), 6 * s, 6 * s)
                i = j
            else:
                i += 1

        # Baseline grid
        p.setPen(QPen(GRID, 1))
        p.drawLine(QPointF(plot.x(), rain_rect.bottom()), QPointF(plot.right(), rain_rect.bottom()))

        # Precipitation bars (opacity follows probability)
        max_mm = max([h.precip for h in self.hours] + [1.0])
        bar_w = max(2.0, col_w * 0.62)
        for i, h in enumerate(self.hours):
            if h.precip <= 0 and h.precip_prob < 10:
                continue
            x = self._x(plot, i)
            bh = rain_rect.height() * min(h.precip / max_mm, 1.0)
            if h.precip > 0:
                bh = max(bh, 2.5 * s)
            color = QColor(RAIN_BAR)
            color.setAlpha(int(90 + 1.6 * max(0, min(h.precip_prob, 100))))
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            if bh > 0:
                p.drawRoundedRect(QRectF(x - bar_w / 2, rain_rect.bottom() - bh, bar_w, bh), 2 * s, 2 * s)
            elif h.precip_prob >= 10:
                # chance of rain but no amount: small dot
                faint = QColor(RAIN_BAR)
                faint.setAlpha(int(40 + 1.5 * h.precip_prob))
                p.setBrush(faint)
                p.drawEllipse(QPointF(x, rain_rect.bottom() - 2 * s), 1.6 * s, 1.6 * s)

        # Rain amount labels on the largest bars (max 3, >= 0.5 mm)
        wet = sorted([(h.precip, i) for i, h in enumerate(self.hours) if h.precip >= 0.5], reverse=True)[:3]
        p.setPen(QColor(RAIN_BAR).lighter(130))
        for mm, i in wet:
            x = self._x(plot, i)
            bh = rain_rect.height() * min(mm / max_mm, 1.0)
            txt = self.precip_fmt(mm)
            tw = fm.horizontalAdvance(txt)
            p.drawText(QRectF(x - tw / 2 - 2, rain_rect.bottom() - bh - fm.height(), tw + 4, fm.height()),
                       Qt.AlignCenter, txt)

        # Temperature curve
        temps = [h.temp for h in self.hours]
        t_min, t_max = min(temps), max(temps)
        if t_max - t_min < 4:
            mid = (t_max + t_min) / 2
            t_min, t_max = mid - 2, mid + 2

        def ty(t):
            return temp_rect.bottom() - (t - t_min) / (t_max - t_min) * temp_rect.height()

        pts = [QPointF(self._x(plot, i), ty(t)) for i, t in enumerate(temps)]
        curve = _smooth_path(pts)
        fill = QPainterPath(curve)
        fill.lineTo(pts[-1].x(), temp_rect.bottom())
        fill.lineTo(pts[0].x(), temp_rect.bottom())
        fill.closeSubpath()
        grad = QLinearGradient(0, temp_rect.top(), 0, temp_rect.bottom())
        grad.setColorAt(0, TEMP_FILL_TOP)
        grad.setColorAt(1, TEMP_FILL_BOTTOM)
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawPath(fill)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(TEMP_LINE, 2.4 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(curve)

        # Every 3 h: icon on top, temperature above the curve, hour on the axis
        icon_size = icon_h
        for i, h in enumerate(self.hours):
            if h.time.hour % 3 != 0:
                continue
            x = self._x(plot, i)
            draw_weather_icon(p, QRectF(x - icon_size / 2, 0, icon_size, icon_size), h.code, h.is_day)
            p.setPen(TEXT)
            txt = self.temp_fmt(h.temp)
            tw = fm.horizontalAdvance(txt)
            p.drawText(QRectF(x - tw / 2 - 4, pts[i].y() - fm.height() - 3 * s, tw + 8, fm.height()),
                       Qt.AlignCenter, txt)
            p.setPen(TEXT_DIM)
            lbl = self.hour_label(h.time.hour)
            lw = fm.horizontalAdvance(lbl)
            p.drawText(QRectF(x - lw / 2 - 4, self.height() - axis_h, lw + 8, axis_h),
                       Qt.AlignCenter, lbl)

        # Marker: hovered hour, otherwise "now"
        idx = self.inspectedIndex()
        if idx is not None and 0 <= idx < n:
            frac = 0.0 if self.hover_index is not None else self.now_fraction
            x = self._x(plot, idx) + (frac - 0.5) * col_w if self.hover_index is None else self._x(plot, idx)
            x = max(plot.x(), min(plot.right(), x))
            pen = QPen(MARKER, 1.2 * s, Qt.DashLine)
            pen.setDashPattern([3, 3])
            p.setPen(pen)
            p.drawLine(QPointF(x, plot.y() - 2 * s), QPointF(x, rain_rect.bottom()))
            # point on the curve (interpolated for "now")
            t = temps[idx]
            if self.hover_index is None and frac > 0.5 and idx + 1 < n:
                t = t + (temps[idx + 1] - t) * (frac - 0.5)
            elif self.hover_index is None and frac < 0.5 and idx > 0:
                t = t - (t - temps[idx - 1]) * (0.5 - frac)
            p.setPen(QPen(QColor(20, 24, 36), 2 * s))
            p.setBrush(MARKER)
            p.drawEllipse(QPointF(x, ty(t)), 4.5 * s, 4.5 * s)
        p.end()


class TempRangeBar(QWidget):
    """Rounded bar showing a day's min..max inside the min..max of all days."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lo = self.hi = 0.0
        self.global_lo, self.global_hi = 0.0, 1.0
        self.marker = None
        self.scale = 1.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def setScale(self, scale):
        self.scale = scale
        self.setFixedHeight(int(8 * scale))
        self.setMinimumWidth(int(50 * scale))

    def setRange(self, lo, hi, global_lo, global_hi, marker=None):
        self.lo, self.hi = lo, hi
        self.global_lo, self.global_hi = global_lo, max(global_hi, global_lo + 0.1)
        self.marker = marker
        self.update()

    @staticmethod
    def _color(t):
        stops = [(-10, QColor("#7C9CFF")), (5, QColor("#4FC3F7")), (15, QColor("#81C784")),
                 (24, QColor("#FFD54F")), (32, QColor("#FF8A65")), (40, QColor("#E53935"))]
        if t <= stops[0][0]:
            return stops[0][1]
        for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
            if t <= t1:
                k = (t - t0) / (t1 - t0)
                return QColor(int(c0.red() + (c1.red() - c0.red()) * k),
                              int(c0.green() + (c1.green() - c0.green()) * k),
                              int(c0.blue() + (c1.blue() - c0.blue()) * k))
        return stops[-1][1]

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect())
        rad = r.height() / 2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 30))
        p.drawRoundedRect(r, rad, rad)
        span = self.global_hi - self.global_lo
        x0 = r.x() + (self.lo - self.global_lo) / span * r.width()
        x1 = r.x() + (self.hi - self.global_lo) / span * r.width()
        seg = QRectF(x0, r.y(), max(x1 - x0, r.height()), r.height())
        grad = QLinearGradient(seg.left(), 0, seg.right(), 0)
        grad.setColorAt(0, self._color(self.lo))
        grad.setColorAt(1, self._color(self.hi))
        p.setBrush(grad)
        p.drawRoundedRect(seg, rad, rad)
        if self.marker is not None:
            mx = r.x() + (self.marker - self.global_lo) / span * r.width()
            p.setBrush(QColor("white"))
            p.setPen(QPen(QColor(20, 24, 36), 1.5))
            p.drawEllipse(QPointF(mx, r.center().y()), rad + 1, rad + 1)
        p.end()
