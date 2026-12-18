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


# ----------------------------------------------------------------------
# Benachrichtigungen, Vibration, Hintergrundbetrieb
# ----------------------------------------------------------------------

CHANNEL_ID = "teamtalk_events"
POST_NOTIFICATIONS = "android.permission.POST_NOTIFICATIONS"
_notification_id = 100
_wake_locks: list = []


def vibrate(milliseconds: int = 120) -> None:
    try:
        Context = jclass("android.content.Context")
        VibrationEffect = jclass("android.os.VibrationEffect")
        vibrator = _activity().getSystemService(Context.VIBRATOR_SERVICE)
        vibrator.vibrate(VibrationEffect.createOneShot(int(milliseconds),
                                                       VibrationEffect.DEFAULT_AMPLITUDE))
    except Exception:
        pass


def request_notification_permission(app) -> None:
    """Ab Android 13 muss die Anzeige von Benachrichtigungen erlaubt werden."""
    try:
        if _activity().checkSelfPermission(POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED:
            app._impl.request_permissions([POST_NOTIFICATIONS], on_complete=lambda p, r: None)
    except Exception:
        pass


def notify(title: str, text: str) -> None:
    """Systembenachrichtigung (z. B. neue Privatnachricht bei ausgeblendeter App)."""
    global _notification_id
    try:
        Context = jclass("android.content.Context")
        NotificationManager = jclass("android.app.NotificationManager")
        NotificationChannel = jclass("android.app.NotificationChannel")
        Builder = jclass("android.app.Notification$Builder")
        activity = _activity()
        manager = activity.getSystemService(Context.NOTIFICATION_SERVICE)
        manager.createNotificationChannel(NotificationChannel(
            CHANNEL_ID, "TeamTalk-Ereignisse", NotificationManager.IMPORTANCE_DEFAULT))
        builder = Builder(activity, CHANNEL_ID)
        builder.setContentTitle(title).setContentText(text).setAutoCancel(True)
        builder.setSmallIcon(activity.getApplicationInfo().icon)
        _notification_id += 1
        manager.notify(_notification_id, builder.build())
    except Exception:
        pass


def keep_alive(enable: bool) -> None:
    """CPU und WLAN wachhalten, solange die Verbindung bestehen soll."""
    try:
        Context = jclass("android.content.Context")
        PowerManager = jclass("android.os.PowerManager")
        WifiManager = jclass("android.net.wifi.WifiManager")
        if enable and not _wake_locks:
            activity = _activity()
            power = activity.getSystemService(Context.POWER_SERVICE)
            cpu = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "TeamTalkVO:cpu")
            cpu.acquire()
            wifi = activity.getApplicationContext().getSystemService(Context.WIFI_SERVICE)
            lock = wifi.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "TeamTalkVO:wifi")
            lock.acquire()
            _wake_locks.extend([cpu, lock])
        elif not enable:
            while _wake_locks:
                lock = _wake_locks.pop()
                if lock.isHeld():
                    lock.release()
    except Exception:
        pass


def share_text(app, title: str, text: str) -> None:
    """Android-Teilen-Dialog für einen Text."""
    try:
        intent = Intent(Intent.ACTION_SEND)
        intent.setType("text/plain")
        intent.putExtra(Intent.EXTRA_SUBJECT, title)
        intent.putExtra(Intent.EXTRA_TEXT, text)
        app._impl.start_activity(Intent.createChooser(intent, title), on_complete=lambda c, d: None)
    except Exception:
        pass


def clipboard_text() -> str:
    try:
        Context = jclass("android.content.Context")
        clip = _activity().getSystemService(Context.CLIPBOARD_SERVICE).getPrimaryClip()
        if clip is not None and clip.getItemCount() > 0:
            return str(clip.getItemAt(0).coerceToText(_activity()))
    except Exception:
        pass
    return ""


def incoming_link() -> str:
    """tt://-Link oder .tt-Datei, mit der die App geöffnet wurde ('' falls keiner)."""
    try:
        data = _activity().getIntent().getData()
        return str(data.toString()) if data is not None else ""
    except Exception:
        return ""


# ----------------------------------------------------------------------
# Netzwerk und Updates
# ----------------------------------------------------------------------

def http_get(url: str, timeout_ms: int = 15000) -> str:
    """HTTPS-Abfrage über die Android-Netzwerkschicht (System-Zertifikate). Blockiert."""
    URL = jclass("java.net.URL")
    Scanner = jclass("java.util.Scanner")
    conn = URL(url).openConnection()
    conn.setConnectTimeout(timeout_ms)
    conn.setReadTimeout(timeout_ms)
    conn.setRequestProperty("User-Agent", "TeamTalk-VO-Client-Android")
    conn.setRequestProperty("Accept", "application/vnd.github+json")
    stream = conn.getInputStream()
    try:
        scanner = Scanner(stream, "UTF-8").useDelimiter("\\A")
        return str(scanner.next()) if scanner.hasNext() else ""
    finally:
        stream.close()


def start_download(url: str, filename: str, title: str) -> int:
    """Download über den Android-DownloadManager (mit Benachrichtigung). Liefert die ID oder -1."""
    try:
        Context = jclass("android.content.Context")
        Request = jclass("android.app.DownloadManager$Request")
        Environment = jclass("android.os.Environment")
        Uri = jclass("android.net.Uri")
        manager = _activity().getSystemService(Context.DOWNLOAD_SERVICE)
        req = Request(Uri.parse(url))
        req.setTitle(title)
        req.setMimeType("application/vnd.android.package-archive")
        req.setNotificationVisibility(Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
        req.setDestinationInExternalFilesDir(_activity(), Environment.DIRECTORY_DOWNLOADS, filename)
        return int(manager.enqueue(req))
    except Exception:
        return -1


def download_state(download_id: int) -> tuple:
    """(Status, geladen, gesamt): Status 'running', 'done', 'failed' oder 'unknown'."""
    try:
        Context = jclass("android.content.Context")
        DM = jclass("android.app.DownloadManager")
        Query = jclass("android.app.DownloadManager$Query")
        manager = _activity().getSystemService(Context.DOWNLOAD_SERVICE)
        cursor = manager.query(Query().setFilterById(int(download_id)))
        try:
            if not cursor.moveToFirst():
                return ("unknown", 0, 0)
            status = cursor.getInt(cursor.getColumnIndex(DM.COLUMN_STATUS))
            done = cursor.getLong(cursor.getColumnIndex(DM.COLUMN_BYTES_DOWNLOADED_SO_FAR))
            total = cursor.getLong(cursor.getColumnIndex(DM.COLUMN_TOTAL_SIZE_BYTES))
        finally:
            cursor.close()
        if status == DM.STATUS_SUCCESSFUL:
            return ("done", int(done), int(total))
        if status == DM.STATUS_FAILED:
            return ("failed", int(done), int(total))
        return ("running", int(done), int(total))
    except Exception:
        return ("unknown", 0, 0)


def install_downloaded(app, download_id: int) -> bool:
    """Startet die Android-Paketinstallation für einen fertigen Download."""
    try:
        Context = jclass("android.content.Context")
        manager = _activity().getSystemService(Context.DOWNLOAD_SERVICE)
        uri = manager.getUriForDownloadedFile(int(download_id))
        if uri is None:
            return False
        intent = Intent(Intent.ACTION_VIEW)
        intent.setDataAndType(uri, "application/vnd.android.package-archive")
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK)
        _activity().startActivity(intent)
        return True
    except Exception:
        return False


def open_url(url: str) -> bool:
    """Öffnet eine Adresse im Browser (Rückfall, wenn die Installation nicht startet)."""
    try:
        Uri = jclass("android.net.Uri")
        intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        _activity().startActivity(intent)
        return True
    except Exception:
        return False


def installed_version() -> tuple:
    """(versionName, versionCode) des installierten Pakets; ('', 0) wenn nicht lesbar."""
    try:
        activity = _activity()
        info = activity.getPackageManager().getPackageInfo(activity.getPackageName(), 0)
        code = int(info.getLongVersionCode()) if hasattr(info, "getLongVersionCode") else int(info.versionCode)
        return (str(info.versionName or ""), code)
    except Exception:
        return ("", 0)


def can_install_packages() -> bool:
    try:
        return bool(_activity().getPackageManager().canRequestPackageInstalls())
    except Exception:
        return True


def open_install_settings(app) -> None:
    """Einstellungsseite „Apps installieren erlauben“ für diese App."""
    try:
        Settings = jclass("android.provider.Settings")
        Uri = jclass("android.net.Uri")
        intent = Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + str(_activity().getPackageName())))
        app._impl.start_activity(intent, on_complete=lambda c, d: None)
    except Exception:
        pass


# ----------------------------------------------------------------------
# Hardware-Tastatur
# ----------------------------------------------------------------------

_key_listener = None


def install_key_handler(callback: Callable[[int, int, int, int], bool]) -> bool:
    """Tasten, die kein Eingabefeld verbraucht, an callback(keycode, meta, action, repeat) geben.

    Nutzt den „Unhandled Key Event Listener“ (Android 9 und neuer); Strg-Kombinationen
    und Medientasten erreichen ihn auch dann, wenn ein Textfeld den Fokus hat.
    """
    global _key_listener
    try:
        from java import dynamic_proxy
        Listener = jclass("android.view.ViewTreeObserver$OnUnhandledKeyEventListener")

        class _Listener(dynamic_proxy(Listener)):
            def onUnhandledKeyEvent(self, view, event):
                try:
                    return bool(callback(int(event.getKeyCode()), int(event.getMetaState()),
                                         int(event.getAction()), int(event.getRepeatCount())))
                except Exception:
                    return False

        _key_listener = _Listener()
        _activity().getWindow().getDecorView().getViewTreeObserver() \
            .addOnUnhandledKeyEventListener(_key_listener)
        return True
    except Exception:
        return False


KEY_ACTION_DOWN = 0
KEY_ACTION_UP = 1


# ----------------------------------------------------------------------
# Gerät und WLAN
# ----------------------------------------------------------------------

_multicast_lock = None


def device_name() -> str:
    try:
        Build = jclass("android.os.Build")
        return f"{Build.MANUFACTURER} {Build.MODEL}".strip()
    except Exception:
        return "Android"


def multicast(enable: bool) -> None:
    """Android filtert mDNS-Pakete ohne diese Sperre; nötig für die Geräte-Suche im WLAN."""
    global _multicast_lock
    try:
        Context = jclass("android.content.Context")
        if enable and _multicast_lock is None:
            wifi = _activity().getApplicationContext().getSystemService(Context.WIFI_SERVICE)
            _multicast_lock = wifi.createMulticastLock("TeamTalkVO:mdns")
            _multicast_lock.setReferenceCounted(False)
            _multicast_lock.acquire()
        elif not enable and _multicast_lock is not None:
            _multicast_lock.release()
            _multicast_lock = None
    except Exception:
        pass


def local_addresses() -> list:
    """Alle IPv4-Adressen des Geräts als (Schnittstelle, Adresse); WLAN zuerst."""
    found = []
    try:
        NetworkInterface = jclass("java.net.NetworkInterface")
        interfaces = NetworkInterface.getNetworkInterfaces()
        while interfaces.hasMoreElements():
            nic = interfaces.nextElement()
            if not nic.isUp() or nic.isLoopback():
                continue
            addrs = nic.getInetAddresses()
            while addrs.hasMoreElements():
                addr = addrs.nextElement()
                text = str(addr.getHostAddress())
                if "." in text and not text.startswith("169.254"):
                    found.append((str(nic.getName()), text))
    except Exception:
        pass
    found.sort(key=lambda p: (not p[0].startswith("wlan"), p[0]))
    return found


_wifi_boost_lock = None


def wifi_boost(enable: bool) -> None:
    """WLAN-Energiesparen aus und Bildschirm an, solange eingehende Verbindungen erwartet werden."""
    global _wifi_boost_lock
    try:
        Context = jclass("android.content.Context")
        WifiManager = jclass("android.net.wifi.WifiManager")
        WindowManager = jclass("android.view.WindowManager$LayoutParams")
        activity = _activity()
        if enable and _wifi_boost_lock is None:
            wifi = activity.getApplicationContext().getSystemService(Context.WIFI_SERVICE)
            _wifi_boost_lock = wifi.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "TeamTalkVO:pairing")
            _wifi_boost_lock.acquire()
        elif not enable and _wifi_boost_lock is not None:
            if _wifi_boost_lock.isHeld():
                _wifi_boost_lock.release()
            _wifi_boost_lock = None
        if enable:
            activity.getWindow().addFlags(WindowManager.FLAG_KEEP_SCREEN_ON)
        else:
            activity.getWindow().clearFlags(WindowManager.FLAG_KEEP_SCREEN_ON)
    except Exception:
        pass
