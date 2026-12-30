"""
Desktop Weather Widget - main window.

Layout (top to bottom):
    header      city, refresh / settings / lock / hide buttons
    date line   localized date, holiday chip, clock
    hero        weather icon, temperature, description, high/low, feels like
    chips       humidity, wind (weak/moderate/strong), UV (low/moderate/high), air quality
    rain pill   "Rain in 45 min (80%)" / "No rain expected today"
    day chart   24 h temperature curve + rain bars, marker on the current hour
    forecast    5 days / 7 days (list) or 16 days (calendar); click a day to show its 24 h chart
    footer      last update, offline state, resize grip
"""

import json
import os
import sys
import threading
from datetime import datetime

import requests
from PyQt5.QtCore import QLocale, QObject, QPoint, QRect, QSettings, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (QAction, QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu,
                             QMessageBox, QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget)

import placement
from charts import DayChart, TempRangeBar
from i18n import (DEFAULT_LANGUAGE, SERVICE_LANGUAGE_CODES, TRANSLATIONS,
                  detect_system_language)
from weather_icons import weather_pixmap
from weather_service import FORECAST_DAYS, WeatherError, fetch_weather, windows_location_enabled

try:
    import holidays as holidays_lib
    HOLIDAYS_AVAILABLE = True
except ImportError:  # pragma: no cover
    holidays_lib = None
    HOLIDAYS_AVAILABLE = False

APP_NAME = "WeatherWidget"
BASE_WIDTH = 400
ACCENT = "#5AA9FF"

FORECAST_VIEWS = (5, 7, FORECAST_DAYS)      # days shown; the last one is drawn as a calendar
LIST_ROWS = 7
CALENDAR_WEEKS = 4      # 16 days starting on a Sunday touch 4 Monday-to-Sunday weeks

WEEKDAY_KEYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
MONTH_KEYS = ['january', 'february', 'march', 'april', 'may', 'june', 'july',
              'august', 'september', 'october', 'november', 'december']

WEATHER_KEYS = {
    0: "clear", 1: "mostly_clear", 2: "partly_cloudy", 3: "cloudy", 45: "fog", 48: "fog_frost",
    51: "light_rain", 53: "rain", 55: "heavy_rain", 56: "freezing_rain", 57: "heavy_freezing_rain",
    61: "light_rain", 63: "rain", 65: "heavy_rain", 66: "freezing_rain", 67: "heavy_freezing_rain",
    71: "light_snow", 73: "snow", 75: "heavy_snow", 77: "snow_grains",
    80: "light_showers", 81: "showers", 82: "heavy_showers", 85: "snow_showers", 86: "snow_showers",
    95: "thunderstorm", 96: "thunderstorm_hail", 99: "heavy_thunderstorm_hail",
}
SNOW_CODES = {71, 73, 75, 77, 85, 86}
STORM_CODES = {95, 96, 99}

FONT_FAMILIES = {
    "en": ["Segoe UI Variable Text", "Segoe UI", "Microsoft JhengHei UI", "Yu Gothic UI", "Malgun Gothic"],
    "zh_TW": ["Segoe UI Variable Text", "Segoe UI", "Microsoft JhengHei UI", "Microsoft JhengHei",
              "PingFang TC", "Noto Sans CJK TC"],
    "zh_CN": ["Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei",
              "PingFang SC", "Noto Sans CJK SC"],
    "ja": ["Segoe UI Variable Text", "Segoe UI", "Yu Gothic UI", "Meiryo UI", "Hiragino Sans",
           "Noto Sans CJK JP"],
    "ko": ["Segoe UI Variable Text", "Segoe UI", "Malgun Gothic", "Apple SD Gothic Neo", "Noto Sans CJK KR"],
}


# ---------------------------------------------------------------------------
# Small widgets
# ---------------------------------------------------------------------------

class _FetchBridge(QObject):
    finished = pyqtSignal(object)
    failed = pyqtSignal(object)


class ClickableFrame(QFrame):
    clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._press = None
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press = event.globalPos()
            event.accept()

    def mouseReleaseEvent(self, event):
        if self._press is not None and (event.globalPos() - self._press).manhattanLength() < 6:
            self.clicked.emit()
        self._press = None


class ResizeGrip(QWidget):
    """Bottom-right corner handle: drag to scale the whole widget."""

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self._start = None
        self.setCursor(Qt.SizeFDiagCursor)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._apply)
        self._pending = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.host.widget_locked:
            self._start = (event.globalPos(), self.host.ui_scale)
            event.accept()

    def mouseMoveEvent(self, event):
        if self._start is None:
            return
        pos0, scale0 = self._start
        width0 = BASE_WIDTH * scale0
        dx = event.globalPos().x() - pos0.x()
        dy = event.globalPos().y() - pos0.y()
        # follow whichever direction moved more (height grows ~2.2x faster than width)
        delta = dx if abs(dx) >= abs(dy * 0.45) else dy * 0.45
        self._pending = max(0.7, min(2.0, scale0 * (width0 + delta) / width0))
        if not self._timer.isActive():
            self._timer.start(40)

    def mouseReleaseEvent(self, event):
        if self._start is not None:
            self._start = None
            self._apply()
            self.host.saveSettings()
            self.host.applyPosition()

    def isActive(self):
        return self._start is not None

    def _apply(self):
        if self._pending is not None:
            self.host.setUiScale(self._pending, save=False)
            self._pending = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(255, 255, 255, 90), 1.4))
        w, h = self.width(), self.height()
        for k in (0.35, 0.6, 0.85):
            p.drawLine(int(w * k), h - 2, w - 2, int(h * k))
        p.end()


# ---------------------------------------------------------------------------
# Main widget
# ---------------------------------------------------------------------------

class WeatherWidget(QWidget):
    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnBottomHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Desktop Weather")

        self.settings = QSettings('WeatherWidget', 'Settings')
        self.session = requests.Session()
        self.translations = TRANSLATIONS
        self.data = None
        self.selected_day = 0
        self.location_country = None
        self._holiday_cache = {}
        self._reverse_cache = {}
        self._fetching = False
        self._pending_fetch = False
        self._last_error = None
        self._retry_delay = 30
        self._windows_warning_shown = False
        self._drag_offset = None
        self._home = None               # where the user put the widget, see placement.py
        self._last_tick = datetime.now()
        self._last_date = datetime.now().date()
        self.settings_dialog = None

        self._bridge = _FetchBridge()
        self._bridge.finished.connect(self._onFetched)
        self._bridge.failed.connect(self._onFetchFailed)

        self.loadSettings()
        self.applyAppFont()
        self.buildUi()
        self.initTray()
        self.applyStyle()
        self.retranslate()
        self.restorePosition()
        self.watchScreens()

        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self._tick)
        self.clock_timer.start(1000)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh)
        self.refresh_timer.start(self.refresh_minutes * 60 * 1000)

        self.retry_timer = QTimer(self)
        self.retry_timer.setSingleShot(True)
        self.retry_timer.timeout.connect(self.refresh)

        self._tick()
        QTimer.singleShot(50, self.refresh)

    # ------------------------------------------------------------------ i18n
    def t(self, key):
        lang = self.translations.get(self.current_language) or self.translations[DEFAULT_LANGUAGE]
        if key in lang:
            return lang[key]
        return self.translations[DEFAULT_LANGUAGE].get(key, key)

    def px(self, n):
        return max(1, int(round(n * self.ui_scale)))

    def applyAppFont(self):
        app = QApplication.instance()
        font = QFont(app.font())
        families = FONT_FAMILIES.get(self.current_language, FONT_FAMILIES["en"])
        if hasattr(font, "setFamilies"):
            font.setFamilies(families)
        else:  # Qt < 5.13
            font.setFamily(families[1])
        font.setHintingPreference(QFont.PreferNoHinting)
        app.setFont(font)
        self.setFont(font)

    # ------------------------------------------------------------- settings
    def loadSettings(self):
        s = self.settings
        lang = s.value('language', '', type=str)
        self.current_language = lang if lang in TRANSLATIONS else detect_system_language(QLocale.system().name())
        if self.current_language not in TRANSLATIONS:
            self.current_language = DEFAULT_LANGUAGE

        mode = s.value('location_mode', '', type=str)
        city = None
        raw_city = s.value('location_city', '', type=str)
        if raw_city:
            try:
                city = json.loads(raw_city)
            except ValueError:
                city = None
        if not mode:  # migrate settings from v2.x
            if s.value('location_source', 'api', type=str) == 'windows':
                mode = 'windows'
            elif not s.value('use_auto_location', True, type=bool):
                mode = 'city'
                city = {"name": s.value('current_location', '', type=str)}
            else:
                mode = 'auto'
        self.location_cfg = {"mode": mode, "city": city}

        self.refresh_minutes = s.value('refresh_minutes', 60, type=int)
        self.bg_opacity = s.value('bg_opacity', 88, type=int)
        self.ui_scale = s.value('ui_scale', 1.0, type=float)
        self.temperature_unit = s.value('temperature_unit', 'celsius', type=str)
        self.time_format = s.value('time_format', '24h', type=str)
        self.unit_system = s.value('unit_system', 'metric', type=str)
        self.widget_locked = s.value('widget_locked', False, type=bool)
        self.click_through = s.value('click_through', False, type=bool)
        self.forecast_view = s.value('forecast_view', FORECAST_VIEWS[0], type=int)
        if self.forecast_view not in FORECAST_VIEWS:
            self.forecast_view = FORECAST_VIEWS[0]

    def saveSettings(self):
        s = self.settings
        s.setValue('language', self.current_language)
        s.setValue('location_mode', self.location_cfg.get("mode", "auto"))
        s.setValue('location_city', json.dumps(self.location_cfg.get("city")) if self.location_cfg.get("city") else '')
        s.setValue('refresh_minutes', self.refresh_minutes)
        s.setValue('bg_opacity', self.bg_opacity)
        s.setValue('ui_scale', self.ui_scale)
        s.setValue('temperature_unit', self.temperature_unit)
        s.setValue('time_format', self.time_format)
        s.setValue('unit_system', self.unit_system)
        s.setValue('widget_locked', self.widget_locked)
        s.setValue('click_through', self.click_through)
        s.setValue('forecast_view', self.forecast_view)

    # ------------------------------------------------------------- position
    def restorePosition(self):
        try:
            home = json.loads(self.settings.value('window_home', '', type=str))
            home["offset"] = [int(home["offset"][0]), int(home["offset"][1])]
            self._home = home
        except (ValueError, KeyError, TypeError, IndexError):
            # first run, or a position saved by an older version
            pos = QPoint(self.settings.value('window_x', 100, type=int),
                         self.settings.value('window_y', 100, type=int))
            screens = QApplication.screens()
            self._home = placement.make_home(QRect(pos, self.size()), screens)
            if self._home is not None:
                self.settings.setValue('window_home', json.dumps(self._home))
            else:
                self._home = {"offset": [100, 100]}
        self.applyPosition()

    def rememberPosition(self):
        """The user chose this spot: it becomes the home position."""
        home = placement.make_home(self.geometry(), QApplication.screens())
        if home is not None:
            self._home = home
            self.settings.setValue('window_home', json.dumps(home))

    def _targetPosition(self):
        return placement.target_position(self._home, self.size(), QApplication.screens(),
                                         QApplication.primaryScreen())

    def _isBeingMoved(self):
        return self._drag_offset is not None or self.grip.isActive()

    def applyPosition(self):
        if self._home is None or self._isBeingMoved():
            return
        target = self._targetPosition()
        if target is not None and target != self.pos():
            self.move(target)

    def _checkPosition(self):
        """Undo moves the user did not make: any move while locked, or ending up off-screen."""
        if self._home is None or self._isBeingMoved() or not self.isVisible():
            return
        target = self._targetPosition()
        if target is None:
            return
        # a couple of px of slack: positions are rounded on scaled displays
        moved = (target - self.pos()).manhattanLength() > 4
        if moved and (self.widget_locked
                      or not placement.is_reachable(self.geometry(), QApplication.screens())):
            self.move(target)

    def watchScreens(self):
        """Reposition whenever a monitor is added, removed, rearranged or rescaled."""
        # Windows reports a change as a burst of events and moves windows itself in between,
        # so wait for it to settle, then check once more.
        self._screen_timer = QTimer(self)
        self._screen_timer.setSingleShot(True)
        self._screen_timer.timeout.connect(self._onScreensSettled)
        self._screen_recheck = QTimer(self)
        self._screen_recheck.setSingleShot(True)
        self._screen_recheck.timeout.connect(self.applyPosition)
        app = QApplication.instance()
        app.screenAdded.connect(self._watchScreen)
        app.screenAdded.connect(self._onScreensChanged)
        app.screenRemoved.connect(self._onScreensChanged)
        app.primaryScreenChanged.connect(self._onScreensChanged)
        for screen in app.screens():
            self._watchScreen(screen)

    def _watchScreen(self, screen):
        screen.geometryChanged.connect(self._onScreensChanged)
        screen.availableGeometryChanged.connect(self._onScreensChanged)
        screen.logicalDotsPerInchChanged.connect(self._onScreensChanged)

    def _onScreensChanged(self, *_):
        self._screen_timer.start(800)

    def _onScreensSettled(self):
        self.applyPosition()
        if self.isVisible() and not self._isBeingMoved():
            # Show the window again: it can be left hidden or unpainted when its monitor goes away
            self.hide()
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)
            self.show()
            self.setAttribute(Qt.WA_ShowWithoutActivating, False)
            target = self._targetPosition()
            if target is not None and self.windowHandle() is not None:
                self.windowHandle().setPosition(target)     # even if Qt believes it is already there
        self._screen_recheck.start(3000)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._home is not None:
            QTimer.singleShot(0, self.applyPosition)    # a taller widget must still fit the screen

    # Settings API used by the settings dialog -------------------------------
    def setLanguage(self, code):
        if code not in TRANSLATIONS or code == self.current_language:
            return
        self.current_language = code
        self._holiday_cache.clear()
        self.applyAppFont()
        self.applyStyle()
        self.retranslate()
        self.saveSettings()
        self.refresh()          # city names come back in the new language

    def setLocationConfig(self, cfg):
        if cfg.get("mode") == "windows" and not windows_location_enabled():
            self.showWindowsLocationHelp()
            return False
        self.location_cfg = cfg
        self.saveSettings()
        self.refresh()
        return True

    def setRefreshMinutes(self, minutes):
        self.refresh_minutes = int(minutes)
        self.refresh_timer.start(self.refresh_minutes * 60 * 1000)
        self.saveSettings()

    def setBackgroundOpacity(self, value):
        self.bg_opacity = int(value)
        self.applyStyle()
        self.saveSettings()

    def setUiScale(self, scale, save=True):
        self.ui_scale = round(max(0.7, min(2.0, scale)), 3)
        self.applyStyle()
        if self.settings_dialog is not None:
            self.settings_dialog.syncScale(self.ui_scale)
        if save:
            self.saveSettings()

    def setTemperatureUnit(self, unit):
        self.temperature_unit = unit
        self.render()
        self.saveSettings()

    def setTimeFormat(self, fmt):
        self.time_format = fmt
        self.render()
        self._tick()
        self.saveSettings()

    def setUnitSystem(self, system):
        self.unit_system = system
        self.render()
        self.saveSettings()

    def setForecastView(self, days):
        self.forecast_view = days
        if self.selected_day >= days:
            self.selected_day = 0
        self._updateForecastView()
        self.render()
        self._fitHeight()
        self.saveSettings()

    def currentLocationName(self):
        if self.data is not None and self.data.location.name:
            return self.data.location.name
        return (self.location_cfg.get("city") or {}).get("name", "")

    def windowsLocationSupported(self):
        return sys.platform == "win32"

    # Start with Windows ---------------------------------------------------
    def startupSupported(self):
        return sys.platform == "win32"

    def _startupCommand(self):
        if getattr(sys, 'frozen', False):
            return f'"{sys.executable}"'
        script = os.path.abspath(sys.argv[0])
        exe = sys.executable
        pythonw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(pythonw):
            exe = pythonw
        return f'"{exe}" "{script}"'

    def isStartupEnabled(self):
        if not self.startupSupported():
            return False
        import winreg
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                                 0, winreg.KEY_READ)
            try:
                winreg.QueryValueEx(key, APP_NAME)
                return True
            finally:
                winreg.CloseKey(key)
        except OSError:
            return False

    def setStartupEnabled(self, enabled):
        if not self.startupSupported():
            return
        import winreg
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                                 0, winreg.KEY_WRITE)
            try:
                if enabled:
                    winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, self._startupCommand())
                else:
                    try:
                        winreg.DeleteValue(key, APP_NAME)
                    except FileNotFoundError:
                        pass
            finally:
                winreg.CloseKey(key)
            self.tray.showMessage(self.t("startup_enabled_title"),
                                  self.t("startup_enabled_msg" if enabled else "startup_disabled_msg"),
                                  QSystemTrayIcon.Information, 2000)
        except OSError as e:
            print(f"Startup registry error: {e}")

    # ------------------------------------------------------------------ UI
    def buildUi(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.card = QFrame()
        self.card.setObjectName("card")
        outer.addWidget(self.card)
        self.lay = QVBoxLayout(self.card)

        # Header
        header = QHBoxLayout()
        self.lbl_city = QLabel("—")
        self.lbl_city.setObjectName("city")
        self.lbl_city.setCursor(Qt.PointingHandCursor)
        self.lbl_city.mousePressEvent = lambda e: self.openSettings()
        header.addWidget(self.lbl_city, 1)
        self.btn_refresh = self._iconButton("⟳", self.refresh)
        self.btn_settings = self._iconButton("⚙", self.openSettings)
        self.btn_lock = self._iconButton("", self.toggleLock)
        self.btn_hide = self._iconButton("✕", self.hide)
        for b in (self.btn_refresh, self.btn_settings, self.btn_lock, self.btn_hide):
            header.addWidget(b)
        self.lay.addLayout(header)

        # Date line
        date_row = QHBoxLayout()
        self.lbl_date = QLabel()
        self.lbl_date.setObjectName("date")
        self.lbl_holiday = QLabel()
        self.lbl_holiday.setObjectName("holiday")
        self.lbl_holiday.hide()
        self.lbl_clock = QLabel()
        self.lbl_clock.setObjectName("clock")
        date_row.addWidget(self.lbl_date)
        date_row.addWidget(self.lbl_holiday)
        date_row.addStretch(1)
        date_row.addWidget(self.lbl_clock)
        self.lay.addLayout(date_row)

        # Hero
        hero = QHBoxLayout()
        self.lbl_icon = QLabel()
        self.lbl_temp = QLabel("--°")
        self.lbl_temp.setObjectName("temp")
        hero_right = QVBoxLayout()
        hero_right.setSpacing(0)
        self.lbl_desc = QLabel(self.t("loading"))
        self.lbl_desc.setObjectName("desc")
        self.lbl_desc.setWordWrap(True)
        self.lbl_hilo = QLabel()
        self.lbl_hilo.setObjectName("sub")
        self.lbl_feels = QLabel()
        self.lbl_feels.setObjectName("sub")
        hero_right.addStretch(1)
        hero_right.addWidget(self.lbl_desc)
        hero_right.addWidget(self.lbl_hilo)
        hero_right.addWidget(self.lbl_feels)
        hero_right.addStretch(1)
        hero.addWidget(self.lbl_icon)
        hero.addWidget(self.lbl_temp)
        hero.addSpacing(6)
        hero.addLayout(hero_right, 1)
        self.lay.addLayout(hero)

        # Chips
        self.chips_layout = QHBoxLayout()
        self.chips = {}
        for key in ("humidity", "wind", "uv", "aqi"):
            chip = QFrame()
            chip.setObjectName("chip")
            v = QVBoxLayout(chip)
            cap = QLabel()
            cap.setObjectName("chipCaption")
            cap.setAlignment(Qt.AlignCenter)
            val = QLabel("--")
            val.setObjectName("chipValue")
            val.setAlignment(Qt.AlignCenter)
            v.addWidget(cap)
            v.addWidget(val)
            self.chips[key] = (chip, cap, val)
            self.chips_layout.addWidget(chip, 1)
        self.lay.addLayout(self.chips_layout)

        # Rain summary
        self.rain_pill = QFrame()
        self.rain_pill.setObjectName("rainPill")
        rp = QHBoxLayout(self.rain_pill)
        self.lbl_rain = QLabel(self.t("loading"))
        self.lbl_rain.setObjectName("rainText")
        self.lbl_rain.setWordWrap(True)
        rp.addWidget(self.lbl_rain, 1)
        self.lay.addWidget(self.rain_pill)

        # Day chart panel
        self.chart_panel = QFrame()
        self.chart_panel.setObjectName("panel")
        cp = QVBoxLayout(self.chart_panel)
        top = QHBoxLayout()
        self.lbl_chart_title = QLabel()
        self.lbl_chart_title.setObjectName("panelTitle")
        self.lbl_chart_total = QLabel()
        self.lbl_chart_total.setObjectName("panelMeta")
        top.addWidget(self.lbl_chart_title, 1)
        top.addWidget(self.lbl_chart_total)
        cp.addLayout(top)
        detail = QHBoxLayout()
        self.lbl_hour_icon = QLabel()
        self.lbl_hour_detail = QLabel()
        self.lbl_hour_detail.setObjectName("hourDetail")
        detail.addWidget(self.lbl_hour_icon)
        detail.addWidget(self.lbl_hour_detail, 1)
        cp.addLayout(detail)
        self.chart = DayChart()
        self.chart.inspectChanged.connect(self._showHourDetail)
        cp.addWidget(self.chart)
        self.lbl_legend = QLabel()
        self.lbl_legend.setObjectName("legend")
        self.lbl_legend.setWordWrap(True)
        cp.addWidget(self.lbl_legend)
        self.lay.addWidget(self.chart_panel)

        # Forecast: day list (5 / 7 days) or calendar (16 days)
        title_row = QHBoxLayout()
        self.lbl_days_title = QLabel()
        self.lbl_days_title.setObjectName("sectionTitle")
        title_row.addWidget(self.lbl_days_title)
        title_row.addStretch(1)
        self.view_buttons = {}
        for days in FORECAST_VIEWS:
            b = QPushButton()
            b.setObjectName("viewBtn")
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _, days=days: self.setForecastView(days))
            self.view_buttons[days] = b
            title_row.addWidget(b)
        self.lay.addLayout(title_row)
        self.day_rows = []
        days_box = QVBoxLayout()
        days_box.setSpacing(2)
        for i in range(LIST_ROWS):
            row = ClickableFrame()
            row.setObjectName("dayRow")
            row.setProperty("selected", i == 0)
            row.clicked.connect(lambda i=i: self.selectDay(i))
            g = QGridLayout(row)
            name = QLabel("---")
            name.setObjectName("dayName")
            icon = QLabel()
            precip = QLabel()
            precip.setObjectName("dayPrecip")
            precip.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            lo = QLabel()
            lo.setObjectName("dayLo")
            lo.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            bar = TempRangeBar()
            hi = QLabel()
            hi.setObjectName("dayHi")
            for col, w in enumerate((name, icon, precip, lo, bar, hi)):
                g.addWidget(w, 0, col, Qt.AlignVCenter)
                if w is not bar:
                    w.setAttribute(Qt.WA_TransparentForMouseEvents)
            g.setColumnStretch(0, 3)
            g.setColumnStretch(4, 3)
            self.day_rows.append({"row": row, "grid": g, "name": name, "icon": icon, "precip": precip,
                                  "lo": lo, "bar": bar, "hi": hi})
            days_box.addWidget(row)
        self.lay.addLayout(days_box)
        self._buildCalendar()
        self.lbl_days_hint = QLabel()
        self.lbl_days_hint.setObjectName("hint")
        self.lbl_days_hint.setWordWrap(True)
        self.lay.addWidget(self.lbl_days_hint)
        self._updateForecastView()

        # Footer
        footer = QHBoxLayout()
        self.lbl_updated = QLabel()
        self.lbl_updated.setObjectName("footer")
        self.lbl_status = QLabel()
        self.lbl_status.setObjectName("status")
        self.lbl_status.hide()
        footer.addWidget(self.lbl_updated)
        footer.addWidget(self.lbl_status)
        footer.addStretch(1)
        self.grip = ResizeGrip(self)
        footer.addWidget(self.grip, 0, Qt.AlignBottom | Qt.AlignRight)
        self.lay.addLayout(footer)

    def _buildCalendar(self):
        self.calendar = QWidget()
        grid = QGridLayout(self.calendar)
        grid.setContentsMargins(0, 0, 0, 0)
        self.calendar_heads = []
        self.calendar_cells = []
        for col in range(7):
            grid.setColumnStretch(col, 1)
            head = QLabel()
            head.setObjectName("calHead")
            head.setAlignment(Qt.AlignCenter)
            grid.addWidget(head, 0, col)
            self.calendar_heads.append(head)
        for n in range(CALENDAR_WEEKS * 7):
            cell = ClickableFrame()
            cell.setObjectName("calCell")
            cell.setProperty("weekend", n % 7 >= 5)
            cell.clicked.connect(lambda n=n: self.selectDay(n - self._calendarOffset()))
            v = QVBoxLayout(cell)
            v.setSpacing(0)
            labels = {}
            for key in ("date", "icon", "temp", "precip"):
                lbl = QLabel()
                lbl.setObjectName("cal" + key.capitalize())
                lbl.setAlignment(Qt.AlignCenter)
                lbl.setAttribute(Qt.WA_TransparentForMouseEvents)
                v.addWidget(lbl, 0, Qt.AlignHCenter)
                labels[key] = lbl
            grid.addWidget(cell, 1 + n // 7, n % 7)
            self.calendar_cells.append({"cell": cell, **labels})
        self.lay.addWidget(self.calendar)

    def _isCalendarView(self):
        return self.forecast_view > LIST_ROWS

    def _updateForecastView(self):
        calendar = self._isCalendarView()
        self.calendar.setVisible(calendar)
        for i, r in enumerate(self.day_rows):
            r["row"].setVisible(not calendar and i < self.forecast_view)
        for days, b in self.view_buttons.items():
            b.setProperty("selected", days == self.forecast_view)
            self._repolish(b)
        hint = self.t("tap_day_hint")
        self.lbl_days_hint.setText(f"{hint} · {self.t('long_range_note')}" if calendar else hint)

    def _fitHeight(self):
        self._adjustHeight()
        QTimer.singleShot(0, self._adjustHeight)

    def _adjustHeight(self):
        # Nested layouts cache their heights; refresh them from the inside out before measuring
        for w in (self.chart_panel, self.calendar, self.card, self):
            w.layout().invalidate()
            w.layout().activate()
        self.adjustSize()

    def _iconButton(self, text, slot):
        b = QPushButton(text)
        b.setObjectName("iconBtn")
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)
        b.clicked.connect(slot)
        return b

    def applyStyle(self):
        px = self.px
        alpha = self.bg_opacity / 100.0
        self.setStyleSheet(f"""
            QWidget {{ color: #EEF2F8; font-size: {px(14)}px; }}
            QLabel {{ background: transparent; }}
            QFrame#card {{
                background: qlineargradient(x1:0, y1:0, x2:0.4, y2:1,
                    stop:0 rgba(30, 38, 58, {alpha:.3f}), stop:1 rgba(14, 18, 30, {alpha:.3f}));
                border: 1px solid rgba(255, 255, 255, {min(0.12, 0.04 + alpha * 0.08):.3f});
                border-radius: {px(24)}px;
            }}
            QLabel#city {{ font-size: {px(22)}px; font-weight: 700; }}
            QLabel#date {{ font-size: {px(14)}px; color: rgba(238, 242, 248, 0.72); }}
            QLabel#clock {{ font-size: {px(14)}px; color: rgba(238, 242, 248, 0.72); }}
            QLabel#holiday {{
                background: rgba(255, 138, 101, 0.18); color: #FFAB91; font-size: {px(13)}px;
                font-weight: 600; border-radius: {px(9)}px; padding: {px(2)}px {px(9)}px;
            }}
            QLabel#temp {{ font-size: {px(66)}px; font-weight: 300; }}
            QLabel#desc {{ font-size: {px(19)}px; font-weight: 600; }}
            QLabel#sub {{ font-size: {px(14)}px; color: rgba(238, 242, 248, 0.72); }}
            QFrame#chip {{ background: rgba(255, 255, 255, 0.06); border-radius: {px(14)}px; }}
            QLabel#chipCaption {{ font-size: {px(12)}px; color: rgba(238, 242, 248, 0.6); }}
            QLabel#chipValue {{ font-size: {px(16)}px; font-weight: 700; }}
            QFrame#rainPill {{ background: rgba(79, 195, 247, 0.12); border-radius: {px(14)}px; }}
            QFrame#rainPill[dry="true"] {{ background: rgba(255, 255, 255, 0.05); }}
            QLabel#rainText {{ font-size: {px(15)}px; font-weight: 600; color: #B3E5FC; }}
            QFrame#panel {{ background: rgba(255, 255, 255, 0.045); border-radius: {px(18)}px; }}
            QLabel#panelTitle {{ font-size: {px(16)}px; font-weight: 700; }}
            QLabel#panelMeta {{ font-size: {px(14)}px; font-weight: 600; color: #81D4FA; }}
            QLabel#hourDetail {{ font-size: {px(14)}px; }}
            QLabel#legend {{ font-size: {px(12)}px; color: rgba(238, 242, 248, 0.55); }}
            QLabel#sectionTitle {{ font-size: {px(16)}px; font-weight: 700; }}
            QLabel#hint {{ font-size: {px(12)}px; color: rgba(238, 242, 248, 0.5); }}
            QPushButton#viewBtn {{
                background: rgba(255, 255, 255, 0.06); border: 1px solid transparent;
                color: rgba(238, 242, 248, 0.7); font-size: {px(13)}px;
                border-radius: {px(9)}px; padding: {px(3)}px {px(10)}px;
            }}
            QPushButton#viewBtn:hover {{ background: rgba(255, 255, 255, 0.12); color: white; }}
            QPushButton#viewBtn[selected="true"] {{
                background: rgba(90, 169, 255, 0.22); border: 1px solid rgba(90, 169, 255, 0.5);
                color: white; font-weight: 600;
            }}
            QLabel#calHead {{ font-size: {px(12)}px; color: rgba(238, 242, 248, 0.55); }}
            QFrame#calCell {{ border-radius: {px(10)}px; border: 1px solid transparent; }}
            QFrame#calCell[weekend="true"] {{ background: rgba(255, 255, 255, 0.06); }}
            QFrame#calCell[empty="true"] {{ background: transparent; }}
            QFrame#calCell[empty="false"]:hover {{ background: rgba(255, 255, 255, 0.12); }}
            QFrame#calCell[selected="true"] {{
                background: rgba(90, 169, 255, 0.16); border: 1px solid rgba(90, 169, 255, 0.45);
            }}
            QLabel#calDate {{ font-size: {px(13)}px; font-weight: 600; }}
            QLabel#calTemp {{ font-size: {px(12)}px; }}
            QLabel#calPrecip {{ font-size: {px(11)}px; color: #81D4FA; }}
            QFrame#dayRow {{ border-radius: {px(12)}px; border: 1px solid transparent; }}
            QFrame#dayRow:hover {{ background: rgba(255, 255, 255, 0.06); }}
            QFrame#dayRow[selected="true"] {{
                background: rgba(90, 169, 255, 0.16); border: 1px solid rgba(90, 169, 255, 0.45);
            }}
            QLabel#dayName {{ font-size: {px(15)}px; font-weight: 600; }}
            QLabel#dayPrecip {{ font-size: {px(13)}px; color: #81D4FA; }}
            QLabel#dayLo {{ font-size: {px(15)}px; color: rgba(238, 242, 248, 0.6); }}
            QLabel#dayHi {{ font-size: {px(15)}px; font-weight: 700; }}
            QLabel#footer {{ font-size: {px(12)}px; color: rgba(238, 242, 248, 0.5); }}
            QLabel#status {{ font-size: {px(12)}px; color: #FFB74D; }}
            QPushButton#iconBtn {{
                background: transparent; border: none; color: rgba(238, 242, 248, 0.7);
                font-size: {px(17)}px; border-radius: {px(8)}px;
                min-width: {px(30)}px; min-height: {px(30)}px; max-width: {px(30)}px; max-height: {px(30)}px;
            }}
            QPushButton#iconBtn:hover {{ background: rgba(255, 255, 255, 0.1); color: white; }}
            QToolTip {{
                background: #1D2333; color: #EEF2F8; border: 1px solid #2F3A55;
                padding: {px(6)}px; font-size: {px(13)}px;
            }}
        """)
        m = px(18)
        self.lay.setContentsMargins(m, px(14), m, px(10))
        self.lay.setSpacing(px(10))
        for chip, _, _ in self.chips.values():
            chip.layout().setContentsMargins(px(6), px(8), px(6), px(8))
            chip.layout().setSpacing(px(2))
        self.chips_layout.setSpacing(px(8))
        self.rain_pill.layout().setContentsMargins(px(14), px(9), px(14), px(9))
        self.chart_panel.layout().setContentsMargins(px(12), px(10), px(12), px(8))
        self.chart_panel.layout().setSpacing(px(4))
        for r in self.day_rows:
            r["grid"].setContentsMargins(px(10), px(6), px(10), px(6))
            r["grid"].setHorizontalSpacing(px(10))
            r["bar"].setScale(self.ui_scale)
            r["lo"].setMinimumWidth(px(40))
            r["hi"].setMinimumWidth(px(40))
            r["precip"].setMinimumWidth(px(46))
        grid = self.calendar.layout()
        grid.setHorizontalSpacing(px(3))
        grid.setVerticalSpacing(px(3))
        for c in self.calendar_cells:
            c["cell"].layout().setContentsMargins(0, px(4), 0, px(4))
        self.chart.setScale(self.ui_scale)
        self.grip.setFixedSize(px(16), px(16))
        self.lbl_temp.setMinimumWidth(0)
        self.setFixedWidth(px(BASE_WIDTH))
        self.render()
        self._fitHeight()

    def retranslate(self):
        t = self.t
        self.btn_refresh.setToolTip(t("tray_refresh"))
        self.btn_settings.setToolTip(t("tray_settings"))
        self.btn_hide.setToolTip(t("tray_hide"))
        self._updateLockButton()
        for key, cap_key in (("humidity", "humidity"), ("wind", "wind"), ("uv", "uv_caption"), ("aqi", "air_quality")):
            self.chips[key][1].setText(t(cap_key))
        self.lbl_days_title.setText(t("forecast_title"))
        for days, b in self.view_buttons.items():
            b.setText(t("forecast_days_fmt").format(n=days))
        for head, key in zip(self.calendar_heads, WEEKDAY_KEYS):
            head.setText(t(key))
        self._updateForecastView()
        self.lbl_legend.setText(t("chart_legend"))
        self.grip.setToolTip(t("resize_hint"))
        self.act_show.setText(t("tray_show"))
        self.act_settings.setText(t("tray_settings"))
        self.act_refresh.setText(t("tray_refresh"))
        self.act_lock.setText(t("tray_lock"))
        self.act_click.setText(t("tray_click_through"))
        self.act_quit.setText(t("tray_exit"))
        self.render()

    # --------------------------------------------------------------- tray
    def initTray(self):
        self.tray = QSystemTrayIcon(self)
        menu = QMenu()
        self.act_show = QAction(self)
        self.act_show.triggered.connect(self.showWidget)
        self.act_settings = QAction(self)
        self.act_settings.triggered.connect(self.openSettings)
        self.act_refresh = QAction(self)
        self.act_refresh.triggered.connect(self.refresh)
        self.act_lock = QAction(self, checkable=True)
        self.act_lock.setChecked(self.widget_locked)
        self.act_lock.triggered.connect(lambda on: self.setLocked(on))
        self.act_click = QAction(self, checkable=True)
        self.act_click.setChecked(self.click_through)
        self.act_click.triggered.connect(self.setClickThrough)
        self.act_quit = QAction(self)
        self.act_quit.triggered.connect(self.quitApp)
        for a in (self.act_show, self.act_settings, self.act_refresh):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(self.act_lock)
        menu.addAction(self.act_click)
        menu.addSeparator()
        menu.addAction(self.act_quit)
        self.tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._onTrayActivated)
        self._updateTrayIcon()
        self.tray.show()

    def _onTrayActivated(self, reason):
        if reason in (QSystemTrayIcon.DoubleClick, QSystemTrayIcon.Trigger):
            if self.isVisible():
                self.hide()
            else:
                self.showWidget()

    def showWidget(self):
        self.applyPosition()
        self.show()
        self.raise_()

    def quitApp(self):
        self.saveSettings()
        self.tray.hide()
        QApplication.quit()

    def _updateTrayIcon(self):
        pm = QPixmap(64, 64)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ACCENT))
        p.drawRoundedRect(2, 2, 60, 60, 16, 16)
        p.setPen(QColor(11, 16, 32))
        font = QFont(self.font())
        font.setPixelSize(30)
        font.setBold(True)
        p.setFont(font)
        text = "☀" if self.data is None else f"{round(self.convTemp(self.data.current_temp))}°"
        p.drawText(pm.rect(), Qt.AlignCenter, text)
        p.end()
        self.tray.setIcon(QIcon(pm))

    # --------------------------------------------------------- lock / click
    def _updateLockButton(self):
        self.btn_lock.setText("🔒" if self.widget_locked else "🔓")
        self.btn_lock.setToolTip(self.t("unlock_position" if self.widget_locked else "lock_position"))

    def toggleLock(self):
        self.setLocked(not self.widget_locked)

    def setLocked(self, locked):
        self.widget_locked = bool(locked)
        if self.widget_locked and self.pos() != self._targetPosition():
            self.rememberPosition()     # moved by something other than dragging: lock it where it is
        self.act_lock.setChecked(self.widget_locked)
        self._updateLockButton()
        self.saveSettings()

    def setClickThrough(self, enabled):
        self.click_through = bool(enabled)
        self.act_click.setChecked(self.click_through)
        self.applyClickThrough()
        self.tray.showMessage(
            self.t("clickthrough_enabled_title" if enabled else "clickthrough_disabled_title"),
            self.t("clickthrough_enabled_msg" if enabled else "clickthrough_disabled_msg"),
            QSystemTrayIcon.Information, 2500)
        self.saveSettings()

    def applyClickThrough(self):
        self.setAttribute(Qt.WA_TransparentForMouseEvents, self.click_through)
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            GWL_EXSTYLE, WS_EX_TRANSPARENT, WS_EX_LAYERED = -20, 0x20, 0x80000
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if self.click_through:
                style |= WS_EX_TRANSPARENT | WS_EX_LAYERED
            else:
                style &= ~WS_EX_TRANSPARENT
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
            ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
        except Exception as e:
            print(f"Click-through error: {e}")

    def showEvent(self, event):
        super().showEvent(event)
        if self.click_through:
            QTimer.singleShot(0, self.applyClickThrough)

    # ------------------------------------------------------------- dragging
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.widget_locked:
            self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
            self._drag_moved = False

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self._drag_moved = True
            self.move(event.globalPos() - self._drag_offset)

    def mouseReleaseEvent(self, event):
        if self._drag_offset is not None:
            self._drag_offset = None
            if self._drag_moved:
                self.rememberPosition()

    def closeEvent(self, event):
        self.saveSettings()
        event.ignore()
        self.hide()

    # ------------------------------------------------------------ settings UI
    def openSettings(self):
        from settings_dialog import SettingsDialog
        if self.settings_dialog is None:
            self.settings_dialog = SettingsDialog(self)
            self.settings_dialog.finished.connect(lambda _: setattr(self, "settings_dialog", None))
            self.settings_dialog.setAttribute(Qt.WA_DeleteOnClose)
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def showWindowsLocationHelp(self):
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Warning)
        msg.setWindowTitle(self.t("winloc_off_title"))
        msg.setText(self.t("winloc_off_text"))
        msg.setInformativeText(self.t("winloc_off_html"))
        msg.exec_()

    # ------------------------------------------------------------- fetching
    def refresh(self):
        if self._fetching:
            self._pending_fetch = True
            return
        self._fetching = True
        self.btn_refresh.setEnabled(False)
        cfg = json.loads(json.dumps(self.location_cfg))
        codes = SERVICE_LANGUAGE_CODES.get(self.current_language, SERVICE_LANGUAGE_CODES[DEFAULT_LANGUAGE])

        def work():
            try:
                data = fetch_weather(self.session, cfg, codes, self._reverse_cache)
                self._bridge.finished.emit(data)
            except WeatherError as e:
                self._bridge.failed.emit(e)
            except Exception as e:  # unexpected (parsing etc.)
                self._bridge.failed.emit(WeatherError("api", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _fetchDone(self):
        self._fetching = False
        self.btn_refresh.setEnabled(True)
        if self._pending_fetch:
            self._pending_fetch = False
            QTimer.singleShot(0, self.refresh)

    def _onFetched(self, data):
        self.data = data
        self._last_error = None
        self._retry_delay = 30
        if data.location.country:
            if data.location.country != self.location_country:
                self._holiday_cache.clear()
            self.location_country = data.location.country
        if "windows_location_disabled" in data.notices and not self._windows_warning_shown:
            self._windows_warning_shown = True
            self.location_cfg = {"mode": "auto", "city": self.location_cfg.get("city")}
            self.saveSettings()
            self.showWindowsLocationHelp()
        today = data.today()
        self.selected_day = 0 if not today else max(0, data.days.index(today))
        self.render()
        if self.settings_dialog is not None:
            self.settings_dialog.refreshCurrentLocation()
        self._fetchDone()

    def _onFetchFailed(self, error):
        self._last_error = error
        print(f"Weather update failed: {error}")
        self._fetchDone()
        self.render()
        if error.kind in ("network", "api", "location"):
            self.retry_timer.start(self._retry_delay * 1000)
            self._retry_delay = min(self._retry_delay * 2, 600)

    def _tick(self):
        now = datetime.now()
        if (now - self._last_tick).total_seconds() > 90:
            # Woke up from sleep: give the network a few seconds, then refresh
            self.retry_timer.start(8000)
        self._last_tick = now
        fmt = "%I:%M %p" if self.time_format == "12h" else "%H:%M"
        self.lbl_clock.setText(now.strftime(fmt).lstrip("0") if self.time_format == "12h" else now.strftime(fmt))
        if now.date() != self._last_date:
            self._last_date = now.date()
            self.refresh()
        self._checkPosition()
        if now.second == 0:
            self.render()   # keep "now" marker and rain countdown current

    # ------------------------------------------------------------ formatting
    def convTemp(self, c):
        return c * 9 / 5 + 32 if self.temperature_unit == "fahrenheit" else c

    def fmtTemp(self, c, unit=False):
        v = round(self.convTemp(c))
        if unit:
            return f"{v}°{'F' if self.temperature_unit == 'fahrenheit' else 'C'}"
        return f"{v}°"

    def fmtPrecip(self, mm, unit=True):
        if self.unit_system == "imperial":
            v = mm / 25.4
            s = f"{v:.2f}".rstrip("0").rstrip(".") if v else "0"
            return f"{s} in" if unit else s
        s = f"{mm:.1f}".rstrip("0").rstrip(".") if mm else "0"
        return f"{s} mm" if unit else s

    def fmtHour(self, dt):
        if self.time_format == "12h":
            h = dt.hour % 12 or 12
            return f"{h} {'AM' if dt.hour < 12 else 'PM'}"
        return dt.strftime("%H:%M")

    def axisHour(self, hour):
        if self.time_format == "12h":
            return f"{hour % 12 or 12}{'a' if hour < 12 else 'p'}"
        return f"{hour:02d}"

    def weatherText(self, code):
        return self.t(WEATHER_KEYS.get(int(code), "cloudy"))

    def formatDate(self, d):
        return self.t("date_fmt").format(weekday=self.t(WEEKDAY_KEYS[d.weekday()] + "_full"), day=d.day,
                                         month=self.t(MONTH_KEYS[d.month - 1]), month_num=d.month, year=d.year)

    def formatDayShort(self, d):
        return self.t("forecast_day_fmt").format(weekday=self.t(WEEKDAY_KEYS[d.weekday()]),
                                                 day=f"{d.day:02d}", month=f"{d.month:02d}")

    def fmtDuration(self, minutes):
        if minutes < 60:
            return self.t("dur_min_fmt").format(m=minutes)
        h, m = divmod(minutes, 60)
        return self.t("dur_h_fmt").format(h=h) if m == 0 else self.t("dur_hm_fmt").format(h=h, m=m)

    @staticmethod
    def windLevel(kmh):
        if kmh < 20:
            return "weak", "#A5D6A7"
        if kmh < 40:
            return "moderate", "#FFD54F"
        return "strong", "#FF8A65"

    @staticmethod
    def uvLevel(uv):
        if uv < 3:
            return "low", "#A5D6A7"
        if uv < 6:
            return "moderate", "#FFD54F"
        return "high", "#FF8A65"

    def aqiLevel(self, aqi):
        if aqi is None:
            return "--", "rgba(238,242,248,0.6)"
        for limit, key, color in ((20, "aqi_excellent", "#A5D6A7"), (40, "aqi_good", "#C5E1A5"),
                                  (60, "aqi_moderate", "#FFD54F"), (80, "aqi_poor", "#FFB74D")):
            if aqi <= limit:
                return self.t(key), color
        return self.t("aqi_very_poor"), "#FF8A65"

    # ---------------------------------------------------------------- holidays
    def holidayName(self, d):
        country = self.location_country
        if not HOLIDAYS_AVAILABLE or not country:
            return None
        key = (country, d.year, self.current_language)
        if key not in self._holiday_cache:
            cal = None
            try:
                supported = getattr(holidays_lib.country_holidays(country).__class__, "supported_languages", ()) or ()
                wanted = SERVICE_LANGUAGE_CODES.get(self.current_language, {}).get("holidays", [])
                lang = next((l for l in wanted if l in supported), None)
                if lang is None and "en_US" in supported:
                    lang = "en_US"
                cal = holidays_lib.country_holidays(country, years=d.year, language=lang) if lang \
                    else holidays_lib.country_holidays(country, years=d.year)
            except Exception:
                cal = None
            self._holiday_cache[key] = cal
        cal = self._holiday_cache[key]
        return cal.get(d) if cal else None

    # ------------------------------------------------------------------ render
    def render(self):
        if not hasattr(self, "day_rows"):
            return
        now = datetime.now()
        self.lbl_date.setText(self.formatDate(now.date()))
        holiday_today = self.holidayName(now.date())
        if holiday_today:
            self.lbl_holiday.setText(f"🎉 {holiday_today}")
            self.lbl_holiday.setToolTip(self.t("holiday_today_fmt").format(name=holiday_today))
            self.lbl_holiday.show()
        else:
            self.lbl_holiday.hide()

        self.lbl_updated.setText(self.t("last_updated_fmt").format(
            self.fmtHour(self.data.fetched_at) if self.data else "--:--"))
        if self._last_error is not None:
            kind = self._last_error.kind
            if kind == "city_not_found":
                text = self.t("city_not_found_fmt").format(city=self._last_error.detail)
            elif kind == "network":
                text = self.t("offline_waiting")
            else:
                text = self.t("location_error") if kind == "location" else self.t("api_error_fmt").format(
                    code=self._last_error.detail)
            self.lbl_status.setText(text)
            self.lbl_status.show()
        else:
            self.lbl_status.hide()

        d = self.data
        icon_size = self.px(84)
        dpr = self.devicePixelRatioF()
        if d is None:
            self.lbl_icon.setPixmap(weather_pixmap(2, icon_size, True, dpr))
            self.lbl_icon.setFixedSize(icon_size, icon_size)
            if self._last_error is None:
                self.lbl_desc.setText(self.t("loading"))
            return

        # Header + hero
        self.lbl_city.setText(d.location.name or "—")
        self.lbl_icon.setPixmap(weather_pixmap(d.current_code, icon_size, d.current_is_day, dpr))
        self.lbl_icon.setFixedSize(icon_size, icon_size)
        self.lbl_temp.setText(self.fmtTemp(d.current_temp))
        self.lbl_desc.setText(self.weatherText(d.current_code).capitalize())
        today = d.today()
        if today:
            self.lbl_hilo.setText(self.t("hi_lo_fmt").format(hi=self.fmtTemp(today.temp_max),
                                                             lo=self.fmtTemp(today.temp_min)))
        self.lbl_feels.setText(self.t("feels_like_fmt").format(t=self.fmtTemp(d.current_feels)))
        self.tray.setToolTip(f"{d.location.name}: {self.fmtTemp(d.current_temp, True)}, "
                             f"{self.weatherText(d.current_code)}")
        self._updateTrayIcon()

        # Chips
        self._setChip("humidity", f"{d.current_humidity}%", "#81D4FA")
        lvl, color = self.windLevel(d.current_wind_kmh)
        self._setChip("wind", self.t("wind_" + lvl), color)
        speed = (f"{d.current_wind_kmh / 1.609344:.0f} mph" if self.unit_system == "imperial"
                 else f"{d.current_wind_kmh:.0f} km/h")
        self.chips["wind"][0].setToolTip(f"{self.t('wind')}: {speed}")
        uv = d.current_uv()
        lvl, color = self.uvLevel(uv)
        self._setChip("uv", self.t("uv_" + lvl), color)
        self.chips["uv"][0].setToolTip(f"UV {uv:.1f}")
        aqi_text, color = self.aqiLevel(d.aqi)
        self._setChip("aqi", aqi_text, color)
        self.chips["aqi"][0].setToolTip(self._pollutantsTooltip())

        # Rain summary
        rain_text, wet = self._rainSummary()
        self.lbl_rain.setText(rain_text)
        self.rain_pill.setProperty("dry", not wet)
        self._repolish(self.rain_pill)

        self._renderDays()
        self._renderChart()

    def _setChip(self, key, text, color):
        _, _, val = self.chips[key]
        val.setText(text)
        val.setStyleSheet(f"color: {color};")

    def _pollutantsTooltip(self):
        d = self.data
        if not d or not d.pollutants:
            return self.t("no_pollutant_data")
        names = {"pm2_5": ("PM2.5", "fine_particles"), "pm10": ("PM10", "coarse_particles"),
                 "o3": ("O₃", "ozone"), "no2": ("NO₂", "nitrogen_dioxide"), "so2": ("SO₂", "sulfur_dioxide"),
                 "co": ("CO", "carbon_monoxide")}
        lines = [f"<b>{self.t('pollutants_title')}</b> (AQI {d.aqi})"]
        for k, (sym, key) in names.items():
            if k in d.pollutants:
                lines.append(f"{sym} · {self.t(key)}: {d.pollutants[k]:.1f} μg/m³")
        return "<br>".join(lines)

    def _rainSummary(self):
        d = self.data
        now = d.location_now()
        code = d.current_code
        if d.current_precip > 0 or code in (51, 53, 55, 61, 63, 65, 80, 81, 82, 95, 96, 99, 71, 73, 75, 85, 86):
            if code in STORM_CODES:
                return f"⛈  {self.t('storm_now')}", True
            if code in SNOW_CODES:
                return f"❄  {self.t('snow_now')}", True
            return f"☂  {self.t('rain_now')}", True
        # Next 2 hours, 15-minute steps
        future = [m for m in d.minutely if m[0] >= now][:8]
        for i, (_, mm, prob) in enumerate(future):
            if prob >= 60 or mm >= 0.1:
                minutes = (i + 1) * 15
                return "☂  " + self.t("rain_soon_fmt").format(dur=self.fmtDuration(minutes), p=prob), True
        # Rest of today
        today = d.today()
        if today:
            for h in today.hours:
                if h.time > now and (h.precip_prob >= 50 or h.precip >= 0.2):
                    key = "snow_at_fmt" if h.code in SNOW_CODES else "rain_at_fmt"
                    return "☂  " + self.t(key).format(time=self.fmtHour(h.time), p=h.precip_prob), True
        max_prob = max([p for _, _, p in future] + [0])
        if max_prob >= 30:
            return "☂  " + self.t("possible_rain_fmt").format(p=max_prob), True
        return "☀  " + self.t("no_rain_today"), False

    def _visibleDays(self):
        return self.data.days[:self.forecast_view]

    def _calendarOffset(self):
        """Empty cells before the first day (weeks start on Monday, so weekends stay together)."""
        return self.data.days[0].date.weekday() if self.data and self.data.days else 0

    def _renderCalendar(self, days):
        offset = self._calendarOffset()
        weeks = (offset + len(days) + 6) // 7
        icon = self.px(26)
        dpr = self.devicePixelRatioF()
        for n, c in enumerate(self.calendar_cells):
            i = n - offset
            cell = c["cell"]
            cell.setVisible(n < weeks * 7)
            filled = 0 <= i < len(days)
            cell.setEnabled(filled)
            cell.setProperty("empty", not filled)
            cell.setProperty("selected", filled and i == self.selected_day)
            c["icon"].setFixedSize(icon, icon)
            if filled:
                day = days[i]
                holiday = self.holidayName(day.date)
                first = i == 0 or day.date.day == 1
                c["date"].setText(f"{day.date.month}/{day.date.day}" if first else str(day.date.day))
                c["date"].setStyleSheet("color: #FF8A80;" if holiday or day.date.weekday() == 6 else "")
                c["icon"].setPixmap(weather_pixmap(day.code, icon, True, dpr))
                hi, lo = (round(self.convTemp(x)) for x in (day.temp_max, day.temp_min))
                c["temp"].setText(f"<b>{hi}</b><span style='color:#9AA3B5'>/{lo}</span>")
                c["precip"].setText(f"{day.precip_prob_max}%" if day.precip_prob_max >= 10 else "")
                tip = (f"{self.formatDate(day.date)}<br>{self.weatherText(day.code)} · "
                       f"{self.fmtTemp(day.temp_min)} – {self.fmtTemp(day.temp_max)} · "
                       f"💧{day.precip_prob_max}% · {self.fmtPrecip(day.precip_sum)}")
                cell.setToolTip(f"{tip}<br>🎉 {holiday}" if holiday else tip)
            else:
                for key in ("date", "icon", "temp", "precip"):
                    c[key].clear()
                cell.setToolTip("")
            self._repolish(cell)

    def _renderDays(self):
        d = self.data
        days = self._visibleDays()
        if not days:
            return
        if self._isCalendarView():
            self._renderCalendar(days)
            return
        g_lo = min(x.temp_min for x in days)
        g_hi = max(x.temp_max for x in days)
        today = d.location_now().date()
        icon = self.px(30)
        dpr = self.devicePixelRatioF()
        for i, r in enumerate(self.day_rows):
            if i >= len(days):
                r["row"].hide()
                continue
            day = days[i]
            r["row"].show()
            if day.date == today:
                name = self.t("today")
            elif (day.date - today).days == 1:
                name = self.t("tomorrow")
            else:
                name = self.formatDayShort(day.date)
            holiday = self.holidayName(day.date)
            r["name"].setText(f"{name} 🎉" if holiday else name)
            r["name"].setStyleSheet("color: #FF8A80;" if holiday or day.date.weekday() == 6 else "")
            r["row"].setToolTip(f"🎉 {holiday}" if holiday else self.formatDate(day.date))
            r["icon"].setPixmap(weather_pixmap(day.code, icon, True, dpr))
            r["icon"].setFixedSize(icon, icon)
            r["precip"].setText(f"💧{day.precip_prob_max}%" if day.precip_prob_max >= 10 else "")
            r["lo"].setText(self.fmtTemp(day.temp_min))
            r["hi"].setText(self.fmtTemp(day.temp_max))
            marker = d.current_temp if day.date == today else None
            r["bar"].setRange(day.temp_min, day.temp_max, g_lo, g_hi, marker)
            r["row"].setProperty("selected", i == self.selected_day)
            self._repolish(r["row"])

    def _renderChart(self):
        d = self.data
        days = self._visibleDays()
        if not days:
            return
        self.selected_day = min(self.selected_day, len(days) - 1)
        day = days[self.selected_day]
        now = d.location_now()
        is_today = day.date == now.date()
        title = self.t("chart_today") if is_today else self.t("chart_title_fmt").format(
            day=self.formatDayShort(day.date))
        holiday = self.holidayName(day.date)
        self.lbl_chart_title.setText(f"{title}  🎉 {holiday}" if holiday else title)
        self.lbl_chart_total.setText(self.t("rain_total_fmt").format(amount=self.fmtPrecip(day.precip_sum)))

        hours = day.hours
        now_index = None
        frac = 0.5
        for i, h in enumerate(hours):
            if h.time.hour == now.hour:
                now_index = i
                break
        if is_today:
            frac = now.minute / 60.0
        self.chart.setFormatters(lambda c: self.fmtTemp(c), lambda mm: self.fmtPrecip(mm, unit=False),
                                 self.axisHour)
        self.chart.setData(hours, now_index, frac)
        self._showHourDetail(-1 if now_index is None else now_index)

    def _showHourDetail(self, index):
        d = self.data
        if d is None:
            return
        days = self._visibleDays()
        hours = days[self.selected_day].hours if days else []
        if index is None or index < 0 or index >= len(hours):
            index = self.chart.now_index
        if index is None or index >= len(hours):
            self.lbl_hour_detail.setText("")
            self.lbl_hour_icon.clear()
            return
        h = hours[index]
        size = self.px(24)
        self.lbl_hour_icon.setPixmap(weather_pixmap(h.code, size, h.is_day, self.devicePixelRatioF()))
        self.lbl_hour_icon.setFixedSize(size, size)
        is_now = (self.chart.hover_index is None and days[self.selected_day].date == d.location_now().date())
        prefix = f"<b>{self.t('now_label')}</b> · " if is_now else ""
        self.lbl_hour_detail.setText(
            f"{prefix}<b>{self.fmtHour(h.time)}</b> &nbsp;{self.weatherText(h.code)} &nbsp;"
            f"<b>{self.fmtTemp(h.temp)}</b> &nbsp;<span style='color:#81D4FA'>💧{h.precip_prob}% · "
            f"{self.fmtPrecip(h.precip)}</span>")

    def selectDay(self, index):
        if self.data is None or not 0 <= index < len(self._visibleDays()):
            return
        self.selected_day = index
        self._renderDays()
        self._renderChart()

    @staticmethod
    def _repolish(w):
        w.style().unpolish(w)
        w.style().polish(w)
        w.update()


def main():
    if sys.platform == "win32" and "QT_QPA_PLATFORM" not in os.environ:
        # DirectWrite: better text rendering and color emoji on Windows
        os.environ["QT_QPA_PLATFORM"] = "windows:fontengine=directwrite"
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    if hasattr(Qt, "HighDpiScaleFactorRoundingPolicy"):
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    widget = WeatherWidget()
    widget.show()
    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
