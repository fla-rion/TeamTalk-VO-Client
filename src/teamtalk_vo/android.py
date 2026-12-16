"""Android-Helfer: TalkBack-Ansagen, Live Regions, Mikrofon-Berechtigung.

Greift über Chaquopy auf die nativen Views zu, die Toga erzeugt.
Jede Funktion ist fehlertolerant: Eine fehlgeschlagene Ansage darf die App nie beenden.
"""
from __future__ import annotations

from java import jclass

View = jclass("android.view.View")
PackageManager = jclass("android.content.pm.PackageManager")
MainActivity = jclass("org.beeware.android.MainActivity")

RECORD_AUDIO = "android.permission.RECORD_AUDIO"
_PERMISSION_REQUEST = 4711


def _activity():
    return MainActivity.singletonThis


def set_live_region(widget, assertive: bool = False) -> None:
    """TalkBack liest Textänderungen dieses Widgets automatisch vor."""
    try:
        mode = (View.ACCESSIBILITY_LIVE_REGION_ASSERTIVE if assertive
                else View.ACCESSIBILITY_LIVE_REGION_POLITE)
        widget._impl.native.setAccessibilityLiveRegion(mode)
    except Exception:
        pass


def set_description(widget, text: str) -> None:
    """Beschriftung, die TalkBack statt des sichtbaren Inhalts vorliest."""
    try:
        widget._impl.native.setContentDescription(text)
    except Exception:
        pass


def announce(text: str) -> None:
    """Sofortige TalkBack-Ansage, ohne den Fokus zu verschieben."""
    try:
        decor = _activity().getWindow().getDecorView()
        decor.announceForAccessibility(text)
    except Exception:
        pass


def has_microphone_permission() -> bool:
    try:
        return _activity().checkSelfPermission(RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
    except Exception:
        return False


def request_microphone_permission() -> None:
    """Fragt die Mikrofon-Berechtigung an (Android-Systemdialog)."""
    try:
        if not has_microphone_permission():
            _activity().requestPermissions([RECORD_AUDIO], _PERMISSION_REQUEST)
    except Exception:
        pass
