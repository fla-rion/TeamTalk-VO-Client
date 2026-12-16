"""Android-Helfer: TalkBack-Ansagen, Live Regions, Berechtigungen, Dateiauswahl.

Greift über Chaquopy auf die nativen Views zu, die Toga erzeugt.
Jede Funktion ist fehlertolerant: Eine fehlgeschlagene Ansage darf die App nie beenden.
"""
from __future__ import annotations

from typing import Callable, Optional

from java import jarray, jbyte, jclass

View = jclass("android.view.View")
PackageManager = jclass("android.content.pm.PackageManager")
Intent = jclass("android.content.Intent")
Activity = jclass("android.app.Activity")
OpenableColumns = jclass("android.provider.OpenableColumns")
FileInputStream = jclass("java.io.FileInputStream")
FileOutputStream = jclass("java.io.FileOutputStream")
MainActivity = jclass("org.beeware.android.MainActivity")

RECORD_AUDIO = "android.permission.RECORD_AUDIO"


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


# ----------------------------------------------------------------------
# Berechtigungen
# ----------------------------------------------------------------------

def has_microphone_permission() -> bool:
    try:
        return _activity().checkSelfPermission(RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
    except Exception:
        return False


def request_microphone_permission(app, on_result: Optional[Callable[[bool], None]] = None) -> None:
    """Fragt die Mikrofon-Berechtigung an (Android-Systemdialog)."""
    if has_microphone_permission():
        if on_result:
            on_result(True)
        return

    def done(permissions, results):
        granted = bool(results) and results[0] == PackageManager.PERMISSION_GRANTED
        if on_result:
            on_result(granted)

    try:
        app._impl.request_permissions([RECORD_AUDIO], on_complete=done)
    except Exception:
        if on_result:
            on_result(False)


# ----------------------------------------------------------------------
# Dateien (Storage Access Framework)
# ----------------------------------------------------------------------

def pick_file(app, on_picked: Callable[[object], None]) -> None:
    """Systemdialog „Datei öffnen“; ruft on_picked(uri) oder on_picked(None)."""
    intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
    intent.addCategory(Intent.CATEGORY_OPENABLE)
    intent.setType("*/*")

    def done(code, data):
        on_picked(data.getData() if code == Activity.RESULT_OK and data is not None else None)

    app._impl.start_activity(intent, on_complete=done)


def create_document(app, filename: str, on_created: Callable[[object], None]) -> None:
    """Systemdialog „Speichern unter“; ruft on_created(uri) oder on_created(None)."""
    intent = Intent(Intent.ACTION_CREATE_DOCUMENT)
    intent.addCategory(Intent.CATEGORY_OPENABLE)
    intent.setType("application/octet-stream")
    intent.putExtra(Intent.EXTRA_TITLE, filename)

    def done(code, data):
        on_created(data.getData() if code == Activity.RESULT_OK and data is not None else None)

    app._impl.start_activity(intent, on_complete=done)


def display_name(uri) -> str:
    """Dateiname eines content://-URI."""
    try:
        cursor = _activity().getContentResolver().query(uri, None, None, None, None)
        if cursor is not None:
            try:
                idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if idx >= 0 and cursor.moveToFirst():
                    return str(cursor.getString(idx))
            finally:
                cursor.close()
    except Exception:
        pass
    segment = uri.getLastPathSegment()
    return str(segment).rsplit("/", 1)[-1] if segment else "Datei"


def _copy(src, dst) -> None:
    buf = jarray(jbyte)(64 * 1024)
    try:
        while True:
            n = src.read(buf)
            if n <= 0:
                break
            dst.write(buf, 0, n)
        dst.flush()
    finally:
        src.close()
        dst.close()


def copy_uri_to_file(uri, path: str) -> None:
    _copy(_activity().getContentResolver().openInputStream(uri), FileOutputStream(path))


def copy_file_to_uri(path: str, uri) -> None:
    _copy(FileInputStream(path), _activity().getContentResolver().openOutputStream(uri))
