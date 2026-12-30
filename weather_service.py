"""
Network side of the widget: location lookup, forecast and air quality.

Everything here is plain Python (no Qt widgets) so it can run in a
background thread. `fetch_weather()` returns a `WeatherData` or raises
`WeatherError`.
"""

import json
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import List, Optional

import requests

USER_AGENT = "DesktopWeatherWidget/3.0 (+https://github.com/b01b02014/desktop-weather-widget)"

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
REVERSE_URL = "https://nominatim.openstreetmap.org/reverse"
IP_URL = "http://ip-api.com/json/"

FORECAST_DAYS = 16      # the most Open-Meteo offers


class WeatherError(Exception):
    """kind: 'network' | 'city_not_found' | 'location' | 'api'"""

    def __init__(self, kind, detail=""):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail


@dataclass
class Hour:
    time: datetime          # local time at the location
    temp: float             # °C
    code: int
    precip_prob: int        # %
    precip: float           # mm
    is_day: bool
    uv: float


@dataclass
class Day:
    date: date
    code: int
    temp_max: float
    temp_min: float
    precip_sum: float
    precip_prob_max: int
    sunrise: Optional[datetime]
    sunset: Optional[datetime]
    uv_max: float
    hours: List[Hour] = field(default_factory=list)


@dataclass
class Location:
    name: str
    lat: float
    lon: float
    country: Optional[str] = None


@dataclass
class WeatherData:
    location: Location
    utc_offset_seconds: int
    current_temp: float
    current_feels: float
    current_humidity: int
    current_code: int
    current_wind_kmh: float
    current_precip: float
    current_is_day: bool
    days: List[Day]
    minutely: list            # [(datetime, precip_mm, prob)]
    aqi: Optional[int] = None
    pollutants: dict = field(default_factory=dict)
    fetched_at: datetime = field(default_factory=datetime.now)
    notices: list = field(default_factory=list)   # e.g. ["windows_location_disabled"]

    def location_now(self):
        """Current wall-clock time at the location (naive datetime)."""
        return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=self.utc_offset_seconds)

    def today(self):
        today = self.location_now().date()
        for d in self.days:
            if d.date == today:
                return d
        return self.days[0] if self.days else None

    def current_uv(self):
        day = self.today()
        if not day or not day.hours:
            return 0.0
        now = self.location_now()
        best = min(day.hours, key=lambda h: abs((h.time - now).total_seconds()))
        return best.uv or 0.0


# ---------------------------------------------------------------------------
# Location
# ---------------------------------------------------------------------------

def search_cities(session, query, lang="en", count=6):
    """Return a list of Location matches for `query` (names in `lang`)."""
    r = session.get(GEOCODE_URL, params={"name": query, "count": count, "language": lang, "format": "json"},
                    timeout=10)
    r.raise_for_status()
    out = []
    for item in r.json().get("results", []) or []:
        label_parts = [item.get("name")]
        for key in ("admin1", "country"):
            if item.get(key) and item.get(key) not in label_parts:
                label_parts.append(item[key])
        loc = Location(item["name"], item["latitude"], item["longitude"],
                       (item.get("country_code") or "").upper() or None)
        loc.label = ", ".join(p for p in label_parts if p)
        out.append(loc)
    return out


def reverse_geocode(session, lat, lon, lang="en", cache=None):
    """(city name in `lang`, country code) for coordinates, via OpenStreetMap Nominatim."""
    key = (round(lat, 2), round(lon, 2), lang)
    if cache is not None and key in cache:
        return cache[key]
    try:
        r = session.get(REVERSE_URL, params={"format": "json", "lat": lat, "lon": lon, "zoom": 10,
                                             "accept-language": lang},
                        headers={"User-Agent": USER_AGENT}, timeout=6)
        if r.status_code == 200:
            addr = r.json().get("address", {})
            city = (addr.get("city") or addr.get("town") or addr.get("village") or addr.get("municipality")
                    or addr.get("county") or addr.get("state"))
            result = (city, (addr.get("country_code") or "").upper() or None)
            if cache is not None:
                cache[key] = result
            return result
    except requests.RequestException:
        pass
    return (None, None)


def ip_location(session):
    r = session.get(IP_URL, timeout=6)
    r.raise_for_status()
    data = r.json()
    if data.get("status") == "fail" or data.get("lat") is None:
        raise WeatherError("location", data.get("message", "ip lookup failed"))
    return Location(data.get("city") or "", data["lat"], data["lon"], data.get("countryCode"))


def windows_location_enabled():
    try:
        import winreg
    except ImportError:
        return False
    key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\location"

    def read(root):
        try:
            k = winreg.OpenKey(root, key_path)
            v, _ = winreg.QueryValueEx(k, "Value")
            winreg.CloseKey(k)
            return str(v).lower()
        except OSError:
            return None

    machine, user = read(winreg.HKEY_LOCAL_MACHINE), read(winreg.HKEY_CURRENT_USER)
    if machine == "deny" or user == "deny":
        return False
    return machine == "allow" or user == "allow"


_PS_LOCATION = r"""
Add-Type -AssemblyName System.Device
$w = New-Object System.Device.Location.GeoCoordinateWatcher
$w.Start()
$t = 0
while (($w.Status -ne 'Ready') -and ($t -lt 10)) { Start-Sleep -Milliseconds 500; $t += 0.5 }
if ($w.Status -eq 'Ready' -and -not $w.Position.Location.IsUnknown) {
    $c = $w.Position.Location
    @{ latitude = $c.Latitude; longitude = $c.Longitude; accuracy = $c.HorizontalAccuracy } | ConvertTo-Json -Compress
} else { Write-Output "ERROR: $($w.Status)" }
$w.Stop()
"""


def windows_location():
    """(lat, lon) from the Windows Location API via PowerShell, or None."""
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _PS_LOCATION],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = (result.stdout or "").strip()
    if result.returncode != 0 or not out or out.startswith("ERROR"):
        return None
    match = re.search(r"\{.*\}", out, re.S)
    try:
        data = json.loads(match.group(0) if match else out)
        return float(data["latitude"]), float(data["longitude"])
    except (ValueError, KeyError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Forecast
# ---------------------------------------------------------------------------

def _parse_time(value):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _representative_code(hours, fallback):
    """Most common daytime weather code (ties -> the more significant code)."""
    day_codes = [h.code for h in hours if h.is_day and 8 <= h.time.hour <= 20] or [h.code for h in hours]
    if not day_codes:
        return fallback
    counts = Counter(day_codes)
    return max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]


def _safe(values, i, default=0):
    try:
        v = values[i]
    except (IndexError, TypeError):
        return default
    return default if v is None else v


def parse_forecast(data, location):
    cur = data.get("current", {}) or {}
    hourly = data.get("hourly", {}) or {}
    daily = data.get("daily", {}) or {}

    hours_by_date = {}
    for i, t in enumerate(hourly.get("time", []) or []):
        dt = _parse_time(t)
        if dt is None or _safe(hourly.get("temperature_2m"), i, None) is None:
            continue    # the last hours of a long forecast can be empty
        h = Hour(
            time=dt,
            temp=float(_safe(hourly.get("temperature_2m"), i, 0.0)),
            code=int(_safe(hourly.get("weather_code"), i, 0)),
            precip_prob=int(round(_safe(hourly.get("precipitation_probability"), i, 0))),
            precip=float(_safe(hourly.get("precipitation"), i, 0.0)),
            is_day=bool(_safe(hourly.get("is_day"), i, 1)),
            uv=float(_safe(hourly.get("uv_index"), i, 0.0)),
        )
        hours_by_date.setdefault(dt.date(), []).append(h)

    days = []
    for i, t in enumerate(daily.get("time", []) or []):
        d = _parse_time(t)
        if d is None:
            continue
        if any(_safe(daily.get(k), i, None) is None for k in ("temperature_2m_max", "temperature_2m_min")):
            continue    # the last days of a long forecast can be empty
        d = d.date()
        hours = hours_by_date.get(d, [])
        fallback = int(_safe(daily.get("weather_code"), i, 0))
        days.append(Day(
            date=d,
            code=_representative_code(hours, fallback),
            temp_max=float(_safe(daily.get("temperature_2m_max"), i, 0.0)),
            temp_min=float(_safe(daily.get("temperature_2m_min"), i, 0.0)),
            precip_sum=float(_safe(daily.get("precipitation_sum"), i, 0.0)),
            precip_prob_max=int(round(_safe(daily.get("precipitation_probability_max"), i, 0))),
            sunrise=_parse_time(_safe(daily.get("sunrise"), i, None)),
            sunset=_parse_time(_safe(daily.get("sunset"), i, None)),
            uv_max=float(_safe(daily.get("uv_index_max"), i, 0.0)),
            hours=hours,
        ))

    minutely = []
    m = data.get("minutely_15", {}) or {}
    for i, t in enumerate(m.get("time", []) or []):
        dt = _parse_time(t)
        if dt is not None:
            minutely.append((dt, float(_safe(m.get("precipitation"), i, 0.0)),
                             int(round(_safe(m.get("precipitation_probability"), i, 0)))))

    return WeatherData(
        location=location,
        utc_offset_seconds=int(data.get("utc_offset_seconds", 0) or 0),
        current_temp=float(cur.get("temperature_2m", 0.0) or 0.0),
        current_feels=float(cur.get("apparent_temperature", 0.0) or 0.0),
        current_humidity=int(cur.get("relative_humidity_2m", 0) or 0),
        current_code=int(cur.get("weather_code", 0) or 0),
        current_wind_kmh=float(cur.get("wind_speed_10m", 0.0) or 0.0),
        current_precip=float(cur.get("precipitation", 0.0) or 0.0),
        current_is_day=bool(cur.get("is_day", 1)),
        days=days,
        minutely=minutely,
    )


def fetch_forecast(session, location):
    params = {
        "latitude": location.lat,
        "longitude": location.lon,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,"
                   "wind_speed_10m,precipitation,is_day",
        "minutely_15": "precipitation,precipitation_probability",
        "hourly": "temperature_2m,weather_code,precipitation_probability,precipitation,is_day,uv_index",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,"
                 "precipitation_probability_max,sunrise,sunset,uv_index_max",
        "timezone": "auto",
        "forecast_days": FORECAST_DAYS,
        "forecast_minutely_15": 12,     # the rain summary only looks 2 hours ahead
        "wind_speed_unit": "kmh",
        "temperature_unit": "celsius",
        "precipitation_unit": "mm",
    }
    try:
        r = session.get(FORECAST_URL, params=params, timeout=15)
    except requests.RequestException as e:
        raise WeatherError("network", str(e))
    if r.status_code != 200:
        raise WeatherError("api", str(r.status_code))
    return parse_forecast(r.json(), location)


def fetch_air_quality(session, lat, lon):
    try:
        r = session.get(AIR_URL, params={
            "latitude": lat, "longitude": lon,
            "current": "european_aqi,pm10,pm2_5,carbon_monoxide,nitrogen_dioxide,sulphur_dioxide,ozone",
        }, timeout=10)
        if r.status_code != 200:
            return None, {}
        cur = r.json().get("current", {}) or {}
        pollutants = {
            "pm2_5": cur.get("pm2_5"), "pm10": cur.get("pm10"), "o3": cur.get("ozone"),
            "no2": cur.get("nitrogen_dioxide"), "so2": cur.get("sulphur_dioxide"), "co": cur.get("carbon_monoxide"),
        }
        return cur.get("european_aqi"), {k: v for k, v in pollutants.items() if v is not None}
    except requests.RequestException:
        return None, {}


def fetch_weather(session, location_cfg, lang_codes, reverse_cache=None):
    """
    location_cfg: {"mode": "auto"|"windows"|"city", "city": {name, lat, lon, country} or None}
    lang_codes:   SERVICE_LANGUAGE_CODES entry for the UI language
    """
    notices = []
    mode = location_cfg.get("mode", "auto")
    location = None

    try:
        if mode == "windows":
            if not windows_location_enabled():
                notices.append("windows_location_disabled")
            else:
                coords = windows_location()
                if coords:
                    location = Location("", coords[0], coords[1])
                else:
                    notices.append("windows_location_failed")

        if location is None and mode == "city":
            city = location_cfg.get("city") or {}
            if city.get("lat") is not None and city.get("lon") is not None:
                location = Location(city.get("name") or "", city["lat"], city["lon"], city.get("country"))
            elif city.get("name"):
                matches = search_cities(session, city["name"], lang_codes.get("geocoding", "en"), count=1)
                if not matches:
                    raise WeatherError("city_not_found", city["name"])
                location = matches[0]
            else:
                raise WeatherError("city_not_found", "")

        if location is None:
            location = ip_location(session)
    except requests.RequestException as e:
        raise WeatherError("network", str(e))

    # City name in the UI language + country code (for holidays)
    if mode != "city" or not location.name or not location.country:
        name, country = reverse_geocode(session, location.lat, location.lon,
                                        lang_codes.get("nominatim", "en"), reverse_cache)
        if name and mode != "city":
            location.name = name
        if country:
            location.country = country

    data = fetch_forecast(session, location)
    data.aqi, data.pollutants = fetch_air_quality(session, location.lat, location.lon)
    data.notices = notices
    return data
