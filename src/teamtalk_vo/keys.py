"""Tastenkürzel der Hardware-Tastatur (Bluetooth oder USB). Belegung: core.SHORTCUTS."""
from __future__ import annotations

import time

from . import android, core

TAB_NAMES = ["Verbindung", "Kanäle", "Chat", "Audio", "Mehr"]


class KeysMixin:
    def _install_keys(self) -> None:
        self._last_private_sender = 0
        self._ptt_by_key = False
        if not android.install_key_handler(self._on_key):
            self._log("Tastenkürzel nicht verfügbar (Android 9 oder neuer nötig)")

    def _on_key(self, keycode: int, meta: int, action: int, repeat: int) -> bool:
        if not self.settings.get("shortcuts", True):
            return False
        name = core.find_shortcut(keycode, meta)
        if name is None:
            return False
        down = action == android.KEY_ACTION_DOWN
        if name == "ptt":
            self._key_ptt(down, repeat)
            return True
        if not down or repeat:
            return True  # Aktion nur einmal pro Tastendruck, aber Taste verbrauchen
        self._run_action(name)
        return True

    # -- Sprechen: halten oder umschalten ------------------------------------
    def _key_ptt(self, down: bool, repeat: int) -> None:
        hold = self.settings.get("ptt_key_hold", True)
        if hold:
            if down and not repeat and not self._ptt_on:
                self._ptt_by_key = True
                self._with_microphone(lambda: self._set_ptt(True))
            elif not down and self._ptt_by_key:
                self._ptt_by_key = False
                if self._ptt_on:
                    self._set_ptt(False)
        elif down and not repeat:
            self._on_ptt(None)

    # -- Aktionen --------------------------------------------------------------
    def _run_action(self, name: str) -> None:
        if name.startswith("tab_"):
            idx = int(name[4:]) - 1
            self.tabs.current_tab = TAB_NAMES[idx]
            android.announce(TAB_NAMES[idx])
        elif name.startswith("bookmark_"):
            self._key_bookmark(int(name[9:]) - 1)
        else:
            getattr(self, f"_act_{name}", lambda: None)()

    def _act_mute_all(self) -> None:
        self.sw_mute.value = not self.sw_mute.value
        android.announce("Alle stummgeschaltet" if self.sw_mute.value else "Ton an")

    def _step_slider(self, slider, delta: float, setter, word: str) -> None:
        slider.value = max(0, min(100, float(slider.value) + delta))
        setter(slider)
        android.announce(f"{word} {int(slider.value)} Prozent")

    def _act_volume_up(self) -> None:
        self._step_slider(self.sl_volume, 5, self._on_volume, "Lautstärke")

    def _act_volume_down(self) -> None:
        self._step_slider(self.sl_volume, -5, self._on_volume, "Lautstärke")

    def _act_gain_up(self) -> None:
        self._step_slider(self.sl_gain, 5, self._on_gain, "Mikrofonverstärkung")

    def _act_gain_down(self) -> None:
        self._step_slider(self.sl_gain, -5, self._on_gain, "Mikrofonverstärkung")

    def _act_vox(self) -> None:
        self.sw_vox.value = not self.sw_vox.value
        android.announce("Sprachaktivierung " + ("an" if self.sw_vox.value else "aus"))

    def _act_focus_chat(self) -> None:
        self.tabs.current_tab = "Chat"
        try:
            self.chat_input.focus()
        except Exception:
            pass
        android.announce("Chat, Nachricht eingeben")

    def _act_reply(self) -> None:
        uid = self._last_private_sender
        if not uid or uid not in self.client.users:
            android.announce("Niemand hat dir privat geschrieben")
            return
        self._refresh_recipients()
        for label, value in self._recipients.items():
            if value == uid:
                self.recipient_choice.value = label
        self._act_focus_chat()

    def _act_talk_time(self) -> None:
        lines = self.talk.lines(time.time())
        android.announce(("Redezeit: " + "; ".join(lines[:4])) if lines else "Noch keine Redezeit erfasst")

    def _act_status(self) -> None:
        if not self.client.logged_in:
            android.announce("Nicht verbunden")
            return
        ch = self._channel_label(self.client.my_channel_id) if self.client.my_channel_id > 0 else "kein Kanal"
        count = len(self.client.users_in_channel(self.client.my_channel_id))
        mic = "Mikrofon an" if self._ptt_on else "Mikrofon aus"
        android.announce(f"Verbunden mit {self.client.server_name}, Kanal {ch}, {count} Benutzer, {mic}")

    def _act_users(self) -> None:
        users = self.client.users_in_channel(self.client.my_channel_id)
        android.announce(("Im Kanal: " + ", ".join(u.display_name for u in users)) if users else "Niemand im Kanal")

    def _act_leave(self) -> None:
        if self.client.logged_in:
            self.client.leave_channel()

    def _act_stream_pause(self) -> None:
        self._st_pause(None)

    def _act_stream_forward(self) -> None:
        self._st_seek(10_000)

    def _act_stream_back(self) -> None:
        self._st_seek(-10_000)

    def _act_stream_next(self) -> None:
        self._st_next(None)

    def _act_stream_prev(self) -> None:
        self._st_prev(None)

    def _act_stream_stop(self) -> None:
        self._st_stop(None)

    def _act_chat_search(self) -> None:
        self.tabs.current_tab = "Mehr"
        self.section_choice.value = "Chat-Werkzeuge"
        self._show_section("Chat-Werkzeuge")
        try:
            self.cs_query.focus()
        except Exception:
            pass
        android.announce("Chat durchsuchen")

    def _act_record(self) -> None:
        if not self._need_connection():
            return
        if self.client.recording:
            self._md_stop_record(None)
        else:
            self._md_record(None)

    def _act_help(self) -> None:
        android.announce(". ".join(core.shortcut_help()))

    def _key_bookmark(self, index: int) -> None:
        marks = self.bookmarks.for_server(self._server_key())
        if index >= len(marks):
            android.announce(f"Lesezeichen {index + 1} nicht gesetzt")
            return
        cid = self.client.channel_id_for_path(marks[index]["path"])
        if cid and self.client.logged_in:
            self.client.join_channel(cid)
            android.announce(f"Lesezeichen {marks[index]['name']}")
