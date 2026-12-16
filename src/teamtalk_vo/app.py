"""TeamTalk VO Client für Android (Toga/BeeWare).

Vier Tabs: Verbindung, Kanäle, Chat, Audio. Alle Bedienelemente sind native
Android-Views, die TalkBack direkt vorliest; Statuszeilen sind Live Regions,
wichtige Ereignisse werden zusätzlich angesagt.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

import toga
from toga.style import Pack
from toga.style.pack import COLUMN, ROW

from . import android
from .servers import Server, ServerList
from .tt import TeamTalkClient

ROOT_LABEL = "Hauptkanal"
NEW_SERVER = "Neuer Server"
PUMP_INTERVAL = 0.05


def _row(*children) -> toga.Box:
    return toga.Box(children=list(children), style=Pack(direction=ROW, margin_bottom=6))


def _column(*children) -> toga.Box:
    return toga.Box(children=list(children), style=Pack(direction=COLUMN, margin=10))


class TeamTalkVOApp(toga.App):
    # ------------------------------------------------------------------
    # Aufbau
    # ------------------------------------------------------------------

    def startup(self) -> None:
        self.servers = ServerList(Path(self.paths.data) / "servers.json")
        self.client = TeamTalkClient(self._on_tt_event)
        self._channel_ids: dict[str, int] = {}
        self._lists_dirty = False
        self._ptt_on = False

        tabs = toga.OptionContainer(
            content=[
                ("Verbindung", toga.ScrollContainer(content=self._build_connection(), horizontal=False)),
                ("Kanäle", toga.ScrollContainer(content=self._build_channels(), horizontal=False)),
                ("Chat", self._build_chat()),
                ("Audio", toga.ScrollContainer(content=self._build_audio(), horizontal=False)),
            ],
            style=Pack(flex=1),
        )
        self.main_window = toga.MainWindow(title=self.formal_name)
        self.main_window.content = tabs
        self.main_window.show()

        for label in (self.status, self.channel_status, self.chat_last, self.audio_status):
            android.set_live_region(label)
        self._refresh_server_choice()
        self._set_connected_ui(False)
        self.loop.create_task(self._pump_loop())

    def _build_connection(self) -> toga.Box:
        self.server_choice = toga.Selection(on_change=self._on_server_chosen,
                                            style=Pack(flex=1))
        android.set_description(self.server_choice, "Gespeicherter Server")
        self.f_name = toga.TextInput(placeholder="Name (optional)")
        self.f_host = toga.TextInput(placeholder="Serveradresse")
        self.f_tcp = toga.TextInput(value="10333", placeholder="TCP-Port")
        self.f_udp = toga.TextInput(value="10333", placeholder="UDP-Port")
        self.f_nick = toga.TextInput(placeholder="Nickname")
        self.f_user = toga.TextInput(placeholder="Benutzername")
        self.f_pass = toga.PasswordInput(placeholder="Passwort")
        self.f_encrypted = toga.Switch("Verschlüsselt")
        self.btn_connect = toga.Button("Verbinden", on_press=self._on_connect, style=Pack(flex=1))
        self.btn_disconnect = toga.Button("Trennen", on_press=self._on_disconnect, style=Pack(flex=1))
        self.btn_save = toga.Button("Server speichern", on_press=self._on_save, style=Pack(flex=1))
        self.btn_delete = toga.Button("Server löschen", on_press=self._on_delete, style=Pack(flex=1))
        self.status = toga.Label("Nicht verbunden", style=Pack(margin_top=8))

        fields = []
        for caption, widget in (("Name", self.f_name), ("Server", self.f_host),
                                ("TCP-Port", self.f_tcp), ("UDP-Port", self.f_udp),
                                ("Nickname", self.f_nick), ("Benutzername", self.f_user),
                                ("Passwort", self.f_pass)):
            widget.style.update(flex=1)
            android.set_description(widget, caption)
            fields.append(_row(toga.Label(caption, style=Pack(width=120)), widget))
        return _column(
            _row(self.server_choice),
            *fields,
            _row(self.f_encrypted),
            _row(self.btn_connect, self.btn_disconnect),
            _row(self.btn_save, self.btn_delete),
            self.status,
        )

    def _build_channels(self) -> toga.Box:
        self.channel_choice = toga.Selection(style=Pack(flex=1))
        android.set_description(self.channel_choice, "Kanal auswählen")
        self.f_channel_pw = toga.PasswordInput(placeholder="Kanalpasswort (falls nötig)",
                                               style=Pack(flex=1))
        android.set_description(self.f_channel_pw, "Kanalpasswort")
        self.btn_join = toga.Button("Kanal betreten", on_press=self._on_join, style=Pack(flex=1))
        self.btn_leave = toga.Button("Kanal verlassen", on_press=self._on_leave, style=Pack(flex=1))
        self.channel_status = toga.Label("Nicht verbunden", style=Pack(margin_top=8))
        self.user_list = toga.MultilineTextInput(readonly=True, style=Pack(height=320, margin_top=8))
        android.set_description(self.user_list, "Benutzer im aktuellen Kanal")
        return _column(
            _row(self.channel_choice),
            _row(self.f_channel_pw),
            _row(self.btn_join, self.btn_leave),
            self.channel_status,
            toga.Label("Benutzer im Kanal:", style=Pack(margin_top=8)),
            self.user_list,
        )

    def _build_chat(self) -> toga.Box:
        self.chat_log = toga.MultilineTextInput(readonly=True, style=Pack(flex=1))
        android.set_description(self.chat_log, "Chatverlauf")
        self.chat_input = toga.TextInput(placeholder="Nachricht an den Kanal",
                                         on_confirm=self._on_send, style=Pack(flex=1))
        android.set_description(self.chat_input, "Nachricht eingeben")
        self.btn_send = toga.Button("Senden", on_press=self._on_send)
        self.chat_last = toga.Label("", style=Pack(margin_top=4))
        return toga.Box(
            children=[self.chat_log, self.chat_last, _row(self.chat_input, self.btn_send)],
            style=Pack(direction=COLUMN, margin=10, flex=1),
        )

    def _build_audio(self) -> toga.Box:
        self.btn_ptt = toga.Button("Sprechen ein", on_press=self._on_ptt, style=Pack(flex=1))
        self.sw_vox = toga.Switch("Sprachaktivierung", on_change=self._on_vox)
        self.sl_vox = toga.Slider(min=0, max=100, value=10, on_change=self._on_vox_level)
        android.set_description(self.sl_vox, "Schwelle der Sprachaktivierung")
        self.sw_mute = toga.Switch("Alle stummschalten", on_change=self._on_mute)
        self.sl_volume = toga.Slider(min=0, max=100, value=50, on_change=self._on_volume)
        android.set_description(self.sl_volume, "Lautstärke")
        self.sl_gain = toga.Slider(min=0, max=100, value=50, on_change=self._on_gain)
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
    # SDK-Ereignisse
    # ------------------------------------------------------------------

    async def _pump_loop(self) -> None:
        while True:
            try:
                self.client.pump()
                if self._lists_dirty:
                    self._lists_dirty = False
                    self._refresh_channels()
            except Exception as exc:
                self._log(f"Fehler: {exc}")
            await asyncio.sleep(PUMP_INTERVAL)

    def _on_tt_event(self, name: str, **data) -> None:
        if name == "connected":
            self._set_status("Verbunden, melde an …")
        elif name == "logged_in":
            self._set_status("Angemeldet", announce=True)
            self._set_connected_ui(True)
            if not self.client.sound_input_ok:
                self.audio_status.text = "Mikrofon nicht verfügbar – Berechtigung prüfen"
            if self.client.my_channel_id <= 0:
                self.client.join_channel(self._root_channel_id())
        elif name == "connect_failed":
            self._set_status(f"Verbindung fehlgeschlagen: {data.get('message', '')}", announce=True)
            self._set_connected_ui(False)
        elif name == "connection_lost":
            self._set_status("Verbindung zum Server verloren", announce=True)
            self._set_connected_ui(False)
        elif name == "kicked":
            self._set_status("Vom Server entfernt", announce=True)
            self._set_connected_ui(False)
        elif name == "disconnected":
            self._set_status("Getrennt", announce=True)
            self._set_connected_ui(False)
        elif name in ("channels_changed", "users_changed"):
            self._lists_dirty = True
        elif name == "user_state":
            self._lists_dirty = True
        elif name == "joined_channel":
            label = self._channel_label(data["channel_id"])
            android.announce(f"Kanal betreten: {label}")
            self._lists_dirty = True
        elif name == "join_failed":
            msg = f"Kanal betreten fehlgeschlagen: {data.get('message', '')}"
            self.channel_status.text = msg
            android.announce(msg)
        elif name == "user_joined_my_channel":
            android.announce(f"{data['user'].display_name} ist gekommen")
            self._lists_dirty = True
        elif name == "user_left_my_channel":
            android.announce(f"{data['user'].display_name} ist gegangen")
            self._lists_dirty = True
        elif name == "text_message":
            self._on_text(**data)
        elif name == "command_error":
            self._log(f"Serverfehler: {data.get('message', '')}")
        elif name == "log":
            self._log(data.get("text", ""))

    def _on_text(self, kind: str, sender: str, text: str, own: bool) -> None:
        prefix = {"private": "Privat von ", "broadcast": "Rundruf von "}.get(kind, "")
        line = f"{prefix}{sender}: {text}"
        self._log(line)
        if not own:
            self.chat_last.text = line
            android.announce(line)

    # ------------------------------------------------------------------
    # Anzeige
    # ------------------------------------------------------------------

    def _set_status(self, text: str, announce: bool = False) -> None:
        self.status.text = text
        if announce:
            android.announce(text)

    def _set_connected_ui(self, connected: bool) -> None:
        self.btn_connect.enabled = not connected
        self.btn_disconnect.enabled = connected
        for w in (self.btn_join, self.btn_leave, self.btn_send, self.chat_input, self.btn_ptt):
            w.enabled = connected
        if not connected:
            self._ptt_on = False
            self.btn_ptt.text = "Sprechen ein"
            self.sw_vox.value = False
            self._channel_ids = {}
            self.channel_choice.items = []
            self.channel_status.text = "Nicht verbunden"
            self.user_list.value = ""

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

    def _refresh_channels(self) -> None:
        if not self.client.logged_in:
            return
        labels = {}
        for c in self.client.channels.values():
            count = len(self.client.users_in_channel(c.id))
            label = self._channel_label(c.id)
            label += f" ({count})" if count else ""
            label += ", Passwort" if c.password else ""
            labels[label] = c.id
        ordered = sorted(labels, key=lambda l: (not l.startswith(ROOT_LABEL), l.lower()))
        if ordered != list(self._channel_ids):
            previous = self.channel_choice.value
            prev_id = self._channel_ids.get(previous) if previous else None
            self._channel_ids = {l: labels[l] for l in ordered}
            self.channel_choice.items = ordered
            target = prev_id or self.client.my_channel_id
            for label, cid in self._channel_ids.items():
                if cid == target:
                    self.channel_choice.value = label
                    break

        my_id = self.client.my_channel_id
        if my_id > 0:
            self.channel_status.text = f"Im Kanal: {self._channel_label(my_id)}"
            users = self.client.users_in_channel(my_id)
            lines = []
            for u in users:
                extra = []
                if u.talking:
                    extra.append("spricht")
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
            self.user_list.value = ""

    # ------------------------------------------------------------------
    # Server
    # ------------------------------------------------------------------

    def _refresh_server_choice(self, select: str | None = None) -> None:
        self.server_choice.items = [NEW_SERVER] + [s.label for s in self.servers.servers]
        self.server_choice.value = select if select else NEW_SERVER

    def _on_server_chosen(self, widget) -> None:
        server = self.servers.find(widget.value or "")
        if server is None:
            return
        self.f_name.value = server.name
        self.f_host.value = server.host
        self.f_tcp.value = str(server.tcp_port)
        self.f_udp.value = str(server.udp_port)
        self.f_nick.value = server.nickname
        self.f_user.value = server.username
        self.f_pass.value = server.password
        self.f_encrypted.value = server.encrypted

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

    # ------------------------------------------------------------------
    # Aktionen
    # ------------------------------------------------------------------

    def _on_connect(self, widget) -> None:
        server = self._server_from_form()
        if server is None:
            return
        android.request_microphone_permission()
        nick = server.nickname or "Android-Nutzer"
        ok = self.client.connect(server.host, server.tcp_port, server.udp_port, nick,
                                 server.username, server.password, "TeamTalk VO Android",
                                 server.encrypted)
        if ok:
            self._set_status(f"Verbinde mit {server.host} …", announce=True)
        else:
            self._set_status("Verbindung konnte nicht gestartet werden", announce=True)

    def _on_disconnect(self, widget) -> None:
        self.client.disconnect()

    def _on_join(self, widget) -> None:
        cid = self._channel_ids.get(self.channel_choice.value or "")
        if cid is None:
            return
        self.client.join_channel(cid, self.f_channel_pw.value or "")

    def _on_leave(self, widget) -> None:
        self.client.leave_channel()

    def _on_send(self, widget) -> None:
        text = (self.chat_input.value or "").strip()
        if not text:
            return
        if self.client.send_channel_message(text):
            self.chat_input.value = ""
        else:
            android.announce("Nachricht konnte nicht gesendet werden")

    def _ensure_microphone(self) -> bool:
        if not android.has_microphone_permission():
            android.request_microphone_permission()
            self.audio_status.text = "Bitte Mikrofonzugriff erlauben und erneut versuchen"
            android.announce(self.audio_status.text)
            return False
        self.client.init_sound()
        if not self.client.sound_input_ok:
            self.audio_status.text = "Mikrofon konnte nicht geöffnet werden"
            android.announce(self.audio_status.text)
            return False
        return True

    def _on_ptt(self, widget) -> None:
        if not self._ptt_on and not self._ensure_microphone():
            return
        self._ptt_on = not self._ptt_on
        self.client.enable_voice_transmission(self._ptt_on)
        self.btn_ptt.text = "Sprechen aus" if self._ptt_on else "Sprechen ein"
        self.audio_status.text = "Mikrofon an" if self._ptt_on else "Mikrofon aus"
        android.announce(self.audio_status.text)

    def _on_vox(self, widget) -> None:
        if widget.value and not self._ensure_microphone():
            widget.value = False
            return
        self.client.enable_voice_activation(bool(widget.value))
        self.client.set_voice_activation_level(int(self.sl_vox.value))
        self.audio_status.text = ("Sprachaktivierung an" if widget.value
                                  else "Sprachaktivierung aus")

    def _on_vox_level(self, widget) -> None:
        self.client.set_voice_activation_level(int(widget.value))

    def _on_mute(self, widget) -> None:
        self.client.set_output_mute(bool(widget.value))

    def _on_volume(self, widget) -> None:
        self.client.set_output_volume_percent(float(widget.value))

    def _on_gain(self, widget) -> None:
        self.client.set_input_gain_percent(float(widget.value))


def main() -> TeamTalkVOApp:
    return TeamTalkVOApp("TeamTalk VO Client", "cc.leons.teamtalk-vo")
