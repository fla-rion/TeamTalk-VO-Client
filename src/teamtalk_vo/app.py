"""TeamTalk VO Client für Android (Toga/BeeWare).

Fünf Tabs (mehr erlaubt die Android-Navigationsleiste nicht):
Verbindung, Kanäle, Chat, Audio und Mehr (alle weiteren Bereiche, siehe more.py). Alle Bedienelemente sind native
Android-Views, die TalkBack direkt vorliest; Statuszeilen sind Live Regions,
wichtige Ereignisse werden zusätzlich angesagt.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import threading
import time
from datetime import datetime
from pathlib import Path

import toga
from toga.style import Pack
from toga.style.pack import COLUMN, ROW

from . import android, core
from .more import MoreMixin
from .servers import Server, ServerList
from .keys import KeysMixin
from .streaming_ui import StreamingMixin
from .sync_ui import SyncMixin
from .tt import (STATUS_AWAY, STATUS_ONLINE, Subscription, TeamTalkClient, UserRight,
                 format_size)

ROOT_LABEL = "Hauptkanal"
NEW_SERVER = "Neuer Server"
TO_CHANNEL = "An den Kanal"
TO_BROADCAST = "Rundruf an alle"
NO_USER = "Kein Benutzer"
NO_FILE = "Keine Dateien"
PUMP_INTERVAL = 0.05
RECONNECT_DELAY = 5


def _row(*children) -> toga.Box:
    return toga.Box(children=list(children), style=Pack(direction=ROW, margin_bottom=6))


def _column(*children) -> toga.Box:
    return toga.Box(children=list(children), style=Pack(direction=COLUMN, margin=10))


def _heading(text: str) -> toga.Label:
    return toga.Label(text, style=Pack(margin_top=14, margin_bottom=4, font_weight="bold"))


def _unique(labels: dict, label: str, value) -> None:
    """Label eindeutig machen (Selection-Einträge müssen sich unterscheiden)."""
    base, n = label, 2
    while label in labels:
        label = f"{base} ({n})"
        n += 1
    labels[label] = value


class TeamTalkVOApp(KeysMixin, SyncMixin, StreamingMixin, MoreMixin, toga.App):
    # ------------------------------------------------------------------
    # Aufbau
    # ------------------------------------------------------------------

    def startup(self) -> None:
        data = Path(self.paths.data)
        self.servers = ServerList(data / "servers.json")
        self._settings_path = data / "settings.json"
        self.settings = self._load_settings()
        self._init_features()
        self._init_streaming()
        self._init_sync()
        self.client = TeamTalkClient(self._on_tt_event)
        self._channel_ids: dict[str, int] = {}
        self._user_ids: dict[str, int] = {}
        self._file_ids: dict[str, int] = {}
        self._recipients: dict[str, int] = {}
        self._dirty = False
        self._ptt_on = False
        self._active_server: Server | None = None
        self._last_channel_path = ""
        self._reconnecting = False
        self._downloads: dict[str, object] = {}  # lokaler Pfad → Ziel-URI
        self._ready = False

        self.tabs = toga.OptionContainer(
            content=[
                ("Verbindung", self._scroll(self._build_connection())),
                ("Kanäle", self._scroll(self._build_channels())),
                ("Chat", self._build_chat()),
                ("Audio", self._scroll(self._build_audio())),
                ("Mehr", self._build_more()),
            ],
            style=Pack(flex=1),
        )
        self.main_window = toga.MainWindow(title=self.formal_name)
        self.main_window.content = self.tabs
        self.main_window.show()

        for label in (self.status, self.channel_status, self.user_status, self.chat_last,
                      self.audio_status, self.file_status, self.import_status):
            android.set_live_region(label)
        self._refresh_server_choice(select=self.settings.get("last_server"))
        last = self.settings.get("last_form")
        if isinstance(last, dict) and self.server_choice.value == NEW_SERVER:
            self._fill_form(Server(**{k: v for k, v in last.items()
                                      if k in Server.__dataclass_fields__}))
        self._set_connected_ui(False)
        self._ready = True
        self._apply_audio_settings()
        self._loop_ticks = 0

    async def on_running(self) -> None:
        """Läuft, sobald die echte Ereignisschleife aktiv ist."""
        self._loop = asyncio.get_running_loop()
        self._install_keys()
        self._start_sync_if_enabled()
        link = android.incoming_link()
        if link:
            self._import_text(link)
        self._maybe_autoconnect()
        if self.settings.get("auto_update", True):
            self._up_check()
        await self._pump_loop()

    @staticmethod
    def _scroll(box: toga.Box) -> toga.ScrollContainer:
        return toga.ScrollContainer(content=box, horizontal=False)

    def _build_connection(self) -> toga.Box:
        self.server_choice = toga.Selection(on_change=self._on_server_chosen, style=Pack(flex=1))
        android.set_description(self.server_choice, "Gespeicherter Server")
        self.f_name = toga.TextInput(placeholder="Name (optional)")
        self.f_host = toga.TextInput(placeholder="Serveradresse")
        self.f_tcp = toga.TextInput(value="10333", placeholder="TCP-Port")
        self.f_udp = toga.TextInput(value="10333", placeholder="UDP-Port")
        self.f_nick = toga.TextInput(placeholder="Nickname")
        self.f_user = toga.TextInput(placeholder="Benutzername")
        self.f_pass = toga.PasswordInput(placeholder="Passwort")
        self.f_encrypted = toga.Switch("Verschlüsselt")
        self.f_channel = toga.TextInput(placeholder="Kanal nach Anmeldung betreten (Pfad, optional)")
        self.f_channel_join_pw = toga.PasswordInput(placeholder="Kanalpasswort (optional)")
        self.f_favorite = toga.Switch("Als Favorit oben in der Liste")
        self.sw_autoconnect = toga.Switch("Beim Start automatisch mit dem letzten Server verbinden",
                                          value=self.settings.get("auto_connect", False),
                                          on_change=self._on_autoconnect_setting)
        self.f_import = toga.TextInput(placeholder="tt://-Link oder Beitrittscode", style=Pack(flex=1))
        android.set_description(self.f_import, "tt-Link oder Beitrittscode")
        self.import_status = toga.Label("", style=Pack(margin_top=4))
        self.sw_reconnect = toga.Switch("Automatisch neu verbinden",
                                        value=self.settings.get("auto_reconnect", True),
                                        on_change=self._on_reconnect_setting)
        self.btn_connect = toga.Button("Verbinden", on_press=self._on_connect, style=Pack(flex=1))
        self.btn_disconnect = toga.Button("Trennen", on_press=self._on_disconnect, style=Pack(flex=1))
        self.btn_save = toga.Button("Server speichern", on_press=self._on_save, style=Pack(flex=1))
        self.btn_delete = toga.Button("Server löschen", on_press=self._on_delete, style=Pack(flex=1))
        self.status = toga.Label("Nicht verbunden", style=Pack(margin_top=8))
        self.server_info = toga.Label("", style=Pack(margin_top=4))

        self.f_new_nick = toga.TextInput(placeholder="Neuer Nickname", style=Pack(flex=1))
        android.set_description(self.f_new_nick, "Neuer Nickname")
        self.btn_nick = toga.Button("Nickname ändern", on_press=self._on_change_nick)
        self.sw_away = toga.Switch("Abwesend")
        self.f_status_msg = toga.TextInput(placeholder="Statusnachricht", style=Pack(flex=1))
        android.set_description(self.f_status_msg, "Statusnachricht")
        self.btn_status = toga.Button("Status setzen", on_press=self._on_change_status)
        self.status_template = toga.Selection(items=self.settings.get("status_templates", []) or ["Keine Vorlagen"],
                                              style=Pack(flex=1))
        android.set_description(self.status_template, "Statusvorlage")

        fields = []
        for caption, widget in (("Name", self.f_name), ("Server", self.f_host),
                                ("TCP-Port", self.f_tcp), ("UDP-Port", self.f_udp),
                                ("Nickname", self.f_nick), ("Benutzername", self.f_user),
                                ("Passwort", self.f_pass), ("Startkanal", self.f_channel),
                                ("Kanalpasswort", self.f_channel_join_pw)):
            widget.style.update(flex=1)
            android.set_description(widget, caption)
            fields.append(_row(toga.Label(caption, style=Pack(width=120)), widget))
        return _column(
            _row(self.server_choice),
            *fields,
            _row(self.f_encrypted),
            _row(self.f_favorite),
            _row(self.sw_reconnect),
            _row(self.sw_autoconnect),
            _row(self.btn_connect, self.btn_disconnect),
            _row(self.btn_save, self.btn_delete),
            self.status,
            self.server_info,
            _heading("Server importieren"),
            _row(self.f_import),
            _row(toga.Button("Importieren", on_press=self._on_import, style=Pack(flex=1)),
                 toga.Button("Aus Zwischenablage", on_press=self._on_import_clipboard,
                             style=Pack(flex=1))),
            _row(toga.Button(".tt-Datei öffnen", on_press=self._on_import_file, style=Pack(flex=1)),
                 toga.Button("Link teilen", on_press=self._on_share_link, style=Pack(flex=1))),
            self.import_status,
            _heading("Mein Status"),
            _row(self.f_new_nick),
            _row(self.btn_nick),
            _row(self.sw_away),
            _row(self.f_status_msg),
            _row(self.btn_status),
            _row(self.status_template),
            _row(toga.Button("Vorlage übernehmen", on_press=self._on_template_use, style=Pack(flex=1)),
                 toga.Button("Text als Vorlage merken", on_press=self._on_template_save,
                             style=Pack(flex=1))),
        )

    def _build_channels(self) -> toga.Box:
        self.channel_choice = toga.Selection(on_change=self._on_channel_chosen, style=Pack(flex=1))
        android.set_description(self.channel_choice, "Kanal auswählen")
        self.f_channel_pw = toga.PasswordInput(placeholder="Kanalpasswort (falls nötig)",
                                               style=Pack(flex=1))
        android.set_description(self.f_channel_pw, "Kanalpasswort")
        self.btn_join = toga.Button("Kanal betreten", on_press=self._on_join, style=Pack(flex=1))
        self.btn_leave = toga.Button("Kanal verlassen", on_press=self._on_leave, style=Pack(flex=1))
        self.channel_topic = toga.Label("", style=Pack(margin_top=4))
        self.channel_status = toga.Label("Nicht verbunden", style=Pack(margin_top=8))
        self.user_list = toga.MultilineTextInput(readonly=True, style=Pack(height=260, margin_top=8))
        android.set_description(self.user_list, "Benutzer im aktuellen Kanal")

        self.f_new_channel = toga.TextInput(placeholder="Name des neuen Kanals", style=Pack(flex=1))
        android.set_description(self.f_new_channel, "Name des neuen Kanals")
        self.f_new_topic = toga.TextInput(placeholder="Thema (optional)", style=Pack(flex=1))
        android.set_description(self.f_new_topic, "Thema des neuen Kanals")
        self.f_new_pw = toga.PasswordInput(placeholder="Passwort (optional)", style=Pack(flex=1))
        android.set_description(self.f_new_pw, "Passwort des neuen Kanals")
        self.sw_permanent = toga.Switch("Dauerhaft (nur mit Rechten)")
        self.btn_create = toga.Button("Unterkanal anlegen", on_press=self._on_create_channel,
                                      style=Pack(flex=1))
        self.btn_remove_channel = toga.Button("Ausgewählten Kanal löschen",
                                              on_press=self._on_remove_channel, style=Pack(flex=1))
        self.f_topic = toga.TextInput(placeholder="Neues Thema für den eigenen Kanal",
                                      style=Pack(flex=1))
        android.set_description(self.f_topic, "Neues Kanalthema")
        self.btn_topic = toga.Button("Thema ändern", on_press=self._on_change_topic, style=Pack(flex=1))

        self.file_choice = toga.Selection(style=Pack(flex=1))
        android.set_description(self.file_choice, "Datei im Kanal")
        self.btn_download = toga.Button("Herunterladen", on_press=self._on_download, style=Pack(flex=1))
        self.btn_upload = toga.Button("Hochladen", on_press=self._on_upload, style=Pack(flex=1))
        self.btn_delete_file = toga.Button("Datei löschen", on_press=self._on_delete_file,
                                           style=Pack(flex=1))
        self.file_status = toga.Label("", style=Pack(margin_top=4))

        return _column(
            _row(self.channel_choice),
            _row(self.f_channel_pw),
            _row(self.btn_join, self.btn_leave),
            self.channel_status,
            self.channel_topic,
            toga.Label("Benutzer im Kanal:", style=Pack(margin_top=8)),
            self.user_list,
            _heading("Dateien im eigenen Kanal"),
            _row(self.file_choice),
            _row(self.btn_download, self.btn_upload),
            _row(self.btn_delete_file),
            self.file_status,
            _heading("Kanal anlegen"),
            toga.Label("Wird unter dem oben ausgewählten Kanal angelegt."),
            _row(self.f_new_channel),
            _row(self.f_new_topic),
            _row(self.f_new_pw),
            _row(self.sw_permanent),
            _row(self.btn_create),
            _row(self.btn_remove_channel),
            _heading("Kanalthema"),
            _row(self.f_topic),
            _row(self.btn_topic),
        )

    def _build_users(self) -> toga.Box:
        self.user_choice = toga.Selection(on_change=self._on_user_chosen, style=Pack(flex=1))
        android.set_description(self.user_choice, "Benutzer auswählen")
        self.user_details = toga.MultilineTextInput(readonly=True, style=Pack(height=200))
        android.set_description(self.user_details, "Details zum Benutzer")
        self.btn_pm = toga.Button("Private Nachricht", on_press=self._on_private_message,
                                  style=Pack(flex=1))
        self.sw_user_mute = toga.Switch("Diesen Benutzer stummschalten", on_change=self._on_user_mute)
        self.sl_user_volume = toga.Slider(min=0, max=100, value=50, on_release=self._on_user_volume,
                                          style=Pack(flex=1))
        android.set_description(self.sl_user_volume, "Lautstärke dieses Benutzers")
        self.btn_move = toga.Button("In meinen Kanal holen", on_press=self._on_move_user,
                                    style=Pack(flex=1))
        self.btn_kick_channel = toga.Button("Aus dem Kanal werfen", on_press=self._on_kick_channel,
                                            style=Pack(flex=1))
        self.btn_kick_server = toga.Button("Vom Server werfen", on_press=self._on_kick_server,
                                           style=Pack(flex=1))
        self.btn_ban = toga.Button("Bannen", on_press=self._on_ban, style=Pack(flex=1))
        self.sw_sub_voice = toga.Switch("Sprache dieses Benutzers empfangen", value=True,
                                        on_change=lambda w: self._on_subscription(
                                            w, Subscription.SUBSCRIBE_VOICE))
        self.sw_sub_msg = toga.Switch("Private Nachrichten dieses Benutzers empfangen", value=True,
                                      on_change=lambda w: self._on_subscription(
                                          w, Subscription.SUBSCRIBE_USER_MSG))
        self.sw_sub_media = toga.Switch("Mediendateien dieses Benutzers empfangen", value=True,
                                        on_change=lambda w: self._on_subscription(
                                            w, Subscription.SUBSCRIBE_MEDIAFILE))
        self.sw_fav_user = toga.Switch("Benutzer beobachten (Nutzerwatcher)",
                                       on_change=self._on_fav_user)
        self.btn_op_user = toga.Button("Als Kanaloperator umschalten", on_press=self._on_toggle_op,
                                       style=Pack(flex=1))
        self.user_status = toga.Label("", style=Pack(margin_top=8))
        self.f_broadcast = toga.TextInput(placeholder="Rundruf an alle Benutzer", style=Pack(flex=1))
        android.set_description(self.f_broadcast, "Rundruf an alle Benutzer")
        self.btn_broadcast = toga.Button("Rundruf senden", on_press=self._on_broadcast,
                                         style=Pack(flex=1))
        return _column(
            _row(self.user_choice),
            self.user_details,
            _row(self.btn_pm),
            _row(self.sw_user_mute),
            toga.Label("Lautstärke dieses Benutzers"),
            _row(self.sl_user_volume),
            _row(self.sw_fav_user),
            _heading("Abonnements"),
            _row(self.sw_sub_voice),
            _row(self.sw_sub_msg),
            _row(self.sw_sub_media),
            _heading("Moderation (je nach Rechten)"),
            _row(self.btn_op_user),
            _row(self.btn_move),
            _row(self.btn_kick_channel),
            _row(self.btn_kick_server, self.btn_ban),
            self.user_status,
            _heading("Rundruf"),
            _row(self.f_broadcast),
            _row(self.btn_broadcast),
        )

    def _build_chat(self) -> toga.Box:
        self.recipient_choice = toga.Selection(style=Pack(flex=1))
        android.set_description(self.recipient_choice, "Empfänger")
        self.chat_log = toga.MultilineTextInput(readonly=True, style=Pack(flex=1))
        android.set_description(self.chat_log, "Chatverlauf")
        self.chat_input = toga.TextInput(placeholder="Nachricht", on_confirm=self._on_send,
                                         style=Pack(flex=1))
        android.set_description(self.chat_input, "Nachricht eingeben")
        self.btn_send = toga.Button("Senden", on_press=self._on_send)
        self.chat_last = toga.Label("", style=Pack(margin_top=4))
        return toga.Box(
            children=[_row(self.recipient_choice), self.chat_log, self.chat_last,
                      _row(self.chat_input, self.btn_send)],
            style=Pack(direction=COLUMN, margin=10, flex=1),
        )

    def _build_audio(self) -> toga.Box:
        s = self.settings
        self.btn_ptt = toga.Button("Sprechen ein", on_press=self._on_ptt, style=Pack(flex=1))
        self.sw_vox = toga.Switch("Sprachaktivierung", on_change=self._on_vox)
        self.sl_vox = toga.Slider(min=0, max=100, value=s.get("vox_level", 10),
                                  on_release=self._on_vox_level)
        android.set_description(self.sl_vox, "Schwelle der Sprachaktivierung")
        self.sw_mute = toga.Switch("Alle stummschalten", on_change=self._on_mute)
        self.sl_volume = toga.Slider(min=0, max=100, value=s.get("volume", 50),
                                     on_release=self._on_volume)
        android.set_description(self.sl_volume, "Lautstärke")
        self.sl_gain = toga.Slider(min=0, max=100, value=s.get("gain", 50), on_release=self._on_gain)
        android.set_description(self.sl_gain, "Mikrofonverstärkung")
        self.audio_status = toga.Label("Mikrofon aus", style=Pack(margin_top=8))
        for slider in (self.sl_vox, self.sl_volume, self.sl_gain):
            slider.style.update(flex=1)
        return _column(
            _row(self.btn_ptt),
            _row(self.sw_vox),
            toga.Label("Schwelle der Sprachaktivierung"),
            _row(self.sl_vox),
            _row(self.sw_mute),
            toga.Label("Lautstärke"),
            _row(self.sl_volume),
            toga.Label("Mikrofonverstärkung"),
            _row(self.sl_gain),
            self.audio_status,
        )

    # ------------------------------------------------------------------
    # Einstellungen
    # ------------------------------------------------------------------

    def _load_settings(self) -> dict:
        try:
            return json.loads(self._settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_setting(self, key: str, value) -> None:
        self.settings[key] = value
        try:
            self._settings_path.parent.mkdir(parents=True, exist_ok=True)
            self._settings_path.write_text(json.dumps(self.settings), encoding="utf-8")
        except OSError:
            pass

    def _apply_audio_settings(self) -> None:
        self.client.set_output_volume_percent(float(self.sl_volume.value))
        self.client.set_input_gain_percent(float(self.sl_gain.value))
        self.client.set_voice_activation_level(int(self.sl_vox.value))

    # ------------------------------------------------------------------
    # SDK-Ereignisse
    # ------------------------------------------------------------------

    async def _pump_loop(self) -> None:
        while True:
            try:
                self.client.pump()
                self._loop_ticks += 1
                if self._loop_ticks % 400 == 0:
                    self._check_mute_schedule()
                if self._dirty:
                    self._dirty = False
                    self._refresh_lists()
            except Exception as exc:
                self._log(f"Fehler: {exc}")
            await asyncio.sleep(PUMP_INTERVAL)

    def _on_tt_event(self, name: str, **data) -> None:
        handler = getattr(self, f"_ev_{name}", None)
        if handler is not None:
            handler(**data)
        elif name in ("channels_changed", "users_changed", "user_state", "files_changed"):
            self._dirty = True

    def _ev_connected(self) -> None:
        self._set_status("Verbunden, melde an …")

    def _ev_logged_in(self) -> None:
        self._reconnecting = False
        name = self.client.server_name or (self._active_server.label if self._active_server else "")
        self._set_status(f"Angemeldet bei {name}" if name else "Angemeldet", announce=True)
        info = [f"Server: {name}"] if name else []
        if self.client.server_version:
            info.append(f"Version {self.client.server_version}")
        if self.client.is_admin:
            info.append("Du bist Administrator")
        self.server_info.text = ", ".join(info)
        if self.client.motd:
            self._log(f"Willkommensnachricht: {self.client.motd}")
        self._set_connected_ui(True)
        if not self.client.sound_input_ok:
            self.audio_status.text = "Mikrofon noch nicht bereit – wird beim Sprechen geöffnet"
        self._apply_audio_settings()
        self.autoreply.reset()
        self.talk.reset()
        self._record_event("connect", f"Verbunden mit {name}")
        self._say("connected", f"Angemeldet bei {name}" if name else "Angemeldet")
        if self.settings.get("keep_alive", True):
            android.keep_alive(True)
        android.request_notification_permission(self)
        self._apply_effects()
        if self.settings.get("spatial"):
            self.client.enable_3d(True)
        self._load_chat_history()

    def _ev_synced(self) -> None:
        self._join_after_login()
        self._dirty = True

    def _join_after_login(self) -> None:
        server = self._active_server
        if server is not None and server.channel and not self._reconnecting_join_done():
            cid = self.client.channel_id_for_path(server.channel)
            if cid:
                self.client.join_channel(cid, server.channel_password)
                return
        if self.client.my_channel_id > 0:
            return  # Server hat uns bereits in einen Startkanal gesetzt
        target = 0
        if self._last_channel_path:
            for c in self.client.channels.values():
                if self.client.channel_path(c.id) == self._last_channel_path:
                    target = c.id
                    break
        self.client.join_channel(target or self.client.root_channel_id or self._root_channel_id())

    def _reconnecting_join_done(self) -> bool:
        """Beim Wiederverbinden zählt der zuletzt besuchte Kanal mehr als der Startkanal."""
        return bool(self._last_channel_path)

    def _ev_connect_failed(self, message: str = "") -> None:
        if self._reconnecting:
            self._set_status(f"Neuer Verbindungsversuch fehlgeschlagen: {message}")
            self._loop.create_task(self._reconnect_later())
            return
        self._set_status(f"Verbindung fehlgeschlagen: {message}", announce=True)
        self._set_connected_ui(False)

    def _ev_login_failed(self, message: str = "") -> None:
        self._reconnecting = False
        self._set_status(f"Anmeldung abgelehnt: {message}", announce=True)
        self._set_connected_ui(False)

    def _ev_connection_lost(self) -> None:
        android.keep_alive(False)
        self._record_event("disconnect", "Verbindung verloren")
        self._say("disconnected", "Verbindung verloren")
        self._set_connected_ui(False)
        if self.sw_reconnect.value and self._active_server is not None:
            self._reconnecting = True
            self._set_status(f"Verbindung verloren – neuer Versuch in {RECONNECT_DELAY} Sekunden",
                             announce=True)
            self._loop.create_task(self._reconnect_later())
        else:
            self._set_status("Verbindung zum Server verloren", announce=True)

    async def _reconnect_later(self) -> None:
        await asyncio.sleep(RECONNECT_DELAY)
        if self._reconnecting and self._active_server is not None and not self.client.logged_in:
            self._start_connect(self._active_server, reconnect=True)

    def _ev_kicked(self) -> None:
        self._record_event("kicked", "Vom Server geworfen")
        android.keep_alive(False)
        self._reconnecting = False
        self._active_server = None
        self._set_status("Vom Server geworfen", announce=True)
        self._set_connected_ui(False)

    def _ev_kicked_from_channel(self) -> None:
        android.announce("Du wurdest aus dem Kanal geworfen")
        self._dirty = True

    def _ev_disconnected(self) -> None:
        android.keep_alive(False)
        self._record_event("disconnect", "Getrennt")
        self._set_status("Getrennt", announce=True)
        self._set_connected_ui(False)

    def _ev_joined_channel(self, channel_id: int) -> None:
        self._last_channel_path = self.client.channel_path(channel_id)
        label = self._channel_label(channel_id)
        channel = self.client.channels.get(channel_id)
        msg = f"Kanal betreten: {label}"
        if channel and channel.topic:
            msg += f". Thema: {channel.topic}"
        note = self.notes.get(self._server_key(), self._last_channel_path)
        if note:
            msg += f". Notiz: {note}"
        self._say("channel_join", msg, channel=label)
        self._record_event("channel_join", f"Kanal betreten: {label}", channel=label)
        for u in self.client.users_in_channel(channel_id):
            if u.id != self.client.my_user_id:
                self._apply_stereo_prefs(u)
        if self.settings.get("auto_record") and not self.client.recording:
            self._start_recording()
        self._dirty = True

    def _ev_join_failed(self, message: str = "") -> None:
        msg = f"Kanal betreten fehlgeschlagen: {message}"
        self.channel_status.text = msg
        android.announce(msg)

    def _ev_user_joined_my_channel(self, user) -> None:
        self._say("user_join", f"{user.display_name} ist gekommen", user=user.display_name,
                  channel=self._channel_label(user.channel_id))
        self._record_event("user_login", f"{user.display_name} betritt den Kanal",
                           user=user.display_name, channel=self._channel_label(user.channel_id))
        self._apply_stereo_prefs(user)
        self._dirty = True

    def _ev_user_left_my_channel(self, user) -> None:
        self.talk.stop(user.id, time.time())
        self._say("user_leave", f"{user.display_name} ist gegangen", user=user.display_name)
        self._dirty = True

    def _ev_user_logged_in(self, user) -> None:
        self._log(f"{user.display_name} hat sich angemeldet")
        self._record_event("user_login", f"{user.display_name} angemeldet", user=user.display_name)
        if core.watched(self.settings.get("watch_names", []), user.nickname, user.username):
            self._say("user_login", f"Beobachteter Benutzer {user.display_name} ist online",
                      user=user.display_name, background_title="Nutzerwatcher")
        else:
            self._say("user_login", f"{user.display_name} hat sich angemeldet", user=user.display_name)
        self._dirty = True

    def _ev_user_logged_out(self, user) -> None:
        self._log(f"{user.display_name} hat sich abgemeldet")
        self._record_event("user_logout", f"{user.display_name} abgemeldet", user=user.display_name)
        if core.watched(self.settings.get("watch_names", []), user.nickname, user.username):
            self._say("user_logout", f"Beobachteter Benutzer {user.display_name} ist offline",
                      user=user.display_name, background_title="Nutzerwatcher")
        else:
            self._say("user_logout", f"{user.display_name} hat sich abgemeldet", user=user.display_name)
        self._dirty = True

    def _ev_user_state(self, user) -> None:
        self.talk.update(user.id, user.display_name, user.talking, time.time())
        self._dirty = True

    def _ev_text_message(self, kind: str, sender: str, sender_id: int, text: str, own: bool) -> None:
        if kind == "private":
            line = f"Privat {'an' if own else 'von'} {sender}: {text}"
        elif kind == "broadcast":
            line = f"Rundruf von {sender}: {text}"
        else:
            line = f"{sender}: {text}"
        self._log(line)
        key = self._server_key()
        if self.settings.get("save_history", True):
            if kind == "private":
                self.chat_history.append(key, line, "private", partner=sender)
            else:
                self.chat_history.append(key, line, kind)
        if own:
            return
        self.chat_last.text = line
        event = {"private": "private_msg", "broadcast": "broadcast"}.get(kind, "chat_message")
        self._say(event, line, user=sender, message=text,
                  background_title=("Private Nachricht" if kind == "private" else ""))
        if kind == "private":
            self._last_private_sender = sender_id
            me = self.client.users.get(self.client.my_user_id)
            away = bool(me and me.away)
            if self.autoreply.should_reply(sender_id, bool(self.settings.get("auto_reply_enabled")), away):
                self.client.send_private_message(
                    sender_id, self.settings.get("auto_reply_message", "Ich bin gerade nicht erreichbar."))

    def _ev_command_ok(self, message: str) -> None:
        self.user_status.text = f"{message}: erledigt"

    def _ev_command_error(self, message: str = "") -> None:
        self.user_status.text = message
        self._log(f"Fehler: {message}")
        android.announce(message)

    def _ev_transfer_progress(self, transfer) -> None:
        if transfer.size > 0:
            pct = int(100 * transfer.transferred / transfer.size)
            direction = "Herunterladen" if transfer.inbound else "Hochladen"
            self.file_status.text = f"{direction} {transfer.name}: {pct} %"

    def _ev_transfer_finished(self, transfer) -> None:
        target = self._downloads.pop(transfer.local_path, None)
        if transfer.inbound and target is not None:
            self._copy_in_background(lambda: android.copy_file_to_uri(transfer.local_path, target),
                                     f"Gespeichert: {transfer.name}")
        elif transfer.inbound:
            self._file_done(f"Heruntergeladen: {transfer.name}")
        else:
            self._file_done(f"Hochgeladen: {transfer.name}")

    def _ev_transfer_failed(self, transfer) -> None:
        self._downloads.pop(transfer.local_path, None)
        self._file_done(f"Übertragung fehlgeschlagen: {transfer.name}")

    def _ev_log(self, text: str = "") -> None:
        self._log(text)

    # ------------------------------------------------------------------
    # Anzeige
    # ------------------------------------------------------------------

    def _set_status(self, text: str, announce: bool = False) -> None:
        self.status.text = text
        if announce:
            android.announce(text)

    def _set_connected_ui(self, connected: bool) -> None:
        self.btn_connect.enabled = not connected
        self.btn_disconnect.enabled = connected or self._reconnecting
        for w in (self.btn_join, self.btn_leave, self.btn_send, self.chat_input, self.btn_ptt,
                  self.btn_nick, self.btn_status, self.btn_create, self.btn_remove_channel,
                  self.btn_topic, self.btn_download, self.btn_upload, self.btn_delete_file,
                  self.btn_pm, self.btn_move, self.btn_kick_channel, self.btn_kick_server,
                  self.btn_ban, self.btn_broadcast, self.sw_vox):
            w.enabled = connected
        if connected:
            can_broadcast = self.client.has_right(UserRight.USERRIGHT_TEXTMESSAGE_BROADCAST)
            self.btn_broadcast.enabled = can_broadcast
            self.f_broadcast.enabled = can_broadcast
            self.btn_kick_server.enabled = self.client.has_right(UserRight.USERRIGHT_KICK_USERS)
            self.btn_ban.enabled = self.client.has_right(UserRight.USERRIGHT_BAN_USERS)
            self.btn_move.enabled = self.client.has_right(UserRight.USERRIGHT_MOVE_USERS)
            self._refresh_lists()
        else:
            if self._ptt_on:
                self._ptt_on = False
                self.btn_ptt.text = "Sprechen ein"
                self.audio_status.text = "Mikrofon aus"
            self.sw_vox.value = False
            self._channel_ids = {}
            self._user_ids = {}
            self._file_ids = {}
            self._recipients = {}
            for sel in (self.channel_choice, self.user_choice, self.file_choice,
                        self.recipient_choice):
                sel._tt_labels = []
                sel.items = []
            self.channel_status.text = "Nicht verbunden"
            self.channel_topic.text = ""
            self.user_list.value = ""
            self.user_details.value = ""
            self.server_info.text = ""

    def _log(self, line: str) -> None:
        stamp = datetime.now().strftime("%H:%M")
        current = self.chat_log.value or ""
        lines = (current + f"{stamp} {line}\n").splitlines(keepends=True)[-300:]
        self.chat_log.value = "".join(lines)
        self.chat_log.scroll_to_bottom()

    def _root_channel_id(self) -> int:
        roots = [c.id for c in self.client.channels.values() if c.parent_id == 0]
        return roots[0] if roots else 1

    def _channel_label(self, channel_id: int) -> str:
        path = self.client.channel_path(channel_id).strip("/")
        return path or ROOT_LABEL

    @staticmethod
    def _set_items(selection: toga.Selection, mapping: dict, keep_value=None) -> None:
        """Einträge nur bei Änderung setzen und die bisherige Auswahl erhalten."""
        labels = list(mapping)
        if getattr(selection, "_tt_labels", None) == labels:
            return
        previous = selection.value
        selection._tt_labels = labels
        selection.items = labels
        if previous in mapping:
            selection.value = previous
        elif keep_value is not None:
            for label, val in mapping.items():
                if val == keep_value:
                    selection.value = label
                    break

    def _refresh_lists(self) -> None:
        if not self.client.logged_in:
            return
        self._refresh_channels()
        self._refresh_users()
        self._refresh_files()
        self._refresh_recipients()

    def _refresh_channels(self) -> None:
        labels: dict[str, int] = {}
        entries = []
        for c in self.client.channels.values():
            count = len(self.client.users_in_channel(c.id))
            label = self._channel_label(c.id)
            label += f" ({count})" if count else ""
            label += ", Passwort" if c.password else ""
            entries.append((label, c.id))
        entries.sort(key=lambda e: (not e[0].startswith(ROOT_LABEL), e[0].lower()))
        for label, cid in entries:
            _unique(labels, label, cid)
        prev = self._channel_ids.get(self.channel_choice.value or "")
        self._channel_ids = labels
        self._set_items(self.channel_choice, labels, keep_value=prev or self.client.my_channel_id)

        my_id = self.client.my_channel_id
        if my_id > 0:
            self.channel_status.text = f"Im Kanal: {self._channel_label(my_id)}"
            channel = self.client.channels.get(my_id)
            self.channel_topic.text = f"Thema: {channel.topic}" if channel and channel.topic else ""
            lines = []
            for u in self.client.users_in_channel(my_id):
                extra = []
                if u.talking:
                    extra.append("spricht")
                if u.away:
                    extra.append("abwesend")
                if u.id == self.client.my_user_id:
                    extra.append("du")
                if u.status_msg:
                    extra.append(u.status_msg)
                lines.append(u.display_name + (f" ({', '.join(extra)})" if extra else ""))
            text = "\n".join(lines) or "Niemand"
            if self.user_list.value != text:
                self.user_list.value = text
        else:
            self.channel_status.text = "In keinem Kanal"
            self.channel_topic.text = ""
            self.user_list.value = ""

    def _refresh_users(self) -> None:
        labels: dict[str, int] = {}
        users = sorted(self.client.users.values(), key=lambda u: u.display_name.lower())
        for u in users:
            if u.id == self.client.my_user_id:
                continue
            where = self._channel_label(u.channel_id) if u.channel_id > 0 else "in keinem Kanal"
            _unique(labels, f"{u.display_name}, {where}", u.id)
        if not labels:
            labels = {NO_USER: 0}
        prev = self._user_ids.get(self.user_choice.value or "")
        self._user_ids = labels
        self._set_items(self.user_choice, labels, keep_value=prev)
        self._show_user_details()

    def _refresh_files(self) -> None:
        labels: dict[str, int] = {}
        for f in self.client.files_in_channel(self.client.my_channel_id):
            _unique(labels, f"{f.name}, {format_size(f.size)}", f.id)
        if not labels:
            labels = {NO_FILE: 0}
        prev = self._file_ids.get(self.file_choice.value or "")
        self._file_ids = labels
        self._set_items(self.file_choice, labels, keep_value=prev)

    def _refresh_recipients(self) -> None:
        labels: dict[str, int] = {TO_CHANNEL: 0}
        if self.client.has_right(UserRight.USERRIGHT_TEXTMESSAGE_BROADCAST):
            labels[TO_BROADCAST] = -1
        for u in sorted(self.client.users.values(), key=lambda u: u.display_name.lower()):
            if u.id != self.client.my_user_id:
                _unique(labels, f"Privat an {u.display_name}", u.id)
        prev = self._recipients.get(self.recipient_choice.value or "")
        self._recipients = labels
        self._set_items(self.recipient_choice, labels, keep_value=prev)

    def _selected_user(self):
        uid = self._user_ids.get(self.user_choice.value or "", 0)
        return self.client.users.get(uid) if uid else None

    def _show_user_details(self) -> None:
        u = self._selected_user()
        if u is None:
            self.user_details.value = ""
            return
        lines = [f"Nickname: {u.display_name}"]
        if u.username:
            lines.append(f"Benutzername: {u.username}")
        lines.append("Kanal: " + (self._channel_label(u.channel_id) if u.channel_id > 0
                                  else "keiner"))
        lines.append("Status: " + ("abwesend" if u.away else "online")
                     + (f", {u.status_msg}" if u.status_msg else ""))
        if u.talking:
            lines.append("Spricht gerade")
        if u.is_admin:
            lines.append("Administrator")
        if u.client_name:
            lines.append(f"Client: {u.client_name}")
        if u.ip_address:
            lines.append(f"IP-Adresse: {u.ip_address}")
        text = "\n".join(lines)
        if self.user_details.value != text:
            self.user_details.value = text

    # ------------------------------------------------------------------
    # Server
    # ------------------------------------------------------------------

    def _refresh_server_choice(self, select: str | None = None) -> None:
        labels = [NEW_SERVER] + [s.label for s in self.servers.sorted()]
        self.server_choice.items = labels
        self.server_choice.value = select if select in labels else NEW_SERVER

    def _on_server_chosen(self, widget) -> None:
        server = self.servers.find(widget.value or "")
        if server is not None:
            self._fill_form(server)

    def _fill_form(self, server: Server) -> None:
        self.f_name.value = server.name
        self.f_host.value = server.host
        self.f_tcp.value = str(server.tcp_port)
        self.f_udp.value = str(server.udp_port)
        self.f_nick.value = server.nickname
        self.f_user.value = server.username
        self.f_pass.value = server.password
        self.f_encrypted.value = server.encrypted
        self.f_channel.value = server.channel
        self.f_channel_join_pw.value = server.channel_password
        self.f_favorite.value = server.favorite

    def _server_from_form(self) -> Server | None:
        host = (self.f_host.value or "").strip()
        if not host:
            self._set_status("Bitte eine Serveradresse eingeben", announce=True)
            return None
        try:
            tcp = int((self.f_tcp.value or "10333").strip())
            udp = int((self.f_udp.value or str(tcp)).strip())
        except ValueError:
            self._set_status("Die Ports müssen Zahlen sein", announce=True)
            return None
        return Server(
            name=(self.f_name.value or "").strip(), host=host, tcp_port=tcp, udp_port=udp,
            nickname=(self.f_nick.value or "").strip(),
            username=(self.f_user.value or "").strip(),
            password=self.f_pass.value or "",
            encrypted=bool(self.f_encrypted.value),
            channel=(self.f_channel.value or "").strip(),
            channel_password=self.f_channel_join_pw.value or "",
            favorite=bool(self.f_favorite.value),
            join_code=getattr(self, "_form_join_code", ""),
        )

    def _on_save(self, widget) -> None:
        server = self._server_from_form()
        if server is None:
            return
        self.servers.put(server)
        self._refresh_server_choice(select=server.label)
        self._set_status(f"Gespeichert: {server.label}", announce=True)

    def _on_delete(self, widget) -> None:
        label = self.server_choice.value
        if not label or label == NEW_SERVER:
            self._set_status("Kein gespeicherter Server ausgewählt", announce=True)
            return
        self.servers.remove(label)
        self._refresh_server_choice()
        self._set_status(f"Gelöscht: {label}", announce=True)

    def _on_reconnect_setting(self, widget) -> None:
        if self._ready:
            self._save_setting("auto_reconnect", bool(widget.value))

    # ------------------------------------------------------------------
    # Verbindung und Status
    # ------------------------------------------------------------------

    def _on_connect(self, widget) -> None:
        server = self._server_from_form()
        if server is None:
            return
        self._last_channel_path = ""
        self._reconnecting = False
        if self.server_choice.value and self.server_choice.value != NEW_SERVER:
            self._save_setting("last_server", self.server_choice.value)
        self._save_setting("last_form", dataclasses.asdict(server))
        android.request_microphone_permission(self)
        self._start_connect(server)

    def _start_connect(self, server: Server, reconnect: bool = False) -> None:
        self._active_server = server
        nick = server.nickname or "Android-Nutzer"
        ok = self.client.connect(server.host, server.tcp_port, server.udp_port, nick,
                                 server.username, server.password, "TeamTalk VO Android",
                                 server.encrypted)
        if ok:
            prefix = "Verbinde erneut" if reconnect else "Verbinde"
            self._set_status(f"{prefix} mit {server.host} …", announce=not reconnect)
            self.btn_connect.enabled = False
            self.btn_disconnect.enabled = True
        else:
            self._set_status("Verbindung konnte nicht gestartet werden", announce=True)

    def _on_disconnect(self, widget) -> None:
        self._reconnecting = False
        self._active_server = None
        self.client.disconnect()
        self._set_status("Getrennt", announce=True)
        self._set_connected_ui(False)

    def _on_change_nick(self, widget) -> None:
        nick = (self.f_new_nick.value or "").strip()
        if nick and self.client.change_nickname(nick):
            self.f_new_nick.value = ""
            android.announce(f"Nickname wird geändert in {nick}")

    def _on_template_use(self, widget) -> None:
        text = self.status_template.value or ""
        if text and text != "Keine Vorlagen":
            self.f_status_msg.value = text

    def _on_template_save(self, widget) -> None:
        text = (self.f_status_msg.value or "").strip()
        templates = [t for t in self.settings.get("status_templates", []) if t != text]
        if text:
            templates.append(text)
            self._save_setting("status_templates", templates)
            self.status_template.items = templates
            android.announce("Vorlage gemerkt")

    def _on_change_status(self, widget) -> None:
        mode = STATUS_AWAY if self.sw_away.value else STATUS_ONLINE
        if self.client.change_status(mode, (self.f_status_msg.value or "").strip()):
            android.announce("Status wird gesetzt")

    # ------------------------------------------------------------------
    # Import: tt://-Link, .tt-Datei, Beitrittscode
    # ------------------------------------------------------------------

    def _import_say(self, text: str) -> None:
        self.import_status.text = text
        android.announce(text)

    def _on_import(self, widget) -> None:
        self._import_text((self.f_import.value or "").strip())

    def _on_import_clipboard(self, widget) -> None:
        text = android.clipboard_text().strip()
        if not text:
            self._import_say("Die Zwischenablage ist leer")
            return
        self.f_import.value = text[:500]
        self._import_text(text)

    def _import_text(self, text: str) -> None:
        """tt://-Link, .tt-XML oder Beitrittscode in die Eingabefelder übernehmen."""
        parsed = core.parse_server_text(text)
        if parsed is not None:
            self._fill_from_parsed(parsed)
        elif core.looks_like_join_code(text):
            self._import_say("Beitrittscode wird aufgelöst …")

            def work():
                try:
                    result = core.resolve_join_code(text)
                except core.JoinCodeError as exc:
                    self._loop.call_soon_threadsafe(self._import_say, f"Code nicht auflösbar: {exc}")
                    return
                if result is None:
                    self._loop.call_soon_threadsafe(self._import_say, "Unbekannter Beitrittscode")
                else:
                    self._loop.call_soon_threadsafe(self._fill_from_parsed, result)
            threading.Thread(target=work, daemon=True).start()
        else:
            self._import_say("Das ist weder ein tt-Link noch ein Beitrittscode")

    def _fill_from_parsed(self, p: core.ParsedServer) -> None:
        self._fill_form(Server(
            name=p.name, host=p.host, tcp_port=p.tcp_port, udp_port=p.udp_port,
            nickname=p.nickname or self.f_nick.value or "", username=p.username,
            password=p.password, encrypted=p.encrypted, channel=p.channel,
            channel_password=p.channel_password, join_code=p.join_code))
        self._form_join_code = p.join_code
        self._import_say(f"Server {p.name or p.host} übernommen. Mit Verbinden anmelden "
                         "oder mit Server speichern merken.")

    def _on_import_file(self, widget) -> None:
        def picked(uri):
            if uri is None:
                return
            cache = Path(self.paths.cache) / "import.tt"
            cache.parent.mkdir(parents=True, exist_ok=True)

            def read():
                try:
                    text = cache.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:
                    self._import_say(f"Datei nicht lesbar: {exc}")
                    return
                self._import_text(text.strip())
            self._copy_in_background(lambda: android.copy_uri_to_file(uri, str(cache)), "", after=read)
        android.pick_file(self, picked)

    def _on_share_link(self, widget) -> None:
        server = self._server_from_form()
        if server is None:
            return
        link = core.build_tt_url(core.ParsedServer(
            host=server.host, tcp_port=server.tcp_port, udp_port=server.udp_port,
            encrypted=server.encrypted, username=server.username, password="",
            channel=server.channel))
        android.share_text(self, "TeamTalk-Server", link)

    def _on_autoconnect_setting(self, widget) -> None:
        if self._ready:
            self._save_setting("auto_connect", bool(widget.value))

    def _maybe_autoconnect(self) -> None:
        if not self.settings.get("auto_connect"):
            return
        server = self.servers.find(self.settings.get("last_server", ""))
        if server is not None:
            self._on_connect(None)

    def _load_chat_history(self) -> None:
        """Die letzten gespeicherten Kanalnachrichten in den Chatverlauf laden."""
        if not self.settings.get("save_history", True) or self.chat_log.value:
            return
        entries = self.chat_history.load(self._server_key())[-30:]
        if entries:
            self.chat_log.value = "".join(f"{e['ts'][11:16]} {e['text']}\n" for e in entries)
            self.chat_log.scroll_to_bottom()

    # ------------------------------------------------------------------
    # Benutzer: Abonnements, Beobachten, Operator
    # ------------------------------------------------------------------

    def _on_subscription(self, widget, mask: int) -> None:
        u = self._selected_user()
        if u is not None and not getattr(self, "_syncing_user", False):
            self.client.set_subscription(u.id, mask, bool(widget.value))

    def _sync_user_toggles(self) -> None:
        u = self._selected_user()
        self._syncing_user = True
        try:
            if u is not None:
                self.sw_sub_voice.value = bool(u.subscriptions & Subscription.SUBSCRIBE_VOICE)
                self.sw_sub_msg.value = bool(u.subscriptions & Subscription.SUBSCRIBE_USER_MSG)
                self.sw_sub_media.value = bool(u.subscriptions & Subscription.SUBSCRIBE_MEDIAFILE)
                self.sw_fav_user.value = core.watched(self.settings.get("watch_names", []),
                                                      u.nickname, u.username)
        finally:
            self._syncing_user = False

    def _on_fav_user(self, widget) -> None:
        u = self._selected_user()
        if u is None or getattr(self, "_syncing_user", False):
            return
        name = u.nickname or u.username
        names = [n for n in self.settings.get("watch_names", []) if n.lower() != name.lower()]
        if widget.value:
            names.append(name)
        self._save_setting("watch_names", names)
        android.announce(f"{name} wird {'beobachtet' if widget.value else 'nicht mehr beobachtet'}")

    def _on_toggle_op(self, widget) -> None:
        u = self._require_user()
        if u is None or u.channel_id <= 0:
            return
        now_op = self.client.is_channel_operator(u.id, u.channel_id)
        self.client.set_channel_operator(u.id, u.channel_id, not now_op)

    # ------------------------------------------------------------------
    # Kanäle
    # ------------------------------------------------------------------

    def _selected_channel_id(self) -> int | None:
        return self._channel_ids.get(self.channel_choice.value or "")

    def _on_channel_chosen(self, widget) -> None:
        cid = self._selected_channel_id()
        channel = self.client.channels.get(cid) if cid else None
        if channel and channel.topic and cid != self.client.my_channel_id:
            android.announce(f"Thema: {channel.topic}")

    def _on_join(self, widget) -> None:
        cid = self._selected_channel_id()
        if cid is not None:
            self.client.join_channel(cid, self.f_channel_pw.value or "")

    def _on_leave(self, widget) -> None:
        self.client.leave_channel()

    def _on_create_channel(self, widget) -> None:
        name = (self.f_new_channel.value or "").strip()
        if not name:
            android.announce("Bitte einen Kanalnamen eingeben")
            return
        parent = self._selected_channel_id() or self.client.root_channel_id
        if self.client.create_channel(name, parent, (self.f_new_topic.value or "").strip(),
                                      self.f_new_pw.value or "", bool(self.sw_permanent.value)):
            self.f_new_channel.value = ""
            self.f_new_topic.value = ""
            self.f_new_pw.value = ""
            android.announce(f"Kanal {name} wird angelegt")

    def _on_remove_channel(self, widget) -> None:
        cid = self._selected_channel_id()
        if cid:
            self.client.remove_channel(cid)

    def _on_change_topic(self, widget) -> None:
        my_id = self.client.my_channel_id
        if my_id > 0 and self.client.update_channel_topic(my_id, (self.f_topic.value or "").strip()):
            self.f_topic.value = ""

    # ------------------------------------------------------------------
    # Dateien
    # ------------------------------------------------------------------

    def _selected_file(self):
        fid = self._file_ids.get(self.file_choice.value or "", 0)
        return self.client.files.get(fid) if fid else None

    def _file_done(self, text: str) -> None:
        self.file_status.text = text
        self._log(text)
        android.announce(text)

    def _copy_in_background(self, work, done_text: str, after=None) -> None:
        """Dateikopien (content:// ↔ Datei) ohne die Oberfläche zu blockieren."""
        def run():
            try:
                work()
                result = (True, done_text)
            except Exception as exc:
                result = (False, f"Kopieren fehlgeschlagen: {exc}")
            self._loop.call_soon_threadsafe(finish, *result)

        def finish(ok, text):
            if ok and after is not None:
                after()
            else:
                self._file_done(text)

        threading.Thread(target=run, daemon=True).start()

    def _on_download(self, widget) -> None:
        f = self._selected_file()
        if f is None:
            android.announce("Keine Datei ausgewählt")
            return

        def created(uri):
            if uri is None:
                return
            cache = Path(self.paths.cache) / "downloads"
            cache.mkdir(parents=True, exist_ok=True)
            local = str(cache / f"{f.id}_{f.name}")
            if self.client.download_file(f.id, local) > 0:
                self._downloads[local] = uri
                self._file_done(f"Lade {f.name} herunter …")
            else:
                self._file_done("Herunterladen nicht möglich")

        android.create_document(self, f.name, created)

    def _on_upload(self, widget) -> None:
        def picked(uri):
            if uri is None:
                return
            name = android.display_name(uri)
            cache = Path(self.paths.cache) / "uploads"
            cache.mkdir(parents=True, exist_ok=True)
            local = str(cache / name)

            def start_upload():
                if self.client.upload_file(local):
                    self._file_done(f"Lade {name} hoch …")
                else:
                    self._file_done("Hochladen nicht möglich")

            self._copy_in_background(lambda: android.copy_uri_to_file(uri, local), "",
                                     after=start_upload)

        android.pick_file(self, picked)

    def _on_delete_file(self, widget) -> None:
        f = self._selected_file()
        if f is not None:
            self.client.delete_file(f.id)

    # ------------------------------------------------------------------
    # Benutzer
    # ------------------------------------------------------------------

    def _on_user_chosen(self, widget) -> None:
        self._show_user_details()
        self._sync_user_toggles()

    def _require_user(self):
        u = self._selected_user()
        if u is None:
            android.announce("Kein Benutzer ausgewählt")
        return u

    def _on_private_message(self, widget) -> None:
        u = self._require_user()
        if u is None:
            return
        self._refresh_recipients()
        for label, uid in self._recipients.items():
            if uid == u.id:
                self.recipient_choice.value = label
                break
        self.tabs.current_tab = "Chat"
        android.announce(f"Private Nachricht an {u.display_name}")

    def _on_user_mute(self, widget) -> None:
        u = self._selected_user()
        if u is not None:
            self.client.set_user_mute(u.id, bool(widget.value))

    def _on_user_volume(self, widget) -> None:
        u = self._selected_user()
        if u is not None:
            self.client.set_user_volume_percent(u.id, float(widget.value))

    def _on_move_user(self, widget) -> None:
        u = self._require_user()
        if u is not None and self.client.my_channel_id > 0:
            self.client.move_user(u.id, self.client.my_channel_id)

    def _on_kick_channel(self, widget) -> None:
        u = self._require_user()
        if u is not None:
            self.client.kick_from_channel(u.id)

    def _on_kick_server(self, widget) -> None:
        u = self._require_user()
        if u is not None:
            self.client.kick_from_server(u.id)

    def _on_ban(self, widget) -> None:
        u = self._require_user()
        if u is not None:
            self.client.ban_user(u.id)

    def _on_broadcast(self, widget) -> None:
        text = (self.f_broadcast.value or "").strip()
        if text and self.client.send_broadcast(text):
            self.f_broadcast.value = ""
            android.announce("Rundruf gesendet")

    # ------------------------------------------------------------------
    # Chat
    # ------------------------------------------------------------------

    def _on_send(self, widget) -> None:
        text = (self.chat_input.value or "").strip()
        if not text:
            return
        target = self._recipients.get(self.recipient_choice.value or TO_CHANNEL, 0)
        if target == 0:
            ok = self.client.send_channel_message(text)
        elif target == -1:
            ok = self.client.send_broadcast(text)
        else:
            ok = self.client.send_private_message(target, text)
            user = self.client.users.get(target)
            if ok:
                self._log(f"Privat an {user.display_name if user else target}: {text}")
        if ok:
            self.chat_input.value = ""
        else:
            android.announce("Nachricht konnte nicht gesendet werden")

    # ------------------------------------------------------------------
    # Audio
    # ------------------------------------------------------------------

    def _with_microphone(self, action) -> None:
        """action() ausführen, sobald Mikrofon-Berechtigung und Gerät bereit sind."""
        def granted(ok: bool):
            if not ok:
                self.audio_status.text = "Mikrofonzugriff verweigert – in den App-Einstellungen erlauben"
                android.announce(self.audio_status.text)
                return
            self.client.init_sound()
            if not self.client.sound_input_ok:
                self.audio_status.text = "Mikrofon konnte nicht geöffnet werden"
                android.announce(self.audio_status.text)
                return
            action()

        android.request_microphone_permission(self, granted)

    def _on_ptt(self, widget) -> None:
        if self._ptt_on:
            self._set_ptt(False)
        else:
            self._with_microphone(lambda: self._set_ptt(True))

    def _set_ptt(self, on: bool) -> None:
        self._ptt_on = on
        self.client.enable_voice_transmission(on)
        self.btn_ptt.text = "Sprechen aus" if on else "Sprechen ein"
        self.audio_status.text = "Mikrofon an" if on else "Mikrofon aus"
        android.announce(self.audio_status.text)

    def _on_vox(self, widget) -> None:
        if not self._ready:
            return
        if not widget.value:
            self.client.enable_voice_activation(False)
            self.audio_status.text = "Sprachaktivierung aus"
            return

        def enable():
            self.client.set_voice_activation_level(int(self.sl_vox.value))
            self.client.enable_voice_activation(True)
            self.audio_status.text = "Sprachaktivierung an"

        self._with_microphone(enable)

    def _on_vox_level(self, widget) -> None:
        self.client.set_voice_activation_level(int(widget.value))
        self._save_setting("vox_level", int(widget.value))

    def _on_mute(self, widget) -> None:
        self.client.set_output_mute(bool(widget.value))

    def _on_volume(self, widget) -> None:
        self.client.set_output_volume_percent(float(widget.value))
        self._save_setting("volume", float(widget.value))

    def _on_gain(self, widget) -> None:
        self.client.set_input_gain_percent(float(widget.value))
        self._save_setting("gain", float(widget.value))


def main() -> TeamTalkVOApp:
    return TeamTalkVOApp("TeamTalk VO Client", "cc.leons.teamtalk-vo")
