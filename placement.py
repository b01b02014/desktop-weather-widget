"""
Where the widget sits on a multi-monitor desktop.

The widget remembers a "home": the monitor it was placed on plus the offset from that monitor's
top-left corner. Absolute desktop coordinates are not enough, because they shift whenever a monitor
is switched off, unplugged or becomes the primary one.

`target_position()` turns a home into a position for the monitors connected right now: the home
monitor if it is there, otherwise a visible spot on the primary monitor. The home itself never
changes here, so the widget goes back when the monitor returns.
"""

from PyQt5.QtCore import QPoint, QRect

MIN_VISIBLE = 80    # px that must stay visible of a widget deliberately placed partly off-screen


def _hardware_id(screen):
    return "|".join((screen.manufacturer() or "", screen.model() or "", screen.serialNumber() or "")).strip("|")


def _overlap(a, b):
    r = a.intersected(b)
    return max(0, r.width()) * max(0, r.height())


def screen_for_rect(rect, screens):
    """The screen showing most of `rect`, or None if it is off every screen."""
    best = max(screens, key=lambda s: _overlap(rect, s.geometry()), default=None)
    return best if best is not None and _overlap(rect, best.geometry()) > 0 else None


def _fully_visible(rect, screens):
    # available areas never overlap (except when mirrored), so the areas can be summed
    return sum(_overlap(rect, s.availableGeometry()) for s in screens) >= rect.width() * rect.height()


def is_reachable(rect, screens):
    """True if enough of `rect` is on some screen to see it and grab it."""
    for s in screens:
        r = rect.intersected(s.availableGeometry())
        if r.width() >= min(MIN_VISIBLE, rect.width()) and r.height() >= min(MIN_VISIBLE, rect.height()):
            return True
    return False


def make_home(rect, screens):
    """Describe the current placement (JSON-serialisable), or None if `rect` is off-screen."""
    screen = screen_for_rect(rect, screens)
    if screen is None:
        return None
    geo = screen.geometry()
    return {
        "name": screen.name(),
        "hardware": _hardware_id(screen),
        "origin": [geo.x(), geo.y()],
        "size": [geo.width(), geo.height()],
        "offset": [rect.x() - geo.x(), rect.y() - geo.y()],
        # the user let it hang over an edge on purpose: do not pull it back in
        "partial": not _fully_visible(rect, screens),
    }


def find_home_screen(home, screens):
    """The connected screen that `home` refers to, or None."""
    best, best_score = None, 0
    for s in screens:
        geo = s.geometry()
        hardware = _hardware_id(s)
        same_name = s.name() == home.get("name")
        if home.get("hardware") and hardware:
            if hardware != home["hardware"]:
                continue
        elif not same_name:
            continue
        # tie-breakers for two identical monitors
        score = (1 + 4 * same_name + 2 * ([geo.x(), geo.y()] == home.get("origin"))
                 + ([geo.width(), geo.height()] == home.get("size")))
        if score > best_score:
            best, best_score = s, score
    return best


def target_position(home, size, screens, primary):
    """Top-left position for a widget of `size`, or None when no screen is connected."""
    screen = find_home_screen(home, screens)
    at_home = screen is not None
    if screen is None:
        screen = primary or (screens[0] if screens else None)
    if screen is None:
        return None
    geo, area = screen.geometry(), screen.availableGeometry()
    pos = QPoint(geo.x() + home["offset"][0], geo.y() + home["offset"][1])
    rect = QRect(pos, size)
    if at_home and (is_reachable(rect, [screen]) if home.get("partial") else _fully_visible(rect, screens)):
        return pos
    # Fit inside the screen; if the widget is larger than it, keep the top-left corner visible
    x = max(area.x(), min(pos.x(), area.x() + area.width() - size.width()))
    y = max(area.y(), min(pos.y(), area.y() + area.height() - size.height()))
    return QPoint(x, y)
