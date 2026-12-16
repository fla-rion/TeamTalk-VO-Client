"""Streaming-Quellen für Android: Webradio, Podcasts, Playlist-Warteschlange, Web-Videos.

Reine Logik ohne Java/Toga (testbar). Das TeamTalk-SDK spielt http(s)-Adressen direkt in den
Kanal; hier werden Adressen gefunden (Radio-Verzeichnis, RSS), aufgelöst (.pls/.m3u) und verwaltet.
"""
from __future__ import annotations

import json
import random
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Callable, List, Optional
from urllib.parse import quote, urlparse

RADIO_API = "https://de1.api.radio-browser.info/json/stations/search"
WEB_VIDEO_HOSTS = ("youtube.com", "youtu.be", "soundcloud.com", "twitch.tv", "bandcamp.com",
                   "vimeo.com", "mixcloud.com")


@dataclass
class Station:
    name: str
    url: str
    country: str = ""
    codec: str = ""
    bitrate: int = 0

    @property
    def label(self) -> str:
        extra = ", ".join(x for x in (self.country, self.codec, f"{self.bitrate} kbit" if self.bitrate else "") if x)
        return f"{self.name}" + (f", {extra}" if extra else "")


@dataclass
class Episode:
    title: str
    url: str
    date: str = ""
    duration: str = ""

    @property
    def label(self) -> str:
        return ", ".join(x for x in (self.title, self.date, self.duration) if x)


@dataclass
class QueueItem:
    title: str
    source: str  # Adresse oder lokaler Pfad
    kind: str = "url"  # url, file, web


def is_web_video(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in WEB_VIDEO_HOSTS)


def is_url(text: str) -> bool:
    return bool(re.match(r"^https?://\S+$", (text or "").strip(), re.IGNORECASE))


def parse_playlist(text: str) -> List[str]:
    """Adressen aus .pls oder .m3u (HLS-Manifeste werden nicht aufgelöst)."""
    urls = []
    for line in (text or "").splitlines():
        line = line.strip()
        m = re.match(r"(?i)^File\d+\s*=\s*(\S+)", line)
        if m:
            urls.append(m.group(1))
        elif line and not line.startswith("#") and is_url(line):
            urls.append(line)
    return urls


def resolve_stream_url(url: str, fetch: Callable[[str], str]) -> str:
    """.pls/.m3u zur ersten echten Stream-Adresse auflösen, sonst unverändert."""
    path = urlparse(url).path.lower()
    if path.endswith((".pls", ".m3u")):
        try:
            found = parse_playlist(fetch(url))
        except Exception:
            found = []
        if found:
            return found[0]
    return url


def radio_search_url(query: str, limit: int = 25) -> str:
    return f"{RADIO_API}?name={quote(query.strip())}&limit={limit}&hidebroken=true&order=votes&reverse=true"


def parse_stations(text: str) -> List[Station]:
    try:
        data = json.loads(text)
    except ValueError:
        return []
    out = []
    for s in data if isinstance(data, list) else []:
        url = s.get("url_resolved") or s.get("url")
        if url and s.get("name", "").strip():
            out.append(Station(s["name"].strip(), url, s.get("country", ""),
                               s.get("codec", ""), int(s.get("bitrate") or 0)))
    return out


def parse_rss(text: str, limit: int = 50):
    """(Titel des Podcasts, Folgen) aus einem RSS-Feed."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return "", []
    channel = root.find("channel")
    if channel is None:
        return "", []
    title = (channel.findtext("title") or "").strip()
    episodes = []
    for item in channel.findall("item")[:limit]:
        enclosure = item.find("enclosure")
        if enclosure is None or not enclosure.get("url"):
            continue
        duration = ""
        for child in item:
            if child.tag.endswith("duration") and child.text:
                duration = child.text.strip()
        date = (item.findtext("pubDate") or "").strip()[:16]
        episodes.append(Episode((item.findtext("title") or "Folge").strip(), enclosure.get("url"),
                                date, duration))
    return title, episodes


class Queue:
    """Playlist mit Zufall und Wiederholung."""

    REPEAT = ("aus", "alle", "eins")

    def __init__(self, items: Optional[List[dict]] = None, rng: Optional[random.Random] = None) -> None:
        self.items: List[QueueItem] = [QueueItem(**i) for i in (items or []) if isinstance(i, dict)]
        self.index = -1
        self.shuffle = False
        self.repeat = "aus"
        self._rng = rng or random.Random()
        self._played: List[int] = []

    def to_json(self) -> List[dict]:
        return [i.__dict__.copy() for i in self.items]

    def add(self, title: str, source: str, kind: str = "url") -> None:
        self.items.append(QueueItem(title, source, kind))

    def remove(self, index: int) -> None:
        if 0 <= index < len(self.items):
            self.items.pop(index)
            if index < self.index:
                self.index -= 1
            elif index == self.index:
                self.index = -1
            self._played = [p - (p > index) for p in self._played if p != index]

    def move(self, index: int, delta: int) -> int:
        new = index + delta
        if 0 <= index < len(self.items) and 0 <= new < len(self.items):
            self.items[index], self.items[new] = self.items[new], self.items[index]
            if self.index == index:
                self.index = new
            elif self.index == new:
                self.index = index
            return new
        return index

    def clear(self) -> None:
        self.items, self.index, self._played = [], -1, []

    def current(self) -> Optional[QueueItem]:
        return self.items[self.index] if 0 <= self.index < len(self.items) else None

    def jump(self, index: int) -> Optional[QueueItem]:
        if 0 <= index < len(self.items):
            self.index = index
            self._played.append(index)
            return self.items[index]
        return None

    def next(self, finished: bool = True) -> Optional[QueueItem]:
        """Nächster Titel. finished=True: Titel lief zu Ende (Wiederholen „eins“ greift);
        False: Nutzer hat „Weiter“ gewählt."""
        if not self.items:
            return None
        if finished and self.repeat == "eins" and self.index >= 0:
            return self.jump(self.index)
        if self.shuffle:
            unplayed = [i for i in range(len(self.items)) if i not in self._played]
            if not unplayed:
                if self.repeat != "alle":
                    return None
                self._played = []
                unplayed = list(range(len(self.items)))
            return self.jump(self._rng.choice(unplayed))
        nxt = self.index + 1
        if nxt >= len(self.items):
            if self.repeat != "alle":
                return None
            nxt = 0
        return self.jump(nxt)

    def previous(self) -> Optional[QueueItem]:
        if self.shuffle and len(self._played) >= 2:
            self._played.pop()
            self.index = self._played[-1]
            return self.items[self.index]
        return self.jump(max(0, self.index - 1)) if self.items else None

    def labels(self) -> List[str]:
        return [("▶ " if i == self.index else "") + it.title for i, it in enumerate(self.items)]


def format_ms(ms: int) -> str:
    s = max(0, int(ms)) // 1000
    return f"{s // 60}:{s % 60:02d}" if s < 3600 else f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def extract_web_audio_url(page_url: str) -> tuple:
    """Direkte Audio-Adresse und Titel einer Webseite mit yt-dlp (falls mitgeliefert).

    Blockiert; nur im Hintergrund-Thread aufrufen. Wirft RuntimeError mit lesbarer Meldung."""
    try:
        import yt_dlp  # type: ignore
    except ImportError:
        raise RuntimeError("Web-Streaming ist in diesem Build nicht enthalten")
    opts = {"format": "bestaudio/best", "quiet": True, "no_warnings": True, "noplaylist": True,
            "socket_timeout": 15}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(page_url, download=False)
    except Exception as exc:
        raise RuntimeError(f"Adresse nicht lesbar: {exc}")
    url = info.get("url")
    if not url:
        raise RuntimeError("Keine Audio-Adresse gefunden")
    return url, info.get("title") or page_url
