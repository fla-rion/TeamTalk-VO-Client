"""Der Reiter „Mehr“: alle weiteren Funktionen des Desktop-Clients.

Die Android-Navigationsleiste erlaubt höchstens fünf Reiter. Darum liegen die
zusätzlichen Bereiche hinter einer Auswahlliste im Reiter „Mehr“; jeder Bereich
ist ein eigenes Layout, das gegen das vorherige getauscht wird.
"""
from __future__ import annotations

import time
from pathlib import Path

import toga
from toga.style import Pack
from toga.style.pack import COLUMN, ROW

from . import android, core
from .tt import UserRight, format_size

SECTIONS = [
    "Benutzer",
    "Kanal-Werkzeuge",
    "Chat-Werkzeuge",
    "Medien und Aufnahme",
    "Streaming",
    "Audio erweitert",
    "Benachrichtigungen",
    "Aussprache",
    "Verlauf und Statistik",
    "Verwaltung",
    "Geräte-Sync",
    "Update, Sicherung und Info",
]
STEREO_MODES = {"Beide Ohren": "both", "Nur links": "left", "Nur rechts": "right"}
NO_ITEM = "Keine Einträge"


def row(*children) -> toga.Box:
    return toga.Box(children=list(children), style=Pack(direction=ROW, margin_bottom=6))


def column(*children) -> toga.Box:
    return toga.Box(children=list(children), style=Pack(direction=COLUMN, margin=10))


def heading(text: str) -> toga.Label:
    return toga.Label(text, style=Pack(margin_top=14, margin_bottom=4, font_weight="bold"))


def text_in(placeholder: str, value: str = "") -> toga.TextInput:
    w = toga.TextInput(placeholder=placeholder, value=value, style=Pack(flex=1))
    android.set_description(w, placeholder)
    return w


def button(text: str, handler) -> toga.Button:
    return toga.Button(text, on_press=handler, style=Pack(flex=1))


def choice(description: str, items=None, on_change=None) -> toga.Selection:
    w = toga.Selection(items=items or [], on_change=on_change, style=Pack(flex=1))
    android.set_description(w, description)
    return w


def display(description: str, height: int = 200) -> toga.MultilineTextInput:
    w = toga.MultilineTextInput(readonly=True, style=Pack(height=height))
    android.set_description(w, description)
    return w


def status_label() -> toga.Label:
    label = toga.Label("", style=Pack(margin_top=6))
    android.set_live_region(label)
    return label


def set_choices(selection: toga.Selection, labels: list) -> None:
    """Auswahlliste nur bei Änderung neu setzen; leere Liste zeigt „Keine Einträge“."""
    labels = labels or [NO_ITEM]
    if getattr(selection, "_labels", None) == labels:
        return
    previous = selection.value
    selection._labels = labels
    selection.items = labels
    if previous in labels:
        selection.value = previous


class MoreMixin:
    """Alle Zusatzfunktionen; wird in TeamTalkVOApp eingemischt."""

    # ------------------------------------------------------------------
    # Dienste
    # ------------------------------------------------------------------

    def _init_features(self) -> None:
        data = Path(self.paths.data)
        self.chat_history = core.ChatHistory(data)
        self.saved = core.SavedMessages(data / "saved_messages.json")
        self.notes = core.ChannelNotes(data / "channel_notes.json")
        self.session = core.SessionHistory(data / "session_history.json")
        self.bookmarks = core.Bookmarks(data / "bookmarks.json")
        self.pron = core.Pronunciation(self.settings.get("pron_rules", []))
        self.rules = core.NotificationRules(self.settings.get("rules", []))
        self.autoreply = core.AutoReply()
        self.talk = core.TalkTime()
        self._more_panels: dict = {}
        self._more_current = None
        self._more_ids: dict = {}
        self._mute_by_schedule = False
        self._macro_labels: dict = {}

    def _server_key(self) -> str:
        s = getattr(self, "_active_server", None)
        return f"{s.host}:{s.tcp_port}" if s else "offline"

    def _setting(self, key: str, default=None):
        return self.settings.get(key, default)

    # ------------------------------------------------------------------
    # Ansagen mit Regeln, Aussprache, Vibration, Benachrichtigung
    # ------------------------------------------------------------------

    def _say(self, event: str, text: str, user: str = "", channel: str = "", message: str = "",
             background_title: str = "") -> None:
        """Ansage über TalkBack, gesteuert durch die Benachrichtigungsregeln."""
        ctx = dict(server=self._server_key(), channel=channel, user=user, message=message or text)
        if self.rules.allow_tts(event, **ctx):
            android.announce(self.pron.apply(text))
        if self.rules.allow_sound(event, **ctx) and self._setting("vibrate", True):
            if event in ("private_msg", "broadcast", "user_join", "channel_join", "connected"):
                android.vibrate(80)
        if background_title and self._setting("notify_background", True):
            android.notify(background_title, text)

    def _record_event(self, kind: str, desc: str, user: str = "", channel: str = "") -> None:
        self.session.log(kind, desc, server=self._server_key(), channel=channel, user=user)

    # ------------------------------------------------------------------
    # Reiter „Mehr“
    # ------------------------------------------------------------------

    def _build_more(self) -> toga.Box:
        builders = {
            "Benutzer": self._build_users,
            "Kanal-Werkzeuge": self._build_channel_tools,
            "Chat-Werkzeuge": self._build_chat_tools,
            "Medien und Aufnahme": self._build_media,
            "Streaming": self._build_streaming,
            "Audio erweitert": self._build_audio_plus,
            "Benachrichtigungen": self._build_notifications,
            "Aussprache": self._build_pronunciation,
            "Verlauf und Statistik": self._build_history,
            "Verwaltung": self._build_admin,
            "Geräte-Sync": self._build_sync,
            "Update, Sicherung und Info": self._build_backup,
        }
        self._more_builders = builders
        self.section_choice = choice("Bereich", SECTIONS, on_change=self._on_section)
        self.more_host = toga.Box(style=Pack(direction=COLUMN))
        self.more_status = status_label()
        top = column(row(toga.Label("Bereich", style=Pack(width=80)), self.section_choice))
        outer = toga.Box(children=[top, self.more_host], style=Pack(direction=COLUMN, flex=1))
        self._show_section("Benutzer")
        return outer

    def _on_section(self, widget) -> None:
        if getattr(self, "_ready", False) and widget.value:
            self._show_section(widget.value)
            android.announce(widget.value)

    def _show_section(self, name: str) -> None:
        if name not in self._more_panels:
            self._more_panels[name] = self._scroll(self._more_builders[name]())
        if self._more_current is not None:
            self.more_host.remove(self._more_current)
        self._more_current = self._more_panels[name]
        self.more_host.add(self._more_current)
        self._more_section = name
        self._refresh_section(name)

    def _refresh_section(self, name: str = "") -> None:
        name = name or getattr(self, "_more_section", "")
        refresher = {
            "Kanal-Werkzeuge": self._refresh_channel_tools,
            "Chat-Werkzeuge": self._refresh_chat_tools,
            "Medien und Aufnahme": self._refresh_media,
            "Streaming": self._refresh_streaming,
            "Benachrichtigungen": self._refresh_notifications,
            "Aussprache": self._refresh_pronunciation,
            "Verlauf und Statistik": self._refresh_history,
            "Verwaltung": self._refresh_admin,
            "Geräte-Sync": self._refresh_sync,
            "Audio erweitert": self._refresh_audio_plus,
        }.get(name)
        if refresher is not None and name in self._more_panels:
            try:
                refresher()
            except Exception as exc:
                self._log(f"Fehler in {name}: {exc}")

    def _more_say(self, text: str) -> None:
        self.more_status.text = text
        android.announce(text)

    def _need_connection(self) -> bool:
        if not self.client.logged_in:
            self._more_say("Nicht verbunden")
            return False
        return True

    def _need_right(self, right: int, what: str) -> bool:
        if not self._need_connection():
            return False
        if not self.client.has_right(right):
            self._more_say(f"Dafür fehlt die Berechtigung: {what}")
            return False
        return True

    # ------------------------------------------------------------------
    # Kanal-Werkzeuge: Eigenschaften, Operator, Notizen, Lesezeichen
    # ------------------------------------------------------------------

    def _build_channel_tools(self) -> toga.Box:
        self.ct_info = display("Eigenschaften des ausgewählten Kanals", 150)
        self.ct_name = text_in("Kanalname")
        self.ct_topic = text_in("Thema")
        self.ct_password = text_in("Neues Passwort (leer lässt es unverändert)")
        self.ct_clear_pw = toga.Switch("Passwort entfernen")
        self.ct_max = text_in("Höchstzahl der Benutzer")
        self.ct_hidden = toga.Switch("Versteckter Kanal")
        self.ct_classroom = toga.Switch("Klassenzimmer (nur Operatoren sprechen)")
        self.ct_permanent = toga.Switch("Dauerhafter Kanal")
        self.ct_op_user = choice("Benutzer für Operator-Status")
        self.ct_note = toga.MultilineTextInput(placeholder="Notiz zum Kanal",
                                               style=Pack(height=120))
        android.set_description(self.ct_note, "Eigene Notiz zum ausgewählten Kanal")
        self.ct_bookmark_name = text_in("Name des Lesezeichens")
        self.ct_bookmarks = choice("Lesezeichen")
        return column(
            toga.Label("Wirkt auf den im Reiter Kanäle ausgewählten Kanal."),
            self.ct_info,
            row(button("Eigenschaften laden", lambda w: self._ct_load())),
            heading("Ändern (je nach Rechten)"),
            row(self.ct_name), row(self.ct_topic), row(self.ct_password), row(self.ct_clear_pw),
            row(self.ct_max), row(self.ct_hidden), row(self.ct_classroom), row(self.ct_permanent),
            row(button("Änderungen speichern", self._ct_save)),
            heading("Kanaloperator"),
            row(self.ct_op_user),
            row(button("Zum Operator machen", lambda w: self._ct_op(True)),
                button("Operator entziehen", lambda w: self._ct_op(False))),
            heading("Notiz"),
            self.ct_note,
            row(button("Notiz speichern", self._ct_save_note)),
            heading("Lesezeichen (bis zu 9)"),
            row(self.ct_bookmark_name),
            row(button("Aktuellen Kanal merken", self._ct_add_bookmark)),
            row(self.ct_bookmarks),
            row(button("Zum Lesezeichen springen", self._ct_jump),
                button("Lesezeichen löschen", self._ct_delete_bookmark)),
            self.more_status,
        )

    def _ct_channel(self):
        cid = self._selected_channel_id() or self.client.my_channel_id
        return self.client.channels.get(cid) if cid else None

    def _ct_path(self) -> str:
        ch = self._ct_channel()
        return self.client.channel_path(ch.id) if ch else ""

    def _refresh_channel_tools(self) -> None:
        users = sorted((u for u in self.client.users.values() if u.channel_id > 0),
                       key=lambda u: u.display_name.lower())
        self._ct_user_ids = {}
        labels = []
        for u in users:
            label = f"{u.display_name}, {self._channel_label(u.channel_id)}"
            if label in self._ct_user_ids:
                label += f" ({u.id})"
            self._ct_user_ids[label] = u.id
            labels.append(label)
        set_choices(self.ct_op_user, labels)
        marks = self.bookmarks.for_server(self._server_key())
        # Lesezeichen vom Desktop-Client (per Sync) kennen nur die Kanal-ID
        marks += [b for b in self.settings.get("desktop_bookmarks", [])
                  if isinstance(b, dict) and b.get("server_key") in ("", self._server_key(), None)
                  and b.get("channel_id")]
        self._ct_marks = {f"{b['name']}: {b.get('path') or core_root()}": b for b in marks}
        set_choices(self.ct_bookmarks, list(self._ct_marks))
        ch = self._ct_channel()
        if ch is not None:
            self.ct_note.value = self.notes.get(self._server_key(), self._ct_path())

    def _ct_load(self) -> None:
        if not self._need_connection():
            return
        ch = self.client.channel_details(self._ct_channel().id) if self._ct_channel() else None
        if ch is None:
            self._more_say("Kein Kanal ausgewählt")
            return
        ops = [u.display_name for u in self.client.users.values()
               if self.client.is_channel_operator(u.id, ch.nChannelID)]
        lines = [f"Name: {ch.szName or 'Hauptkanal'}", f"Pfad: {self._ct_path() or '/'}",
                 f"Thema: {ch.szTopic or 'keins'}",
                 f"Höchstzahl der Benutzer: {ch.nMaxUsers}",
                 "Passwort: " + ("ja" if ch.bPassword else "nein"),
                 f"Benutzer: {len(self.client.users_in_channel(ch.nChannelID))}",
                 "Operatoren: " + (", ".join(ops) or "keine")]
        info = self.client.channels.get(ch.nChannelID)
        if info:
            lines.append(f"Dauerhaft: {'ja' if info.permanent else 'nein'}, "
                         f"versteckt: {'ja' if info.hidden else 'nein'}, "
                         f"Klassenzimmer: {'ja' if info.classroom else 'nein'}")
            self.ct_hidden.value = info.hidden
            self.ct_classroom.value = info.classroom
            self.ct_permanent.value = info.permanent
        self.ct_info.value = "\n".join(lines)
        self.ct_name.value = str(ch.szName or "")
        self.ct_topic.value = str(ch.szTopic or "")
        self.ct_max.value = str(ch.nMaxUsers)
        self._more_say("Eigenschaften geladen")

    def _ct_save(self, widget) -> None:
        if not self._need_right(UserRight.USERRIGHT_MODIFY_CHANNELS, "Kanäle ändern"):
            return
        ch = self._ct_channel()
        if ch is None:
            return
        try:
            max_users = int((self.ct_max.value or "").strip()) if (self.ct_max.value or "").strip() else None
        except ValueError:
            self._more_say("Die Höchstzahl muss eine Zahl sein")
            return
        password = "" if self.ct_clear_pw.value else ((self.ct_password.value or "") or None)
        ok = self.client.update_channel(
            ch.id, name=(self.ct_name.value or "").strip() or None,
            topic=self.ct_topic.value, password=password, max_users=max_users,
            hidden=bool(self.ct_hidden.value), classroom=bool(self.ct_classroom.value),
            permanent=bool(self.ct_permanent.value))
        self._more_say("Kanal wird geändert" if ok else "Kanal konnte nicht geändert werden")

    def _ct_op(self, op: bool) -> None:
        if not self._need_connection():
            return
        uid = self._ct_user_ids.get(self.ct_op_user.value or "", 0) if hasattr(self, "_ct_user_ids") else 0
        user = self.client.users.get(uid)
        if not user:
            self._more_say("Kein Benutzer ausgewählt")
            return
        self.client.set_channel_operator(uid, user.channel_id, op)
        self._more_say(f"{user.display_name}: Operator-Status wird geändert")

    def _ct_save_note(self, widget) -> None:
        path = self._ct_path()
        self.notes.set(self._server_key(), path, self.ct_note.value or "")
        self._more_say("Notiz gespeichert")

    def _ct_add_bookmark(self, widget) -> None:
        if not self._need_connection():
            return
        name = (self.ct_bookmark_name.value or "").strip() or self._channel_label(self.client.my_channel_id)
        path = self.client.channel_path(self.client.my_channel_id)
        if self.bookmarks.add(name, self._server_key(), path):
            self.ct_bookmark_name.value = ""
            self._more_say(f"Lesezeichen {name} gespeichert")
            self._refresh_channel_tools()
        else:
            self._more_say("Höchstens neun Lesezeichen möglich")

    def _ct_jump(self, widget) -> None:
        mark = self._ct_marks.get(self.ct_bookmarks.value or "") if hasattr(self, "_ct_marks") else None
        if not mark or not self._need_connection():
            self._more_say("Kein Lesezeichen ausgewählt")
            return
        cid = int(mark["channel_id"]) if mark.get("channel_id") else \
            self.client.channel_id_for_path(mark.get("path", ""))
        if cid and cid in self.client.channels:
            self.client.join_channel(cid)
            self._more_say(f"Springe zu {mark['name']}")
        else:
            self._more_say("Kanal existiert nicht mehr")

    def _ct_delete_bookmark(self, widget) -> None:
        mark = self._ct_marks.get(self.ct_bookmarks.value or "") if hasattr(self, "_ct_marks") else None
        if mark and mark in self.bookmarks.items:
            self.bookmarks.remove(self.bookmarks.items.index(mark))
            self._more_say("Lesezeichen gelöscht")
            self._refresh_channel_tools()

    # ------------------------------------------------------------------
    # Chat-Werkzeuge: Suche, Export, gespeicherte Nachrichten, Makros, Verlauf
    # ------------------------------------------------------------------

    def _build_chat_tools(self) -> toga.Box:
        self.cs_query = text_in("Suchbegriff")
        self.cs_result = display("Suchergebnis", 220)
        self.cs_scope = choice("Durchsuchen")
        self.cs_scope.items = ["Aktueller Chat", "Gespeicherter Kanalverlauf"]
        self.sw_history = toga.Switch("Chat-Verlauf speichern", value=self._setting("save_history", True),
                                      on_change=lambda w: self._save_setting("save_history", bool(w.value)))
        self.cs_partner = choice("Privatverlauf mit")
        self.cs_saved = choice("Gespeicherte Nachrichten")
        self.cs_saved_text = display("Gespeicherte Nachricht", 100)
        self.macro_name = text_in("Name des Makros")
        self.macro_text = text_in("Text, Platzhalter {user} {channel} {server} {time} {date}")
        self.macro_choice = choice("Makro")
        return column(
            heading("Suchen"),
            row(self.cs_scope), row(self.cs_query),
            row(button("Suchen", self._cs_search)),
            self.cs_result,
            heading("Verlauf"),
            row(self.sw_history),
            row(button("Verlauf anzeigen", self._cs_show_history),
                button("Verlauf löschen", self._cs_clear_history)),
            row(self.cs_partner),
            row(button("Privatverlauf anzeigen", self._cs_show_private)),
            row(button("Chat speichern unter …", self._cs_export),
                button("Chat teilen", self._cs_share)),
            heading("Gespeicherte Nachrichten"),
            row(button("Letzte Nachricht merken", self._cs_save_last)),
            row(self.cs_saved),
            self.cs_saved_text,
            row(button("Ins Eingabefeld", self._cs_use_saved),
                button("Löschen", self._cs_delete_saved)),
            heading("Makros (Textbausteine)"),
            row(self.macro_name), row(self.macro_text),
            row(button("Makro speichern", self._macro_save)),
            row(self.macro_choice),
            row(button("Makro senden", self._macro_send), button("Makro löschen", self._macro_delete)),
            self.more_status,
        )

    def _refresh_chat_tools(self) -> None:
        set_choices(self.cs_partner, self.chat_history.partners(self._server_key()))
        self._saved_labels = {f"{m['text'][:60]}": i for i, m in enumerate(self.saved.items)}
        set_choices(self.cs_saved, list(self._saved_labels))
        macros = self._setting("macros", [])
        self._macro_labels = {m["name"]: m for m in macros}
        set_choices(self.macro_choice, list(self._macro_labels))

    def _cs_lines(self) -> list:
        if self.cs_scope.value == "Gespeicherter Kanalverlauf":
            return [f"{e['ts']} {e['text']}" for e in self.chat_history.load(self._server_key())]
        return (self.chat_log.value or "").splitlines()

    def _cs_search(self, widget) -> None:
        hits = core.filter_lines(self._cs_lines(), self.cs_query.value or "")
        self.cs_result.value = "\n".join(hits) or "Nichts gefunden"
        self._more_say(f"{len(hits)} Treffer")

    def _cs_show_history(self, widget) -> None:
        self.cs_result.value = self.chat_history.export_text(self._server_key()) or "Kein Verlauf gespeichert"

    def _cs_clear_history(self, widget) -> None:
        self.chat_history.clear(self._server_key())
        self.cs_result.value = ""
        self._more_say("Kanalverlauf gelöscht")

    def _cs_show_private(self, widget) -> None:
        partner = self.cs_partner.value or ""
        if partner in ("", NO_ITEM):
            self._more_say("Kein Privatverlauf vorhanden")
            return
        self.cs_result.value = self.chat_history.export_text(self._server_key(), partner) or "Leer"

    def _export_text(self, filename: str, text: str) -> None:
        """Text über „Speichern unter“ als Datei ablegen."""
        def created(uri):
            if uri is None:
                return
            cache = Path(self.paths.cache) / "export"
            cache.mkdir(parents=True, exist_ok=True)
            local = cache / filename
            local.write_text(text, encoding="utf-8")
            self._copy_in_background(lambda: android.copy_file_to_uri(str(local), uri),
                                     f"Gespeichert: {filename}",
                                     after=lambda: self._more_say(f"Gespeichert: {filename}"))
        android.create_document(self, filename, created)

    def _cs_export(self, widget) -> None:
        text = "\n".join(self._cs_lines()) if self.cs_scope.value == "Aktueller Chat" else \
            self.chat_history.export_text(self._server_key())
        self._export_text(f"chat_{time.strftime('%Y%m%d_%H%M')}.txt", text)

    def _cs_share(self, widget) -> None:
        android.share_text(self, "TeamTalk-Chat", "\n".join(self._cs_lines()))

    def _cs_save_last(self, widget) -> None:
        lines = [l for l in (self.chat_log.value or "").splitlines() if l.strip()]
        if lines and self.saved.add(lines[-1], self._server_key()):
            self._more_say("Nachricht gemerkt")
            self._refresh_chat_tools()
        else:
            self._more_say("Nichts zu merken")

    def _cs_selected_saved(self):
        i = self._saved_labels.get(self.cs_saved.value or "") if hasattr(self, "_saved_labels") else None
        return i

    def _use_saved_text(self):
        i = self._cs_selected_saved()
        return self.saved.items[i]["text"] if i is not None else ""

    def _cs_use_saved(self, widget) -> None:
        text = self._use_saved_text()
        if text:
            self.chat_input.value = text
            self.cs_saved_text.value = text
            self._more_say("In das Eingabefeld übernommen")

    def _cs_delete_saved(self, widget) -> None:
        i = self._cs_selected_saved()
        if i is not None:
            self.saved.remove(i)
            self._refresh_chat_tools()
            self._more_say("Gelöscht")

    def _macro_save(self, widget) -> None:
        name, text = (self.macro_name.value or "").strip(), (self.macro_text.value or "").strip()
        if not name or not text:
            self._more_say("Name und Text eingeben")
            return
        macros = [m for m in self._setting("macros", []) if m["name"] != name]
        macros.append({"name": name, "text": text})
        self._save_setting("macros", macros)
        self.macro_name.value = self.macro_text.value = ""
        self._refresh_chat_tools()
        self._more_say(f"Makro {name} gespeichert")

    def _macro_send(self, widget) -> None:
        macro = self._macro_labels.get(self.macro_choice.value or "")
        if not macro or not self._need_connection():
            return
        ch = self._channel_label(self.client.my_channel_id)
        me = self.client.users.get(self.client.my_user_id)
        text = core.expand_macro(macro["text"], user=me.display_name if me else "", channel=ch,
                                 server=self.client.server_name)
        if self.client.send_channel_message(text):
            self._more_say("Makro gesendet")

    def _macro_delete(self, widget) -> None:
        name = self.macro_choice.value
        self._save_setting("macros", [m for m in self._setting("macros", []) if m["name"] != name])
        self._refresh_chat_tools()

    # ------------------------------------------------------------------
    # Medien und Aufnahme
    # ------------------------------------------------------------------

    def _build_media(self) -> toga.Box:
        self.md_status = status_label()
        self.rec_choice = choice("Aufnahme")
        self.sw_autorecord = toga.Switch("Jeden Kanalbeitritt automatisch aufnehmen",
                                         value=self._setting("auto_record", False),
                                         on_change=lambda w: self._save_setting("auto_record", bool(w.value)))
        return column(
            heading("Datei in den Kanal streamen"),
            toga.Label("Spielt eine Audiodatei für alle im Kanal ab."),
            row(button("Datei wählen und streamen", self._md_stream)),
            row(button("Streaming beenden", self._md_stop_stream)),
            self.md_status,
            heading("Kanal aufnehmen"),
            toga.Label("Nimmt alle Stimmen im Kanal gemischt als WAV-Datei auf."),
            row(self.sw_autorecord),
            row(button("Aufnahme starten", self._md_record), button("Aufnahme beenden", self._md_stop_record)),
            row(self.rec_choice),
            row(button("Speichern unter …", self._md_export_rec), button("Teilen", self._md_share_rec)),
            row(button("Löschen", self._md_delete_rec)),
            self.more_status,
        )

    def _recordings_dir(self) -> Path:
        d = Path(self.paths.data) / "recordings"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _refresh_media(self) -> None:
        files = sorted(self._recordings_dir().glob("*.wav"), reverse=True)
        self._rec_files = {f"{f.stem}, {format_size(f.stat().st_size)}": f for f in files}
        set_choices(self.rec_choice, list(self._rec_files))
        self.md_status.text = ("Streaming läuft" if self.client.streaming else "Kein Streaming") + \
            (", Aufnahme läuft" if self.client.recording else "")

    def _md_stream(self, widget) -> None:
        if not self._need_right(UserRight.USERRIGHT_TRANSMIT_MEDIAFILE, "Mediendateien senden"):
            return
        if self.client.my_channel_id <= 0:
            self._more_say("Erst einen Kanal betreten")
            return

        def picked(uri):
            if uri is None:
                return
            name = android.display_name(uri)
            cache = Path(self.paths.cache) / "stream"
            cache.mkdir(parents=True, exist_ok=True)
            local = str(cache / name)

            def start():
                if self.client.stream_file(local):
                    self._more_say(f"Streame {name}")
                else:
                    self._more_say("Streaming nicht möglich (Format?)")
                self._refresh_media()
            self._copy_in_background(lambda: android.copy_uri_to_file(uri, local), "", after=start)
        android.pick_file(self, picked)

    def _md_stop_stream(self, widget) -> None:
        self.client.stop_stream()
        self._more_say("Streaming beendet")
        self._refresh_media()

    def _md_record(self, widget) -> None:
        if not self._need_connection():
            return
        if self.client.my_channel_id <= 0:
            self._more_say("Erst einen Kanal betreten")
            return
        self._start_recording()

    def _start_recording(self) -> None:
        path = self._recordings_dir() / f"aufnahme_{time.strftime('%Y%m%d_%H%M%S')}.wav"
        if self.client.start_recording(str(path)):
            self._more_say("Aufnahme läuft")
        else:
            self._more_say("Aufnahme nicht möglich")
        self._refresh_media()

    def _md_stop_record(self, widget) -> None:
        self.client.stop_recording()
        self._more_say("Aufnahme beendet")
        self._refresh_media()

    def _selected_recording(self):
        return getattr(self, "_rec_files", {}).get(self.rec_choice.value or "")

    def _md_export_rec(self, widget) -> None:
        f = self._selected_recording()
        if f is None:
            return

        def created(uri):
            if uri is not None:
                self._copy_in_background(lambda: android.copy_file_to_uri(str(f), uri),
                                         f"Gespeichert: {f.name}",
                                         after=lambda: self._more_say(f"Gespeichert: {f.name}"))
        android.create_document(self, f.name, created)

    def _md_share_rec(self, widget) -> None:
        f = self._selected_recording()
        if f is not None:
            self._more_say("Zum Teilen bitte „Speichern unter“ verwenden")

    def _md_delete_rec(self, widget) -> None:
        f = self._selected_recording()
        if f is not None:
            try:
                f.unlink()
            except OSError:
                pass
            self._refresh_media()
            self._more_say("Aufnahme gelöscht")

    def _ev_stream_status(self, status: int, name: str, duration: int, elapsed: int) -> None:
        from .tt import MediaFileStatus
        if status == MediaFileStatus.MFS_FINISHED:
            self._more_say(f"Streaming von {name} beendet")
            self._stream_finished()
        elif status == MediaFileStatus.MFS_ERROR:
            self._more_say("Streaming fehlgeschlagen")
        if "Medien und Aufnahme" in self._more_panels:
            self._refresh_media()

    # ------------------------------------------------------------------
    # Audio erweitert
    # ------------------------------------------------------------------

    def _build_audio_plus(self) -> toga.Box:
        s = self._setting
        self.sw_agc = toga.Switch("Automatische Verstärkungsregelung", value=s("fx_agc", False),
                                  on_change=self._on_effects)
        self.sw_denoise = toga.Switch("Rauschunterdrückung", value=s("fx_denoise", False),
                                      on_change=self._on_effects)
        self.sw_echo = toga.Switch("Echounterdrückung", value=s("fx_echo", False),
                                   on_change=self._on_effects)
        self.sw_3d = toga.Switch("Räumliches Hören (3D-Position nach Benutzer)",
                                 value=s("spatial", False), on_change=self._on_spatial)
        self.sw_ptt_lock = toga.Switch("Tastatur: Sprechen nur solange die Taste gehalten wird",
                                       value=s("ptt_key_hold", True),
                                       on_change=lambda w: self._save_setting("ptt_key_hold", bool(w.value)))
        self.sw_shortcuts = toga.Switch("Tastenkürzel der Hardware-Tastatur",
                                        value=s("shortcuts", True),
                                        on_change=lambda w: self._save_setting("shortcuts", bool(w.value)))
        self.keys_list = display("Tastenkürzel", 220)
        self.keys_list.value = "\n".join(core.shortcut_help())
        self.sw_keepalive = toga.Switch("Verbindung im Hintergrund wachhalten",
                                        value=s("keep_alive", True), on_change=self._on_keepalive)
        self.pan_user = choice("Benutzer für Stereo-Position")
        self.pan_mode = choice("Stereo-Position", list(STEREO_MODES))
        self.level_label = status_label()
        self.sw_mic_test = toga.Switch("Mikrofonpegel anzeigen", on_change=self._on_level_test)
        return column(
            heading("Audioverarbeitung des Mikrofons"),
            row(self.sw_agc), row(self.sw_denoise), row(self.sw_echo),
            heading("Stereo-Position je Sprecher"),
            row(self.pan_user), row(self.pan_mode),
            row(button("Position anwenden", self._on_pan)),
            row(self.sw_3d),
            heading("Mikrofonpegel"),
            row(self.sw_mic_test), self.level_label,
            heading("Verhalten"),
            row(self.sw_keepalive),
            heading("Tastatur"),
            row(self.sw_shortcuts), row(self.sw_ptt_lock),
            toga.Label("Tastenkürzel (auch mit F1 vorlesbar):"), self.keys_list,
            self.more_status,
        )

    def _refresh_audio_plus(self) -> None:
        users = sorted((u for u in self.client.users.values() if u.id != self.client.my_user_id),
                       key=lambda u: u.display_name.lower())
        self._pan_ids = {u.display_name: u.id for u in users}
        set_choices(self.pan_user, list(self._pan_ids))

    def _apply_effects(self) -> None:
        if self.client.logged_in:
            self.client.set_effects(bool(self._setting("fx_agc")), bool(self._setting("fx_denoise")),
                                    bool(self._setting("fx_echo")))

    def _on_effects(self, widget) -> None:
        if not getattr(self, "_ready", False):
            return
        self._save_setting("fx_agc", bool(self.sw_agc.value))
        self._save_setting("fx_denoise", bool(self.sw_denoise.value))
        self._save_setting("fx_echo", bool(self.sw_echo.value))
        if self.client.logged_in:
            ok = self.client.set_effects(self.sw_agc.value, self.sw_denoise.value, self.sw_echo.value)
            self._more_say("Audioverarbeitung gesetzt" if ok else "Auf diesem Gerät nicht unterstützt")

    def _on_pan(self, widget) -> None:
        uid = getattr(self, "_pan_ids", {}).get(self.pan_user.value or "")
        mode = STEREO_MODES.get(self.pan_mode.value or "Beide Ohren", "both")
        if uid:
            self.client.set_user_stereo(uid, mode)
            prefs = dict(self._setting("stereo", {}))
            user = self.client.users.get(uid)
            if user:
                prefs[user.username or user.nickname] = mode
                self._save_setting("stereo", prefs)
            self._more_say(f"{self.pan_user.value}: {self.pan_mode.value}")

    def _apply_stereo_prefs(self, user) -> None:
        mode = self._setting("stereo", {}).get(user.username or user.nickname)
        if mode:
            self.client.set_user_stereo(user.id, mode)
        elif self._setting("spatial", False):
            self._spatial_place(user)

    def _spatial_place(self, user) -> None:
        """Sprecher verteilen sich nach Reihenfolge der Kanalmitglieder von links nach rechts."""
        members = self.client.users_in_channel(user.channel_id)
        ids = [u.id for u in members]
        if user.id not in ids or len(ids) < 2:
            return
        x = -1.0 + 2.0 * ids.index(user.id) / (len(ids) - 1)
        self.client.set_user_position(user.id, x, 0.0, 0.0)

    def _on_spatial(self, widget) -> None:
        if not getattr(self, "_ready", False):
            return
        self._save_setting("spatial", bool(widget.value))
        if self.client.logged_in:
            self.client.enable_3d(bool(widget.value))
            for u in self.client.users_in_channel(self.client.my_channel_id):
                if u.id != self.client.my_user_id:
                    self._spatial_place(u)

    def _on_keepalive(self, widget) -> None:
        if getattr(self, "_ready", False):
            self._save_setting("keep_alive", bool(widget.value))
            android.keep_alive(bool(widget.value) and self.client.logged_in)

    def _on_level_test(self, widget) -> None:
        if widget.value:
            self._with_microphone(lambda: self._loop.create_task(self._level_loop()))
        else:
            self.level_label.text = ""

    async def _level_loop(self) -> None:
        import asyncio
        while self.sw_mic_test.value and self.client.sound_input_ok:
            self.level_label.text = f"Pegel: {self.client.input_level()} von 100"
            await asyncio.sleep(0.5)

    # ------------------------------------------------------------------
    # Benachrichtigungen: Regeln, Nutzerwatcher, Auto-Antwort, Stumm-Zeitplan
    # ------------------------------------------------------------------

    def _build_notifications(self) -> toga.Box:
        s = self._setting
        self.sw_vibrate = toga.Switch("Vibration bei Ereignissen", value=s("vibrate", True),
                                      on_change=lambda w: self._save_setting("vibrate", bool(w.value)))
        self.sw_notify = toga.Switch("Systembenachrichtigung bei Nachrichten in der Ferne",
                                     value=s("notify_background", True),
                                     on_change=lambda w: self._save_setting("notify_background", bool(w.value)))
        self.rule_event = choice("Ereignis", ["Alle Ereignisse"] + [lbl for _, lbl in core.EVENTS])
        self.rule_scope = choice("Gilt für", [lbl for _, lbl in core.SCOPES])
        self.rule_value = text_in("Name von Server, Kanal oder Benutzer (nicht bei Global)")
        self.rule_keyword = text_in("Stichwort in der Nachricht (optional)")
        self.rule_action = choice("Aktion", [lbl for _, lbl in core.ACTIONS])
        self.rule_list = choice("Vorhandene Regeln")
        self.watch_name = text_in("Name des Benutzers")
        self.watch_list = choice("Beobachtete Benutzer")
        self.sw_autoreply = toga.Switch("Automatisch antworten, wenn abwesend",
                                        value=s("auto_reply_enabled", False),
                                        on_change=lambda w: self._save_setting("auto_reply_enabled", bool(w.value)))
        self.autoreply_text = text_in("Antworttext", s("auto_reply_message", "Ich bin gerade nicht erreichbar."))
        self.mute_start = text_in("Beginn HH:MM")
        self.mute_end = text_in("Ende HH:MM")
        self.mute_label = text_in("Bezeichnung (optional)")
        self.mute_list = choice("Stumm-Zeiten")
        return column(
            row(self.sw_vibrate), row(self.sw_notify),
            heading("Regeln für Ansagen"),
            toga.Label("Die spezifischste Regel gewinnt: Benutzer vor Kanal vor Server vor Global."),
            row(self.rule_event), row(self.rule_scope), row(self.rule_value),
            row(self.rule_keyword), row(self.rule_action),
            row(button("Regel hinzufügen", self._rule_add)),
            row(self.rule_list),
            row(button("Regel löschen", self._rule_delete)),
            heading("Nutzerwatcher"),
            toga.Label("Meldet, wenn ein beobachteter Benutzer den Server betritt oder verlässt."),
            row(self.watch_name),
            row(button("Beobachten", self._watch_add), button("Entfernen", self._watch_remove)),
            row(self.watch_list),
            heading("Auto-Antwort"),
            row(self.sw_autoreply), row(self.autoreply_text),
            row(button("Text speichern", self._autoreply_save)),
            heading("Stumm-Zeitplan (Mikrofon)"),
            row(self.mute_start), row(self.mute_end), row(self.mute_label),
            row(button("Zeit hinzufügen", self._mute_add)),
            row(self.mute_list),
            row(button("Zeit löschen", self._mute_delete)),
            self.more_status,
        )

    def _refresh_notifications(self) -> None:
        self.rules.rules = list(self._setting("rules", []))
        self._rule_labels = {core.rule_label(r): i for i, r in enumerate(self.rules.rules)}
        set_choices(self.rule_list, list(self._rule_labels))
        set_choices(self.watch_list, list(self._setting("watch_names", [])))
        sched = self._setting("mute_schedule", [])
        self._mute_labels = {f"{r['start']} bis {r['end']} {r.get('label', '')}".strip(): i
                             for i, r in enumerate(sched)}
        set_choices(self.mute_list, list(self._mute_labels))

    def _rule_add(self, widget) -> None:
        event = next((k for k, lbl in core.EVENTS if lbl == self.rule_event.value), "")
        scope = next((k for k, lbl in core.SCOPES if lbl == self.rule_scope.value), "global")
        action = next((k for k, lbl in core.ACTIONS if lbl == self.rule_action.value), "both")
        value = (self.rule_value.value or "").strip()
        if scope != "global" and not value:
            self._more_say("Für diesen Geltungsbereich einen Namen eingeben")
            return
        rule = {"event": event, "scope": scope, "value": value if scope != "global" else "",
                "keyword": (self.rule_keyword.value or "").strip(), "action": action}
        rules = list(self._setting("rules", [])) + [rule]
        self._save_setting("rules", rules)
        self.rule_value.value = self.rule_keyword.value = ""
        self._refresh_notifications()
        self._more_say("Regel hinzugefügt")

    def _rule_delete(self, widget) -> None:
        i = getattr(self, "_rule_labels", {}).get(self.rule_list.value or "")
        if i is not None:
            rules = list(self._setting("rules", []))
            rules.pop(i)
            self._save_setting("rules", rules)
            self._refresh_notifications()
            self._more_say("Regel gelöscht")

    def _watch_add(self, widget) -> None:
        name = (self.watch_name.value or "").strip()
        names = list(self._setting("watch_names", []))
        if name and name.lower() not in [n.lower() for n in names]:
            names.append(name)
            self._save_setting("watch_names", names)
            self.watch_name.value = ""
            self._refresh_notifications()
            self._more_say(f"{name} wird beobachtet")

    def _watch_remove(self, widget) -> None:
        name = self.watch_list.value
        self._save_setting("watch_names", [n for n in self._setting("watch_names", []) if n != name])
        self._refresh_notifications()

    def _autoreply_save(self, widget) -> None:
        self._save_setting("auto_reply_message", (self.autoreply_text.value or "").strip())
        self._more_say("Antworttext gespeichert")

    def _mute_add(self, widget) -> None:
        start, end = core.parse_time(self.mute_start.value), core.parse_time(self.mute_end.value)
        if not start or not end:
            self._more_say("Zeiten bitte als HH:MM eingeben")
            return
        sched = list(self._setting("mute_schedule", []))
        sched.append({"start": start, "end": end, "label": (self.mute_label.value or "").strip()})
        self._save_setting("mute_schedule", sched)
        self.mute_start.value = self.mute_end.value = self.mute_label.value = ""
        self._refresh_notifications()
        self._more_say("Stumm-Zeit hinzugefügt")

    def _mute_delete(self, widget) -> None:
        i = getattr(self, "_mute_labels", {}).get(self.mute_list.value or "")
        if i is not None:
            sched = list(self._setting("mute_schedule", []))
            sched.pop(i)
            self._save_setting("mute_schedule", sched)
            self._refresh_notifications()

    def _check_mute_schedule(self) -> None:
        """Vom Pump-Loop alle paar Sekunden aufgerufen."""
        sched = self._setting("mute_schedule", [])
        active = core.muted_by_schedule(sched) if sched else None
        if active and not self._mute_by_schedule:
            self._mute_by_schedule = True
            if self._ptt_on:
                self._set_ptt(False)
            self.client.enable_voice_activation(False)
            self.sw_vox.value = False
            label = active.get("label", "")
            self._say("system", "Stumm-Zeitplan aktiv" + (f": {label}" if label else ""))
        elif not active and self._mute_by_schedule:
            self._mute_by_schedule = False
            self._say("system", "Stumm-Zeitplan beendet")

    # ------------------------------------------------------------------
    # Aussprache
    # ------------------------------------------------------------------

    def _build_pronunciation(self) -> toga.Box:
        self.pr_find = text_in("Suchen")
        self.pr_replace = text_in("Ersetzen durch")
        self.sw_pr_word = toga.Switch("Nur ganze Wörter")
        self.sw_pr_regex = toga.Switch("Regulärer Ausdruck")
        self.sw_pr_case = toga.Switch("Groß-/Kleinschreibung beachten")
        self.pr_list = choice("Regeln")
        self.pr_test = text_in("Testtext")
        return column(
            toga.Label("Ändert, wie TalkBack Ansagen der App liest, z. B. „TT“ zu „Team Talk“."),
            row(self.pr_find), row(self.pr_replace),
            row(self.sw_pr_word), row(self.sw_pr_regex), row(self.sw_pr_case),
            row(button("Regel hinzufügen", self._pr_add)),
            row(self.pr_list),
            row(button("Regel löschen", self._pr_delete)),
            heading("Testen"),
            row(self.pr_test),
            row(button("Vorlesen", self._pr_try)),
            self.more_status,
        )

    def _refresh_pronunciation(self) -> None:
        rules = self._setting("pron_rules", [])
        self._pr_labels = {f"{r['find']} wird zu {r['replace']}": i for i, r in enumerate(rules)}
        set_choices(self.pr_list, list(self._pr_labels))

    def _pr_add(self, widget) -> None:
        find = (self.pr_find.value or "").strip()
        if not find:
            self._more_say("Bitte einen Suchbegriff eingeben")
            return
        rules = list(self._setting("pron_rules", []))
        rules.append({"find": find, "replace": self.pr_replace.value or "",
                      "whole_word": bool(self.sw_pr_word.value), "use_regex": bool(self.sw_pr_regex.value),
                      "case_sensitive": bool(self.sw_pr_case.value), "enabled": True})
        self._save_setting("pron_rules", rules)
        self.pron.update(rules)
        self.pr_find.value = self.pr_replace.value = ""
        self._refresh_pronunciation()
        self._more_say("Regel hinzugefügt")

    def _pr_delete(self, widget) -> None:
        i = getattr(self, "_pr_labels", {}).get(self.pr_list.value or "")
        if i is not None:
            rules = list(self._setting("pron_rules", []))
            rules.pop(i)
            self._save_setting("pron_rules", rules)
            self.pron.update(rules)
            self._refresh_pronunciation()

    def _pr_try(self, widget) -> None:
        android.announce(self.pron.apply(self.pr_test.value or ""))

    # ------------------------------------------------------------------
    # Verlauf und Statistik
    # ------------------------------------------------------------------

    def _build_history(self) -> toga.Box:
        self.hs_view = display("Anzeige", 320)
        return column(
            row(button("Redezeit", self._hs_talk), button("Sitzungsverlauf", self._hs_session)),
            row(button("Verbindung", self._hs_client), button("Server", self._hs_server)),
            row(button("Verlauf speichern unter …", self._hs_export),
                button("Verlauf löschen", self._hs_clear)),
            self.hs_view,
            self.more_status,
        )

    def _refresh_history(self) -> None:
        pass

    def _hs_talk(self, widget) -> None:
        lines = self.talk.lines(time.time())
        self.hs_view.value = "\n".join(lines) or "Noch keine Redezeit erfasst"

    def _hs_session(self, widget) -> None:
        self.hs_view.value = "\n".join(self.session.lines()[:200]) or "Noch keine Ereignisse"

    def _hs_client(self, widget) -> None:
        if not self._need_connection():
            return
        st = self.client.client_stats()
        self.hs_view.value = "\n".join([
            f"Ping UDP: {st.get('udp_ping', 0)} ms, TCP: {st.get('tcp_ping', 0)} ms",
            f"Sprache empfangen: {format_size(st.get('voice_rx', 0))}",
            f"Sprache gesendet: {format_size(st.get('voice_tx', 0))}",
            f"UDP empfangen: {format_size(st.get('udp_rx', 0))}",
            f"UDP gesendet: {format_size(st.get('udp_tx', 0))}",
        ]) if st else "Keine Daten"

    def _hs_server(self, widget) -> None:
        if self._need_connection():
            self.client.query_server_stats()

    def _ev_server_stats(self, uptime, total_rx, total_tx, voice_rx, voice_tx, files_rx, files_tx) -> None:
        hours, rest = divmod(uptime, 3600)
        self.hs_view.value = "\n".join([
            f"Laufzeit: {hours} Std. {rest // 60} Min.",
            f"Gesamt empfangen: {format_size(total_rx)}, gesendet: {format_size(total_tx)}",
            f"Sprache empfangen: {format_size(voice_rx)}, gesendet: {format_size(voice_tx)}",
            f"Dateien und Medien empfangen: {format_size(files_rx)}, gesendet: {format_size(files_tx)}",
        ]) if "Verlauf und Statistik" in self._more_panels else ""

    def _hs_export(self, widget) -> None:
        self._export_text(f"sitzungsverlauf_{time.strftime('%Y%m%d')}.txt", self.session.export_text())

    def _hs_clear(self, widget) -> None:
        core.write_json(self.session.path, [])
        self.hs_view.value = ""
        self._more_say("Sitzungsverlauf gelöscht")

    # ------------------------------------------------------------------
    # Verwaltung (Administration)
    # ------------------------------------------------------------------

    def _build_admin(self) -> toga.Box:
        self.ad_name = text_in("Servername")
        self.ad_motd = text_in("Willkommensnachricht")
        self.ad_max = text_in("Höchstzahl der Benutzer")
        self.acc_list = choice("Benutzerkonten", on_change=lambda w: self._ad_show_account())
        self.acc_details = display("Kontodetails", 120)
        self.acc_user = text_in("Neuer Benutzername")
        self.acc_pass = toga.PasswordInput(placeholder="Passwort", style=Pack(flex=1))
        android.set_description(self.acc_pass, "Passwort des neuen Kontos")
        self.acc_note = text_in("Notiz (optional)")
        self.acc_channel = text_in("Startkanal (Pfad, optional)")
        self.acc_admin = toga.Switch("Administrator")
        self.ban_list = choice("Gesperrte Benutzer")
        self.ban_details = display("Details der Sperre", 100)
        self.ban_ip = text_in("IP-Adresse sperren")
        return column(
            toga.Label("Nur mit passenden Rechten oder als Administrator."),
            heading("Server"),
            row(self.ad_name), row(self.ad_motd), row(self.ad_max),
            row(button("Server ändern", self._ad_update_server)),
            row(button("Konfiguration speichern", self._ad_save_config)),
            heading("Benutzerkonten"),
            row(button("Konten laden", self._ad_load_accounts)),
            row(self.acc_list), self.acc_details,
            row(button("Konto löschen", self._ad_delete_account)),
            row(self.acc_user), row(self.acc_pass), row(self.acc_note), row(self.acc_channel),
            row(self.acc_admin),
            row(button("Konto anlegen", self._ad_create_account)),
            heading("Sperrliste"),
            row(button("Sperrliste laden", self._ad_load_bans)),
            row(self.ban_list), self.ban_details,
            row(button("Sperre aufheben", self._ad_unban)),
            row(self.ban_ip),
            row(button("IP-Adresse sperren", self._ad_ban_ip)),
            self.more_status,
        )

    def _refresh_admin(self) -> None:
        if not self.client.logged_in:
            return
        if not self.ad_name.value:
            self.ad_name.value = self.client.server_name
            self.ad_motd.value = self.client.motd
            self.ad_max.value = str(self.client.server_max_users() or "")

    def _ad_update_server(self, widget) -> None:
        if not self._need_right(UserRight.USERRIGHT_UPDATE_SERVERPROPERTIES, "Server ändern"):
            return
        try:
            maximum = int((self.ad_max.value or "0").strip())
        except ValueError:
            self._more_say("Die Höchstzahl muss eine Zahl sein")
            return
        self.client.update_server(self.ad_name.value or "", self.ad_motd.value or "", maximum)

    def _ad_save_config(self, widget) -> None:
        if self._need_right(UserRight.USERRIGHT_UPDATE_SERVERPROPERTIES, "Server ändern"):
            self.client.save_server_config()

    def _ad_load_accounts(self, widget) -> None:
        if self._need_connection() and not self.client.list_accounts():
            self._more_say("Nur Administratoren dürfen Konten sehen")

    def _ev_accounts_changed(self) -> None:
        labels = {}
        for a in self.client.accounts:
            core_label = f"{a.username}{', Administrator' if a.is_admin else ''}"
            labels[core_label] = a
        self._acc_map = labels
        if "Verwaltung" in self._more_panels:
            set_choices(self.acc_list, list(labels))
            self._more_say(f"{len(labels)} Konten")

    def _ev_accounts_stale(self) -> None:
        if "Verwaltung" in self._more_panels:
            self._ad_load_accounts(None)

    def _selected_account(self):
        return getattr(self, "_acc_map", {}).get(self.acc_list.value or "")

    def _ad_show_account(self) -> None:
        a = self._selected_account()
        if a:
            self.acc_details.value = "\n".join(filter(None, [
                f"Benutzername: {a.username}", "Administrator" if a.is_admin else "Normaler Benutzer",
                f"Startkanal: {a.init_channel}" if a.init_channel else "",
                f"Notiz: {a.note}" if a.note else "",
                f"Letzte Anmeldung: {a.last_login}" if a.last_login else ""]))

    def _ad_delete_account(self, widget) -> None:
        a = self._selected_account()
        if a and self._need_connection():
            self.client.delete_account(a.username)

    def _ad_create_account(self, widget) -> None:
        name = (self.acc_user.value or "").strip()
        if not name or not self.acc_pass.value:
            self._more_say("Benutzername und Passwort eingeben")
            return
        if self._need_connection() and self.client.create_account(
                name, self.acc_pass.value, bool(self.acc_admin.value),
                (self.acc_note.value or "").strip(), (self.acc_channel.value or "").strip()):
            self.acc_user.value = self.acc_pass.value = self.acc_note.value = self.acc_channel.value = ""

    def _ad_load_bans(self, widget) -> None:
        if self._need_right(UserRight.USERRIGHT_BAN_USERS, "Benutzer bannen"):
            self.client.list_bans()

    def _ev_bans_changed(self) -> None:
        labels = {}
        for b in self.client.bans:
            who = b.nickname or b.username or b.ip
            label = f"{who}, {b.ip}"
            labels[label if label not in labels else f"{label} ({len(labels)})"] = b
        self._ban_map = labels
        if "Verwaltung" in self._more_panels:
            set_choices(self.ban_list, list(labels))

    def _ad_unban(self, widget) -> None:
        b = getattr(self, "_ban_map", {}).get(self.ban_list.value or "")
        if b and self._need_right(UserRight.USERRIGHT_BAN_USERS, "Benutzer bannen"):
            self.client.unban(b)
            self.client.list_bans()

    def _ad_ban_ip(self, widget) -> None:
        ip = (self.ban_ip.value or "").strip()
        if ip and self._need_right(UserRight.USERRIGHT_BAN_USERS, "Benutzer bannen"):
            self.client.ban_ip(ip)
            self.ban_ip.value = ""
            self.client.list_bans()

    # ------------------------------------------------------------------
    # Updater
    # ------------------------------------------------------------------

    def _up_say(self, text: str, announce: bool = True) -> None:
        if hasattr(self, "up_status"):
            self.up_status.text = text
        if announce:
            android.announce(text)

    def _up_check(self, manual: bool = False) -> None:
        """Im Hintergrund nach einem neueren Release mit Android-APK suchen."""
        import threading
        tag, built_at = current_build_tag(), current_build_time()
        if manual:
            self._up_say("Suche nach Updates …")

        def work():
            try:
                released = core.newest_android_release(android.http_get(core.RELEASES_API))
            except Exception as exc:
                # Auch beim stillen Start-Check den Grund anzeigen (ohne Ansage)
                self._loop.call_soon_threadsafe(
                    self._up_say, f"Update-Suche fehlgeschlagen: {exc}", manual)
                return
            info = released if core.update_available(tag, released, built_at) else None
            self._loop.call_soon_threadsafe(self._up_result, info, released, manual)
        threading.Thread(target=work, daemon=True).start()

    def _up_installed_text(self) -> str:
        name, code = android.installed_version()
        text = core.describe_version(current_build_tag(), current_build_time(), name or self.version)
        return f"{text}, Code {code}" if code else text

    def _up_result(self, info, newest, manual: bool) -> None:
        self._update = info
        self._latest = newest
        if newest is None:
            self._up_say("Kein Android-Release gefunden", manual)
            return
        if info is None:
            tag = current_build_tag()
            if core.version_tuple(tag):
                text = f"Aktuell: {self._up_installed_text()}. Die neueste Version {newest.tag} ist bereits installiert."
            else:
                text = (f"Aktuell: {self._up_installed_text()}. Neueste veröffentlichte Version: {newest.tag}. "
                        f"Mit „Neueste Version installieren“ kannst du sie trotzdem einspielen.")
            self._up_say(text, manual)
            return
        self.up_notes.value = f"{info.name}, {info.date}\n\n{info.notes}" if hasattr(self, "up_notes") else ""
        self._up_say(f"Update verfügbar: {info.tag}, {format_size(info.size)}. Installiert: {self._up_installed_text()}")
        if not manual and self._setting("update_dismissed", "") != info.tag:
            self._loop.create_task(self._up_prompt(info))

    async def _up_prompt(self, info) -> None:
        """Beim Start: Dialog „Update verfügbar“ mit Installieren oder Später (einmal je Version)."""
        if getattr(self, "_up_prompting", False):
            return
        self._up_prompting = True
        title = "Update verfügbar"
        text = (f"Version {info.tag} ({format_size(info.size)}) ist verfügbar.\n"
                f"Installiert: {self._up_installed_text()}\n\n{info.notes[:600]}\n\nJetzt installieren?")
        android.notify(title, f"Version {info.tag} ist verfügbar", )
        try:
            try:
                answer = await self.main_window.dialog(toga.QuestionDialog(title, text))
            except AttributeError:      # ältere Toga-Version
                answer = await self.main_window.question_dialog(title, text)
        except Exception:
            self._up_prompting = False
            return
        self._up_prompting = False
        if answer:
            self._up_download(None)
        else:
            self._save_setting("update_dismissed", info.tag)

    def _up_download_latest(self, widget) -> None:
        """Neueste Version installieren, auch wenn die Versionserkennung kein Update meldet."""
        latest = getattr(self, "_latest", None)
        if latest is None:
            self._up_say("Erst nach Updates suchen")
            return
        self._update = latest
        self._up_download(widget)

    def _up_download(self, widget) -> None:
        info = getattr(self, "_update", None)
        if info is None:
            self._up_say("Erst nach einem Update suchen")
            return
        if not android.can_install_packages():
            self._up_say("Bitte erlaube dieser App, Apps zu installieren, und tippe danach erneut")
            android.open_install_settings(self)
            return
        self._download_id = android.start_download(info.apk_url, info.apk_name,
                                                   f"TeamTalk VO Client {info.tag}")
        if self._download_id < 0:
            self._up_say("Download konnte nicht gestartet werden, öffne ihn im Browser")
            android.open_url(info.apk_url)
            return
        self._up_say("Lade Update herunter …")
        self._loop.create_task(self._up_poll())

    async def _up_poll(self) -> None:
        import asyncio
        last = -1
        while True:
            await asyncio.sleep(1.0)
            state, done, total = android.download_state(self._download_id)
            if state == "running" and total > 0:
                pct = int(100 * done / total)
                if pct // 10 != last // 10:
                    last = pct
                    self._up_say(f"Update wird geladen: {pct} %", announce=pct % 25 < 10)
            elif state == "done":
                if android.install_downloaded(self, self._download_id):
                    self._up_say("Download fertig. Die Installation startet.")
                else:
                    self._up_say("Download fertig. Zum Installieren die Benachrichtigung antippen.")
                return
            elif state in ("failed", "unknown"):
                self._up_say("Download fehlgeschlagen, öffne ihn im Browser")
                info = getattr(self, "_update", None)
                if info is not None:
                    android.open_url(info.apk_url)
                return

    # ------------------------------------------------------------------
    # Sicherung, Import, Info
    # ------------------------------------------------------------------

    def _build_backup(self) -> toga.Box:
        self.sw_backup_pw = toga.Switch("Passwörter in die Sicherung aufnehmen", value=True)
        self.bk_passphrase = toga.PasswordInput(
            placeholder="Passwort für die Sicherung (empfohlen, auch zum Wiederherstellen)")
        self.info_box = display("Info", 180)
        self.sw_autoupdate = toga.Switch(
            "Beim Start nach Updates suchen", value=self._setting("auto_update", True),
            on_change=lambda w: self._save_setting("auto_update", bool(w.value)))
        self.up_notes = display("Neuigkeiten der neuen Version", 160)
        self.up_status = status_label()
        self.up_status.text = f"Installiert: {self._up_installed_text()}"
        return column(
            heading("Update"),
            row(self.sw_autoupdate),
            row(button("Nach Update suchen", lambda w: self._up_check(manual=True)),
                button("Herunterladen und installieren", self._up_download)),
            row(button("Neueste Version installieren", self._up_download_latest)),
            self.up_status, self.up_notes,
            heading("Einstellungen sichern"),
            toga.Label("Server, Einstellungen, Lesezeichen, Notizen und gemerkte Nachrichten."),
            row(self.sw_backup_pw),
            toga.Label("Ohne Sicherungspasswort liegen die Server-Passwörter lesbar in der Datei."),
            row(self.bk_passphrase),
            row(button("Sicherung speichern unter …", self._bk_export)),
            row(button("Sicherung wiederherstellen …", self._bk_restore)),
            heading("Info"),
            row(button("Info anzeigen", self._bk_info)),
            self.info_box,
            self.more_status,
        )

    def _bk_export(self, widget) -> None:
        text = core.make_backup(Path(self.paths.data), bool(self.sw_backup_pw.value),
                                  self.bk_passphrase.value or "")
        self._export_text(f"teamtalk_sicherung_{time.strftime('%Y%m%d')}.json", text)

    def _bk_restore(self, widget) -> None:
        def picked(uri):
            if uri is None:
                return
            cache = Path(self.paths.cache) / "restore.json"
            cache.parent.mkdir(parents=True, exist_ok=True)

            def restore():
                try:
                    done = core.restore_backup(Path(self.paths.data), cache.read_text(encoding="utf-8"),
                                              self.bk_passphrase.value or "")
                except (ValueError, OSError) as exc:
                    self._more_say(f"Wiederherstellung fehlgeschlagen: {exc}")
                    return
                self.servers.load()
                self.settings = self._load_settings()
                self.pron.update(self.settings.get("pron_rules", []))
                self.rules.rules = list(self.settings.get("rules", []))
                self._refresh_server_choice()
                self._more_say(f"Wiederhergestellt: {len(done)} Dateien")
            self._copy_in_background(lambda: android.copy_uri_to_file(uri, str(cache)), "", after=restore)
        android.pick_file(self, picked)

    def _bk_info(self, widget) -> None:
        self.info_box.value = "\n".join([
            f"TeamTalk VO Client für Android {self.version}, Build {current_build_tag() or 'Entwicklung'}, {self._up_installed_text()}",
            f"SDK-Version: {self.client.server_version or 'nicht verbunden'}",
            f"Datenordner: {self.paths.data}",
            "Basiert auf dem TeamTalk-5-SDK von BearWare.dk.",
        ])


def current_build_tag() -> str:
    """Release-Tag, den die CI beim Bauen einträgt (fehlt bei Entwicklungsbuilds)."""
    try:
        from ._build import RELEASE
        return RELEASE
    except ImportError:
        return ""


def current_build_time() -> float:
    """Zeitpunkt, an dem die CI diese App gebaut hat (0 bei Entwicklungsbuilds)."""
    try:
        from ._build import BUILT_AT
        return float(BUILT_AT)
    except (ImportError, ValueError):
        return 0.0


def core_root() -> str:
    return "Hauptkanal"
