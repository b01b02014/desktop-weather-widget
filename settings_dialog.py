"""
Settings window. Every change is applied immediately through the `host`
(the main widget), so there is no OK/Cancel step: what you see is saved.
"""

import threading

import requests
from PyQt5.QtCore import QEvent, QObject, Qt, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout,
                             QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QRadioButton, QScrollArea,
                             QSlider, QVBoxLayout, QWidget)

from i18n import LANGUAGE_NAMES, SERVICE_LANGUAGE_CODES
from weather_service import search_cities

REFRESH_CHOICES = [10, 15, 30, 60, 120]


def _px(n):
    """The settings window keeps a fixed size; it does not follow the widget scale."""
    return int(round(n))


class _WheelGuard(QObject):
    """Stop the mouse wheel from changing combo boxes / sliders while scrolling the page."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel and not obj.hasFocus():
            event.ignore()
            return True
        return False


class _SearchBridge(QObject):
    done = pyqtSignal(object, object)   # (results, error)


def dialog_stylesheet(px, accent="#5AA9FF"):
    return f"""
    QDialog {{ background: #151A26; }}
    QScrollArea#scroll, QWidget#content {{ background: transparent; }}
    QScrollBar:vertical {{ background: transparent; width: {px(8)}px; margin: 0; }}
    QScrollBar::handle:vertical {{ background: #3A4560; border-radius: {px(4)}px; min-height: {px(30)}px; }}
    QScrollBar::handle:vertical:hover {{ background: #4C5A7C; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
    QWidget {{ color: #E8ECF4; font-size: {px(14)}px; }}
    QLabel#title {{ font-size: {px(22)}px; font-weight: 600; }}
    QLabel#section {{ color: #8C96AB; font-size: {px(12)}px; font-weight: 600; letter-spacing: 1px; }}
    QLabel#hint {{ color: #8C96AB; font-size: {px(12)}px; }}
    QLabel#value {{ color: {accent}; font-weight: 600; min-width: {px(44)}px; }}
    QFrame#card {{ background: #1D2333; border: 1px solid #2A3247; border-radius: {px(14)}px; }}
    QComboBox, QLineEdit {{
        background: #252C3F; border: 1px solid #333C55; border-radius: {px(9)}px;
        padding: {px(6)}px {px(10)}px; min-height: {px(22)}px;
    }}
    QComboBox:focus, QLineEdit:focus {{ border-color: {accent}; }}
    QComboBox::drop-down {{ border: none; width: {px(22)}px; }}
    QComboBox QAbstractItemView {{
        background: #252C3F; border: 1px solid #333C55; selection-background-color: {accent};
        selection-color: #0B1020; outline: none; padding: {px(4)}px;
    }}
    QPushButton {{
        background: #2A3247; border: none; border-radius: {px(9)}px;
        padding: {px(7)}px {px(16)}px; font-weight: 600;
    }}
    QPushButton:hover {{ background: #343E58; }}
    QPushButton#primary {{ background: {accent}; color: #0B1020; }}
    QPushButton#primary:hover {{ background: #7BBBFF; }}
    QRadioButton, QCheckBox {{ spacing: {px(8)}px; padding: {px(3)}px 0; }}
    QRadioButton::indicator, QCheckBox::indicator {{ width: {px(16)}px; height: {px(16)}px; }}
    QListWidget {{
        background: #252C3F; border: 1px solid #333C55; border-radius: {px(9)}px; padding: {px(4)}px;
        outline: none;
    }}
    QListWidget::item {{ padding: {px(6)}px; border-radius: {px(6)}px; }}
    QListWidget::item:selected, QListWidget::item:hover {{ background: #33405E; }}
    QSlider::groove:horizontal {{ height: {px(6)}px; background: #2A3247; border-radius: {px(3)}px; }}
    QSlider::sub-page:horizontal {{ background: {accent}; border-radius: {px(3)}px; }}
    QSlider::handle:horizontal {{
        background: white; width: {px(16)}px; height: {px(16)}px; margin: -{px(5)}px 0;
        border-radius: {px(8)}px;
    }}
    """


class SettingsDialog(QDialog):
    def __init__(self, host):
        super().__init__(None, Qt.Window | Qt.WindowCloseButtonHint | Qt.WindowStaysOnTopHint)
        self.host = host
        self._bridge = _SearchBridge()
        self._bridge.done.connect(self._onSearchDone)
        self._search_results = []
        self._building = True
        self._build()
        self._building = False
        self.retranslate()
        self.setStyleSheet(dialog_stylesheet(_px))

    # -- helpers -------------------------------------------------------------
    def t(self, key):
        return self.host.t(key)

    def _card(self, parent_layout):
        frame = QFrame()
        frame.setObjectName("card")
        grid = QGridLayout(frame)
        px = _px
        grid.setContentsMargins(px(16), px(14), px(16), px(14))
        grid.setHorizontalSpacing(px(14))
        grid.setVerticalSpacing(px(10))
        grid.setColumnStretch(1, 1)
        parent_layout.addWidget(frame)
        return grid

    def _section(self, layout):
        lbl = QLabel()
        lbl.setObjectName("section")
        layout.addWidget(lbl)
        return lbl

    # -- UI ----------------------------------------------------------------
    def _build(self):
        h = self.host
        px = _px
        # Title and "Done" stay fixed; everything in between scrolls, so the window
        # fits on small or high-DPI screens and can be resized freely.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, px(18), 0, px(16))
        outer.setSpacing(px(8))

        self.title = QLabel()
        self.title.setObjectName("title")
        self.title.setContentsMargins(px(22), 0, px(22), 0)
        outer.addWidget(self.title)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("scroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("content")
        root = QVBoxLayout(content)
        root.setContentsMargins(px(22), px(2), px(16), px(4))
        root.setSpacing(px(8))
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll, 1)

        # General
        self.sec_general = self._section(root)
        g = self._card(root)
        self.lbl_language = QLabel()
        self.cmb_language = QComboBox()
        for code, name in LANGUAGE_NAMES.items():
            self.cmb_language.addItem(name, code)
        self.cmb_language.setCurrentIndex(list(LANGUAGE_NAMES).index(h.current_language))
        self.cmb_language.currentIndexChanged.connect(self._onLanguage)
        g.addWidget(self.lbl_language, 0, 0)
        g.addWidget(self.cmb_language, 0, 1, 1, 2)

        self.chk_startup = QCheckBox()
        self.chk_startup.setChecked(h.isStartupEnabled())
        self.chk_startup.toggled.connect(lambda on: None if self._building else h.setStartupEnabled(on))
        self.chk_startup.setEnabled(h.startupSupported())
        g.addWidget(self.chk_startup, 1, 0, 1, 3)

        self.lbl_refresh = QLabel()
        self.cmb_refresh = QComboBox()
        for m in REFRESH_CHOICES:
            self.cmb_refresh.addItem("", m)
        self.cmb_refresh.setCurrentIndex(REFRESH_CHOICES.index(h.refresh_minutes)
                                         if h.refresh_minutes in REFRESH_CHOICES else 3)
        self.cmb_refresh.currentIndexChanged.connect(
            lambda i: None if self._building else h.setRefreshMinutes(self.cmb_refresh.itemData(i)))
        g.addWidget(self.lbl_refresh, 2, 0)
        g.addWidget(self.cmb_refresh, 2, 1, 1, 2)

        # Location
        self.sec_location = self._section(root)
        loc = self._card(root)
        self.rb_auto = QRadioButton()
        self.rb_windows = QRadioButton()
        self.rb_city = QRadioButton()
        self.loc_group = QButtonGroup(self)
        for i, rb in enumerate((self.rb_auto, self.rb_windows, self.rb_city)):
            self.loc_group.addButton(rb, i)
            loc.addWidget(rb, i, 0, 1, 3)
        self.rb_windows.setEnabled(h.windowsLocationSupported())
        mode = h.location_cfg.get("mode", "auto")
        {"auto": self.rb_auto, "windows": self.rb_windows, "city": self.rb_city}.get(mode, self.rb_auto).setChecked(True)
        self.loc_group.buttonClicked.connect(self._onLocationMode)

        row = QHBoxLayout()
        self.ed_city = QLineEdit()
        self.ed_city.returnPressed.connect(self._search)
        city = (h.location_cfg.get("city") or {}).get("name", "")
        self.ed_city.setText(city)
        self.btn_search = QPushButton()
        self.btn_search.clicked.connect(self._search)
        row.addWidget(self.ed_city, 1)
        row.addWidget(self.btn_search)
        row_w = QWidget()
        row_w.setLayout(row)
        row.setContentsMargins(px(24), 0, 0, 0)
        loc.addWidget(row_w, 3, 0, 1, 3)

        self.lst_results = QListWidget()
        self.lst_results.setMaximumHeight(px(150))
        self.lst_results.itemClicked.connect(self._onPickCity)
        self.lst_results.hide()
        loc.addWidget(self.lst_results, 4, 0, 1, 3)
        self.lbl_search_status = QLabel()
        self.lbl_search_status.setObjectName("hint")
        self.lbl_search_status.hide()
        loc.addWidget(self.lbl_search_status, 5, 0, 1, 3)
        self.lbl_current = QLabel()
        self.lbl_current.setObjectName("hint")
        loc.addWidget(self.lbl_current, 6, 0, 1, 3)

        # Appearance
        self.sec_appearance = self._section(root)
        ap = self._card(root)
        self.lbl_opacity = QLabel()
        self.sld_opacity = QSlider(Qt.Horizontal)
        self.sld_opacity.setRange(20, 100)
        self.sld_opacity.setValue(h.bg_opacity)
        self.val_opacity = QLabel()
        self.val_opacity.setObjectName("value")
        self.sld_opacity.valueChanged.connect(self._onOpacity)
        ap.addWidget(self.lbl_opacity, 0, 0)
        ap.addWidget(self.sld_opacity, 0, 1)
        ap.addWidget(self.val_opacity, 0, 2)

        self.lbl_size = QLabel()
        self.sld_size = QSlider(Qt.Horizontal)
        self.sld_size.setRange(70, 200)
        self.sld_size.setSingleStep(5)
        self.sld_size.setValue(int(round(h.ui_scale * 100)))
        self.val_size = QLabel()
        self.val_size.setObjectName("value")
        self.sld_size.valueChanged.connect(self._onSizeMoved)
        self.sld_size.sliderReleased.connect(self._onSizeCommit)
        ap.addWidget(self.lbl_size, 1, 0)
        ap.addWidget(self.sld_size, 1, 1)
        ap.addWidget(self.val_size, 1, 2)
        self.lbl_size_hint = QLabel()
        self.lbl_size_hint.setObjectName("hint")
        ap.addWidget(self.lbl_size_hint, 2, 0, 1, 3)
        self._updateSliderLabels()

        # Units
        self.sec_units = self._section(root)
        un = self._card(root)
        self.lbl_temp = QLabel()
        self.cmb_temp = QComboBox()
        self.lbl_time = QLabel()
        self.cmb_time = QComboBox()
        self.lbl_units = QLabel()
        self.cmb_units = QComboBox()
        for r, (lbl, cmb) in enumerate(((self.lbl_temp, self.cmb_temp), (self.lbl_time, self.cmb_time),
                                        (self.lbl_units, self.cmb_units))):
            un.addWidget(lbl, r, 0)
            un.addWidget(cmb, r, 1, 1, 2)
        for code in ("celsius", "fahrenheit"):
            self.cmb_temp.addItem("", code)
        for code in ("24h", "12h"):
            self.cmb_time.addItem("", code)
        for code in ("metric", "imperial"):
            self.cmb_units.addItem("", code)
        self.cmb_temp.setCurrentIndex(0 if h.temperature_unit == "celsius" else 1)
        self.cmb_time.setCurrentIndex(0 if h.time_format == "24h" else 1)
        self.cmb_units.setCurrentIndex(0 if h.unit_system == "metric" else 1)
        self.cmb_temp.currentIndexChanged.connect(
            lambda i: None if self._building else h.setTemperatureUnit(self.cmb_temp.itemData(i)))
        self.cmb_time.currentIndexChanged.connect(
            lambda i: None if self._building else h.setTimeFormat(self.cmb_time.itemData(i)))
        self.cmb_units.currentIndexChanged.connect(
            lambda i: None if self._building else h.setUnitSystem(self.cmb_units.itemData(i)))

        root.addStretch(1)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(px(22), 0, px(22), 0)
        bottom.addStretch(1)
        self.btn_done = QPushButton()
        self.btn_done.setObjectName("primary")
        self.btn_done.clicked.connect(self.close)
        bottom.addWidget(self.btn_done)
        outer.addLayout(bottom)
        self.setMinimumSize(px(440), px(260))
        self._wheel_guard = _WheelGuard(self)
        for w in (self.cmb_language, self.cmb_refresh, self.cmb_temp, self.cmb_time, self.cmb_units,
                  self.sld_opacity, self.sld_size):
            w.setFocusPolicy(Qt.StrongFocus)
            w.installEventFilter(self._wheel_guard)
        self._fitted = False

    def showEvent(self, event):
        super().showEvent(event)
        if not self._fitted:
            self._fitted = True
            self._fitToScreen()

    def _fitToScreen(self):
        """Size the window to its content, but never taller than ~85% of the screen."""
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        content_h = self.scroll.widget().sizeHint().height()
        chrome_h = self.sizeHint().height() - self.scroll.sizeHint().height()
        width = max(self.minimumWidth(), self.scroll.widget().sizeHint().width() + 24)
        height = min(content_h + chrome_h + 8, int(area.height() * 0.85))
        self.resize(min(width, area.width() - 40), max(height, self.minimumHeight()))
        geo = self.frameGeometry()
        geo.moveCenter(area.center())
        self.move(geo.topLeft())

    def retranslate(self):
        t = self.t
        self.setWindowTitle(t("settings_title"))
        self.title.setText(t("settings_title"))
        self.sec_general.setText(t("section_general").upper())
        self.sec_location.setText(t("section_location").upper())
        self.sec_appearance.setText(t("section_appearance").upper())
        self.sec_units.setText(t("section_units").upper())
        self.lbl_language.setText(t("language_label"))
        self.chk_startup.setText(t("startup_checkbox"))
        self.lbl_refresh.setText(t("refresh_label"))
        for i, m in enumerate(REFRESH_CHOICES):
            self.cmb_refresh.setItemText(i, t("minutes_fmt").format(n=m))
        self.rb_auto.setText(t("location_auto"))
        self.rb_windows.setText(t("location_windows_desc"))
        self.rb_city.setText(t("location_city"))
        self.ed_city.setPlaceholderText(t("search_placeholder"))
        self.btn_search.setText(t("search_button"))
        self.lbl_opacity.setText(t("opacity_label"))
        self.lbl_size.setText(t("size_label"))
        self.lbl_size_hint.setText(t("resize_hint"))
        self.lbl_temp.setText(t("temp_unit_label"))
        self.lbl_time.setText(t("time_format_label"))
        self.lbl_units.setText(t("units_label"))
        self.cmb_temp.setItemText(0, t("celsius"))
        self.cmb_temp.setItemText(1, t("fahrenheit"))
        self.cmb_time.setItemText(0, t("time_24h"))
        self.cmb_time.setItemText(1, t("time_12h"))
        self.cmb_units.setItemText(0, t("metric"))
        self.cmb_units.setItemText(1, t("imperial"))
        self.btn_done.setText(t("close_button"))
        self.refreshCurrentLocation()

    def refreshCurrentLocation(self):
        name = self.host.currentLocationName()
        self.lbl_current.setText(self.t("current_location_fmt").format(name=name) if name else "")

    # -- handlers -------------------------------------------------------------
    def _onLanguage(self, index):
        if self._building:
            return
        self.host.setLanguage(self.cmb_language.itemData(index))
        self.retranslate()

    def _onLocationMode(self, button):
        if button is self.rb_auto:
            self.host.setLocationConfig({"mode": "auto", "city": self.host.location_cfg.get("city")})
        elif button is self.rb_windows:
            if not self.host.setLocationConfig({"mode": "windows", "city": self.host.location_cfg.get("city")}):
                self.rb_auto.setChecked(True)
        else:
            city = self.host.location_cfg.get("city")
            if city and city.get("lat") is not None:
                self.host.setLocationConfig({"mode": "city", "city": city})
            else:
                self.ed_city.setFocus()

    def _search(self):
        query = self.ed_city.text().strip()
        if not query:
            return
        self.btn_search.setEnabled(False)
        self.lbl_search_status.setText(self.t("loading"))
        self.lbl_search_status.show()
        lang = SERVICE_LANGUAGE_CODES.get(self.host.current_language, {}).get("geocoding", "en")

        def work():
            try:
                with requests.Session() as session:
                    results = search_cities(session, query, lang)
                self._bridge.done.emit(results, None)
            except Exception as e:  # network errors etc.
                self._bridge.done.emit([], e)

        threading.Thread(target=work, daemon=True).start()

    def _onSearchDone(self, results, error):
        self.btn_search.setEnabled(True)
        self._search_results = results or []
        self.lst_results.clear()
        if error is not None:
            self.lbl_search_status.setText(self.t("no_connection"))
            self.lst_results.hide()
            return
        if not self._search_results:
            self.lbl_search_status.setText(self.t("search_no_results"))
            self.lst_results.hide()
            return
        self.lbl_search_status.hide()
        for i, loc in enumerate(self._search_results):
            item = QListWidgetItem(getattr(loc, "label", loc.name))
            item.setData(Qt.UserRole, i)
            self.lst_results.addItem(item)
        self.lst_results.show()

    def _onPickCity(self, item):
        loc = self._search_results[item.data(Qt.UserRole)]
        city = {"name": loc.name, "lat": loc.lat, "lon": loc.lon, "country": loc.country}
        self.ed_city.setText(loc.name)
        self.lst_results.hide()
        self.rb_city.setChecked(True)
        self.host.setLocationConfig({"mode": "city", "city": city})
        self.refreshCurrentLocation()

    def _updateSliderLabels(self):
        self.val_opacity.setText(f"{self.sld_opacity.value()}%")
        self.val_size.setText(f"{self.sld_size.value()}%")

    def _onOpacity(self, value):
        self._updateSliderLabels()
        if not self._building:
            self.host.setBackgroundOpacity(value)

    def _onSizeMoved(self, value):
        self._updateSliderLabels()
        if not self._building and not self.sld_size.isSliderDown():
            self.host.setUiScale(value / 100.0)   # keyboard / click on the groove

    def _onSizeCommit(self):
        self.host.setUiScale(self.sld_size.value() / 100.0)

    def syncScale(self, scale):
        """Called by the widget when it is resized with the mouse."""
        self.sld_size.blockSignals(True)
        self.sld_size.setValue(int(round(scale * 100)))
        self.sld_size.blockSignals(False)
        self._updateSliderLabels()
