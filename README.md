# 🌤️ Desktop Weather Widget v3.0

A clean, glassy desktop weather widget for Windows. It shows today's **24-hour temperature curve and rain
amounts** at a glance, without hovering. It also shows public holidays for wherever the weather is.

**Languages:** English · 繁體中文 · 简体中文 · 日本語 · 한국어

<p>
  <img src="screenshots/widget_zh_TW.png" width="300" alt="Widget (Traditional Chinese)">
  <img src="screenshots/day_chart_zh_TW.png" width="300" alt="Another day's 24-hour chart">
  <img src="screenshots/forecast_16_zh_TW.png" width="300" alt="16-day calendar">
  <img src="screenshots/settings_zh_TW.png" width="300" alt="Settings window">
</p>

---

## ✨ Features

### 📈 Today at a glance
- **24-hour chart** for the day: a smooth temperature curve, plus rain bars sized by the amount (mm or in)
  and shaded by the chance of rain. Night hours are tinted, and icons show every 3 hours.
- A dashed **"now" marker** sits on the current hour. The line above the chart shows that hour's weather,
  temperature, chance of rain and amount. **Hover the chart** to read any other hour.
- A **rain summary** such as "Rain in 45 min (80%)", "Rain likely around 15:00 (70%)" or "No rain expected
  today". It uses Open-Meteo's 15-minute nowcast for the next 2 hours.
- Simple levels: **wind** and **UV** are shown as weak / moderate / strong (exact values in the tooltip),
  next to humidity and air quality.

### 📅 5, 7 or 16-day forecast
- Switch between **5 days**, **7 days** (always reaches the coming weekend) and a **16-day calendar** with
  weekends highlighted. 16 days is the most the data source offers; expect less accuracy after about 7 days.
- Each day shows an icon, chance of rain and its low/high on a temperature range bar.
- **Click a day** to switch the chart to that day's 24 hours.

### 🎉 Public holidays (by location)
- Holidays come from the **location's country, not the UI language**. Example: the UI is in Chinese and
  the location is Tokyo, so Japanese holidays are shown.
- Today's holiday appears next to the date. Holidays in the forecast are highlighted.
  Data comes from [python-holidays](https://github.com/vacanza/holidays).

### ⚙️ Settings window (⚙ button or tray menu)
- **Language:** follows Windows on the first run, and can be changed at any time.
- **Location:** automatic (IP), Windows location (GPS / Wi-Fi), or search for a specific city.
- **Start with Windows** on/off.
- **Background opacity** slider.
- **Widget size:** use the slider (70–200 %) or drag the ◢ corner of the widget.
- **Refresh interval:** 10 / 15 / 30 / **60 (default)** / 120 minutes.
- Units: °C / °F, 24 h / 12 h, metric / imperial.

### 🖥️ Desktop behaviour
- **Multiple monitors:** if the widget's monitor is turned off, it moves to a visible spot on the primary monitor
  and goes back when the monitor returns. A locked widget stays where you locked it.
- Sits on the desktop behind other windows. Drag it anywhere, or lock its position (🔒).
- Click-through mode and show/hide are in the tray menu.
- Network requests run in the background, so the widget never freezes. Offline and sleep/wake are handled
  with automatic retries.

---

## 🚀 Install (Windows)

Use a normal (non-administrator) PowerShell window and keep the project in your user folder,
not in `C:\Windows\System32`.

1. Install **Python 3.8+** from [python.org](https://www.python.org/downloads/) and tick *"Add python.exe to PATH"*.
2. Download this repository: `git clone` it, or *Code → Download ZIP* and extract it.
3. In **PowerShell**, inside the project folder, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

This installs the packages, builds **`DesktopWeather.exe`**, and installs it to:

```
%LOCALAPPDATA%\Programs\DesktopWeather\DesktopWeather.exe
```

(In PowerShell that path is `$env:LOCALAPPDATA\Programs\DesktopWeather\DesktopWeather.exe`, so run it with
`& "$env:LOCALAPPDATA\Programs\DesktopWeather\DesktopWeather.exe"`.)
It also adds **Start Menu** and **Desktop** shortcuts named *Desktop Weather*, then starts the widget.
Turn on *Start with Windows* in ⚙ Settings if you want it at login.

> Running from source instead: `pip install -r requirements.txt`, then `pythonw weather_widget_final.pyw`.
> `build_exe.bat` still works too. It puts the exe in the project's `dist\` folder.

---

## 🗂️ Project layout

| File | Purpose |
|------|---------|
| `weather_widget_final.pyw` | Main window, tray, settings persistence |
| `charts.py` | 24-hour chart and temperature range bar (QPainter) |
| `placement.py` | Remembers the widget's monitor and keeps it on screen |
| `weather_icons.py` | Vector weather icons |
| `weather_service.py` | Location lookup, Open-Meteo forecast and air quality, data model |
| `settings_dialog.py` | Settings window |
| `i18n.py` | All UI text (en, zh_TW, zh_CN, ja, ko) |
| `install.ps1` | Build the exe and install it with shortcuts |

## 🔌 Data sources
- [Open-Meteo](https://open-meteo.com/): forecast, 15-minute nowcast, air quality and geocoding (no API key)
- [OpenStreetMap Nominatim](https://nominatim.openstreetmap.org/): city names in your language
- [ip-api.com](https://ip-api.com/): automatic location
- [python-holidays](https://github.com/vacanza/holidays): public holidays

## 🌐 Adding a language
See [CONTRIBUTING.md](CONTRIBUTING.md): copy the `"en"` block in `i18n.py` and translate it.

## 📝 License
MIT. Originally created by [@malkosvetnik](https://github.com/malkosvetnik/Desktop-Weather-Widget).
