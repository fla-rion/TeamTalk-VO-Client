"""Bereich „Streaming“ im Reiter Mehr: Webradio, Podcasts, Web-Adressen, Playlist.

Alles wird über das TeamTalk-SDK in den aktuellen Kanal gestreamt (wie beim Desktop-Client).
"""
from __future__ import annotations

import threading
from pathlib import Path

import toga

from . import android, streams
from .more import button, choice, column, heading, row, set_choices, status_label, text_in
from .tt import UserRight

REPEAT_LABELS = {"Wiederholen aus": "aus", "Alle wiederholen": "alle", "Titel wiederholen": "eins"}
SKIP_MS = 10_000


class StreamingMixin:
    def _init_streaming(self) -> None:
        self.queue = streams.Queue(self.settings.get("queue", []))
        self._radio_results: dict = {}
        self._episodes: dict = {}
        self._podcast_title = ""
        self._stream_token = 0
        self._now_title = ""
        self._playing_from_queue = False
        self._pending_from_queue = False

    # ------------------------------------------------------------------
    # Aufbau
    # ------------------------------------------------------------------

    def _build_streaming(self) -> toga.Box:
        self.st_now = status_label()
        self.st_now.text = "Nichts wird gestreamt"
        self.st_repeat = choice("Wiederholen", list(REPEAT_LABELS), on_change=self._st_repeat_changed)
        self.sw_shuffle = toga.Switch("Zufällige Reihenfolge", on_change=self._st_shuffle_changed)

        self.radio_query = text_in("Sender suchen, z. B. Jazz oder Deutschlandfunk")
        self.radio_results = choice("Suchergebnisse")
        self.radio_favs = choice("Radio-Favoriten")
        self.radio_url = text_in("Oder Stream-Adresse eintragen (http…)")

        self.pod_url = text_in("Adresse eines Podcast-Feeds (RSS)")
        self.pod_favs = choice("Podcast-Favoriten")
        self.pod_episodes = choice("Folgen")

        self.web_url = text_in("Seite mit Audio (YouTube, SoundCloud, Twitch, Bandcamp …)")

        self.queue_choice = choice("Playlist")
        return column(
            heading("Wiedergabe"),
            self.st_now,
            row(button("Pause oder Weiter", self._st_pause), button("Stopp", self._st_stop)),
            row(button("10 Sekunden zurück", lambda w: self._st_seek(-SKIP_MS)),
                button("10 Sekunden vor", lambda w: self._st_seek(SKIP_MS))),
            row(button("Vorheriger Titel", self._st_prev), button("Nächster Titel", self._st_next)),
            row(self.sw_shuffle), row(self.st_repeat),
            heading("Webradio"),
            row(self.radio_query),
            row(button("Suchen", self._radio_search)),
            row(self.radio_results),
            row(button("Abspielen", lambda w: self._radio_play(self._radio_results.get(self.radio_results.value or ""))),
                button("Zu Favoriten", self._radio_fav_add),
                button("In Playlist", lambda w: self._radio_enqueue(self._radio_results.get(self.radio_results.value or "")))),
            row(self.radio_favs),
            row(button("Favorit abspielen", lambda w: self._radio_play(self._radio_fav())),
                button("Favorit löschen", self._radio_fav_delete)),
            row(self.radio_url),
            row(button("Adresse abspielen", self._radio_play_url),
                button("In Playlist", self._radio_url_enqueue)),
            heading("Podcasts"),
            row(self.pod_url),
            row(button("Folgen laden", self._pod_load), button("Als Favorit merken", self._pod_fav_add)),
            row(self.pod_favs),
            row(button("Favorit laden", self._pod_fav_load), button("Favorit löschen", self._pod_fav_delete)),
            row(self.pod_episodes),
            row(button("Folge abspielen", self._pod_play), button("In Playlist", self._pod_enqueue)),
            heading("Web-Adressen"),
            toga.Label("YouTube, SoundCloud, Twitch, Bandcamp, Vimeo, Mixcloud. Das Audio wird in den Kanal gestreamt."),
            row(self.web_url),
            row(button("Abspielen", self._web_play), button("In Playlist", self._web_enqueue)),
            heading("Playlist"),
            row(self.queue_choice),
            row(button("Ausgewählten abspielen", self._queue_play),
                button("Entfernen", self._queue_remove)),
            row(button("Nach oben", lambda w: self._queue_move(-1)),
                button("Nach unten", lambda w: self._queue_move(1))),
            row(button("Lokale Datei hinzufügen", self._queue_add_file),
                button("Playlist leeren", self._queue_clear)),
            self.more_status,
        )

    def _refresh_streaming(self) -> None:
        self._rebuild_radio_favs()
        self._rebuild_pod_favs()
        self._rebuild_queue()

    # ------------------------------------------------------------------
    # Wiedergabe-Steuerung
    # ------------------------------------------------------------------

    def _st_ready(self) -> bool:
        if not self._need_right(UserRight.USERRIGHT_TRANSMIT_MEDIAFILE, "Mediendateien senden"):
            return False
        if self.client.my_channel_id <= 0:
            self._more_say("Erst einen Kanal betreten")
            return False
        return True

    def _play_async(self, title: str, kind: str, source: str, from_queue: bool = False) -> None:
        """Adresse im Hintergrund auflösen und dann in den Kanal streamen."""
        if not self._st_ready():
            return
        self._stream_token += 1
        token = self._stream_token
        self._pending_from_queue = from_queue
        self._more_say(f"Lade {title} …")

        def work():
            try:
                if kind == "web":
                    url, found = streams.extract_web_audio_url(source)
                    title2 = found
                elif kind == "file":
                    url, title2 = source, title
                else:
                    url, title2 = streams.resolve_stream_url(source, android.http_get), title
            except Exception as exc:
                self._loop.call_soon_threadsafe(self._more_say, f"{title}: {exc}")
                return
            self._loop.call_soon_threadsafe(self._start_stream, token, url, title2)
        threading.Thread(target=work, daemon=True).start()

    def _start_stream(self, token: int, url: str, title: str) -> None:
        if token != self._stream_token:
            return  # inzwischen wurde etwas anderes gewählt
        if self.client.streaming:
            self.client.stop_stream()
        if self.client.stream_file(url):
            self._playing_from_queue = self._pending_from_queue
            self._now_title = title
            self.st_now.text = f"Streame: {title}"
            self._more_say(f"Streame {title}")
        else:
            self._more_say(f"Streaming von {title} nicht möglich")

    def _play_item(self, item) -> None:
        if item is not None:
            self._play_async(item.title, item.kind, item.source, from_queue=True)

    def _st_pause(self, widget) -> None:
        if not self.client.streaming:
            self._more_say("Es läuft kein Streaming")
            return
        pause = not self.client.stream_paused
        if self.client.update_stream(pause, self.client.stream_elapsed):
            self._more_say("Pausiert" if pause else "Weiter")
        else:
            self._more_say("Pause bei diesem Stream nicht möglich")

    def _st_seek(self, delta: int) -> None:
        if not self.client.streaming or self.client.stream_duration <= 0:
            self._more_say("Springen ist nur bei Dateien und Podcasts möglich")
            return
        target = min(max(0, self.client.stream_elapsed + delta), max(0, self.client.stream_duration - 1000))
        if self.client.update_stream(self.client.stream_paused, target):
            self._more_say(f"Position {streams.format_ms(target)} von {streams.format_ms(self.client.stream_duration)}")

    def _st_stop(self, widget) -> None:
        self._stream_token += 1
        self.client.stop_stream()
        self.st_now.text = "Nichts wird gestreamt"
        self._more_say("Streaming beendet")

    def _st_next(self, widget) -> None:
        item = self.queue.next(finished=False)
        if item is None:
            self._more_say("Ende der Playlist")
            return
        self._rebuild_queue()
        self._play_item(item)

    def _st_prev(self, widget) -> None:
        item = self.queue.previous()
        if item is None:
            self._more_say("Die Playlist ist leer")
            return
        self._rebuild_queue()
        self._play_item(item)

    def _st_repeat_changed(self, widget) -> None:
        self.queue.repeat = REPEAT_LABELS.get(widget.value or "", "aus")

    def _st_shuffle_changed(self, widget) -> None:
        self.queue.shuffle = bool(widget.value)

    def _stream_finished(self) -> None:
        """Titel ist zu Ende: nächsten aus der Playlist spielen."""
        if not getattr(self, "_playing_from_queue", False):
            return
        item = self.queue.next(finished=True)
        if item is None:
            self.st_now.text = "Playlist beendet"
            return
        self._rebuild_queue()
        self._play_item(item)

    # ------------------------------------------------------------------
    # Radio
    # ------------------------------------------------------------------

    def _radio_search(self, widget) -> None:
        query = (self.radio_query.value or "").strip()
        if not query:
            self._more_say("Bitte einen Suchbegriff eingeben")
            return
        self._more_say("Suche Sender …")

        def work():
            try:
                stations = streams.parse_stations(android.http_get(streams.radio_search_url(query)))
            except Exception as exc:
                self._loop.call_soon_threadsafe(self._more_say, f"Suche fehlgeschlagen: {exc}")
                return
            self._loop.call_soon_threadsafe(self._radio_found, stations)
        threading.Thread(target=work, daemon=True).start()

    def _radio_found(self, stations) -> None:
        labels = {}
        for s in stations:
            label = s.label if s.label not in labels else f"{s.label} ({len(labels)})"
            labels[label] = s
        self._radio_results = labels
        set_choices(self.radio_results, list(labels))
        self._more_say(f"{len(labels)} Sender gefunden" if labels else "Keine Sender gefunden")

    def _radio_play(self, station) -> None:
        if station is None:
            self._more_say("Kein Sender ausgewählt")
            return
        self._play_async(station.name, "url", station.url)

    def _radio_enqueue(self, station) -> None:
        if station is not None:
            self._queue_add(station.name, station.url, "url")

    def _radio_fav_add(self, widget) -> None:
        s = self._radio_results.get(self.radio_results.value or "")
        if s is None:
            self._more_say("Erst einen Sender suchen und auswählen")
            return
        favs = [f for f in self.settings.get("radio_favs", []) if f["url"] != s.url]
        favs.append({"name": s.name, "url": s.url})
        self._save_setting("radio_favs", favs)
        self._rebuild_radio_favs()
        self._more_say(f"{s.name} zu den Favoriten hinzugefügt")

    def _rebuild_radio_favs(self) -> None:
        self._radio_fav_map = {f["name"]: streams.Station(f["name"], f["url"])
                               for f in self.settings.get("radio_favs", [])}
        set_choices(self.radio_favs, list(self._radio_fav_map))

    def _radio_fav(self):
        return self._radio_fav_map.get(self.radio_favs.value or "")

    def _radio_fav_delete(self, widget) -> None:
        s = self._radio_fav()
        if s is not None:
            self._save_setting("radio_favs", [f for f in self.settings.get("radio_favs", [])
                                              if f["url"] != s.url])
            self._rebuild_radio_favs()

    def _radio_play_url(self, widget) -> None:
        url = (self.radio_url.value or "").strip()
        if streams.is_url(url):
            self._play_async(url, "web" if streams.is_web_video(url) else "url", url)
        else:
            self._more_say("Das ist keine gültige Adresse")

    def _radio_url_enqueue(self, widget) -> None:
        url = (self.radio_url.value or "").strip()
        if streams.is_url(url):
            self._queue_add(url, url, "web" if streams.is_web_video(url) else "url")
        else:
            self._more_say("Das ist keine gültige Adresse")

    # ------------------------------------------------------------------
    # Podcasts
    # ------------------------------------------------------------------

    def _pod_load(self, widget) -> None:
        url = (self.pod_url.value or "").strip()
        if not streams.is_url(url):
            self._more_say("Bitte die Adresse des Feeds eingeben")
            return
        self._more_say("Lade Folgen …")

        def work():
            try:
                title, episodes = streams.parse_rss(android.http_get(url))
            except Exception as exc:
                self._loop.call_soon_threadsafe(self._more_say, f"Feed nicht ladbar: {exc}")
                return
            self._loop.call_soon_threadsafe(self._pod_loaded, title, episodes)
        threading.Thread(target=work, daemon=True).start()

    def _pod_loaded(self, title: str, episodes) -> None:
        self._podcast_title = title
        labels = {}
        for e in episodes:
            label = e.label if e.label not in labels else f"{e.label} ({len(labels)})"
            labels[label] = e
        self._episodes = labels
        set_choices(self.pod_episodes, list(labels))
        self._more_say(f"{title}: {len(labels)} Folgen" if labels else "Keine Folgen gefunden")

    def _pod_selected(self):
        return self._episodes.get(self.pod_episodes.value or "")

    def _pod_play(self, widget) -> None:
        e = self._pod_selected()
        if e is None:
            self._more_say("Keine Folge ausgewählt")
            return
        self._play_async(e.title, "url", e.url)

    def _pod_enqueue(self, widget) -> None:
        e = self._pod_selected()
        if e is not None:
            self._queue_add(e.title, e.url, "url")

    def _pod_fav_add(self, widget) -> None:
        url = (self.pod_url.value or "").strip()
        if not streams.is_url(url):
            self._more_say("Erst die Adresse eines Feeds eintragen")
            return
        favs = [f for f in self.settings.get("podcast_favs", []) if f["url"] != url]
        favs.append({"name": self._podcast_title or url, "url": url})
        self._save_setting("podcast_favs", favs)
        self._rebuild_pod_favs()
        self._more_say("Podcast gemerkt")

    def _rebuild_pod_favs(self) -> None:
        self._pod_fav_map = {f["name"]: f["url"] for f in self.settings.get("podcast_favs", [])}
        set_choices(self.pod_favs, list(self._pod_fav_map))

    def _pod_fav_load(self, widget) -> None:
        url = self._pod_fav_map.get(self.pod_favs.value or "")
        if url:
            self.pod_url.value = url
            self._pod_load(None)

    def _pod_fav_delete(self, widget) -> None:
        url = self._pod_fav_map.get(self.pod_favs.value or "")
        if url:
            self._save_setting("podcast_favs", [f for f in self.settings.get("podcast_favs", [])
                                                if f["url"] != url])
            self._rebuild_pod_favs()

    # ------------------------------------------------------------------
    # Web-Adressen
    # ------------------------------------------------------------------

    def _web_play(self, widget) -> None:
        url = (self.web_url.value or "").strip()
        if streams.is_url(url):
            self._play_async(url, "web", url)
        else:
            self._more_say("Das ist keine gültige Adresse")

    def _web_enqueue(self, widget) -> None:
        url = (self.web_url.value or "").strip()
        if streams.is_url(url):
            self._queue_add(url, url, "web")

    # ------------------------------------------------------------------
    # Playlist
    # ------------------------------------------------------------------

    def _queue_add(self, title: str, source: str, kind: str) -> None:
        self.queue.add(title, source, kind)
        self._save_queue()
        self._rebuild_queue()
        self._more_say(f"{title} zur Playlist hinzugefügt")

    def _save_queue(self) -> None:
        self._save_setting("queue", self.queue.to_json())

    def _rebuild_queue(self) -> None:
        labels = self.queue.labels()
        self._queue_map = {}
        out = []
        for i, label in enumerate(labels):
            label = f"{i + 1}. {label}"
            self._queue_map[label] = i
            out.append(label)
        if hasattr(self, "queue_choice"):
            set_choices(self.queue_choice, out)

    def _queue_index(self):
        return getattr(self, "_queue_map", {}).get(self.queue_choice.value or "")

    def _queue_play(self, widget) -> None:
        i = self._queue_index()
        item = self.queue.jump(i) if i is not None else None
        if item is None:
            self._more_say("Kein Titel ausgewählt")
            return
        self._rebuild_queue()
        self._play_item(item)

    def _queue_remove(self, widget) -> None:
        i = self._queue_index()
        if i is not None:
            self.queue.remove(i)
            self._save_queue()
            self._rebuild_queue()

    def _queue_move(self, delta: int) -> None:
        i = self._queue_index()
        if i is not None:
            new = self.queue.move(i, delta)
            self._save_queue()
            self._rebuild_queue()
            self._more_say(f"Platz {new + 1}")

    def _queue_clear(self, widget) -> None:
        self.queue.clear()
        self._save_queue()
        self._rebuild_queue()

    def _queue_add_file(self, widget) -> None:
        def picked(uri):
            if uri is None:
                return
            name = android.display_name(uri)
            folder = Path(self.paths.data) / "playlist_files"
            folder.mkdir(parents=True, exist_ok=True)
            local = str(folder / name)
            self._copy_in_background(
                lambda: android.copy_uri_to_file(uri, local), "",
                after=lambda: self._queue_add(name, local, "file"))
        android.pick_file(self, picked)
