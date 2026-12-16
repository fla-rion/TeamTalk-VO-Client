"""Tests für src/teamtalk_vo/streams.py (Radio, Podcasts, Playlist-Warteschlange)."""
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from teamtalk_vo import streams


def test_playlist_parsing_and_resolving():
    pls = "[playlist]\nFile1=http://a.example/live.mp3\nTitle1=A\nFile2=http://b.example/x\n"
    m3u = "#EXTM3U\n#EXTINF:-1,Sender\nhttp://c.example/stream\n"
    assert streams.parse_playlist(pls) == ["http://a.example/live.mp3", "http://b.example/x"]
    assert streams.parse_playlist(m3u) == ["http://c.example/stream"]
    assert streams.resolve_stream_url("http://x/s.pls", lambda u: pls) == "http://a.example/live.mp3"
    assert streams.resolve_stream_url("http://x/s.mp3", lambda u: 1 / 0) == "http://x/s.mp3"
    assert streams.resolve_stream_url("http://x/s.m3u", lambda u: 1 / 0) == "http://x/s.m3u"


def test_url_helpers():
    assert streams.is_url("https://a.b/c") and not streams.is_url("ftp://a") and not streams.is_url("a b")
    assert streams.is_web_video("https://www.youtube.com/watch?v=1")
    assert streams.is_web_video("https://youtu.be/1") and not streams.is_web_video("https://example.com/y")
    assert "name=Jazz%20FM" in streams.radio_search_url("Jazz FM")


def test_stations_and_rss():
    data = json.dumps([{"name": " Eins ", "url_resolved": "http://s/1", "country": "DE",
                        "codec": "MP3", "bitrate": 128}, {"name": "", "url": "x"}, {"name": "Zwei"}])
    st = streams.parse_stations(data)
    assert len(st) == 1 and st[0].label == "Eins, DE, MP3, 128 kbit"
    assert streams.parse_stations("kaputt") == []
    rss = ('<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel><title>Pod</title>'
           '<item><title>F1</title><pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate>'
           '<enclosure url="http://p/1.mp3"/><itunes:duration>12:00</itunes:duration></item>'
           '<item><title>ohne Audio</title></item></channel></rss>')
    title, eps = streams.parse_rss(rss)
    assert title == "Pod" and len(eps) == 1 and eps[0].url == "http://p/1.mp3"
    assert eps[0].duration == "12:00" and "F1" in eps[0].label
    assert streams.parse_rss("<kaputt") == ("", [])


def test_queue_order_repeat_shuffle():
    q = streams.Queue(rng=random.Random(1))
    for n in "abc":
        q.add(n, f"http://x/{n}")
    assert q.next().title == "a" and q.next().title == "b" and q.next().title == "c"
    assert q.next() is None
    q.repeat = "alle"
    assert q.next().title == "a"
    q.repeat = "eins"
    assert q.next(finished=True).title == "a" and q.next(finished=False).title == "b"
    assert q.previous().title == "a"
    q.shuffle, q.repeat = True, "aus"
    q._played = []
    seen = {q.next().title for _ in range(3)}
    assert seen == {"a", "b", "c"} and q.next() is None


def test_queue_edit_and_persist():
    q = streams.Queue()
    for n in "abc":
        q.add(n, n, "file")
    q.jump(1)
    assert q.move(1, 1) == 2 and q.current().title == "b" and [i.title for i in q.items] == ["a", "c", "b"]
    assert q.move(0, -1) == 0
    q.remove(0)
    assert q.current().title == "b" and q.index == 1
    again = streams.Queue(q.to_json())
    assert [i.title for i in again.items] == ["c", "b"] and again.items[0].kind == "file"
    assert q.labels()[1].startswith("▶ ")
    q.clear()
    assert q.next() is None and q.current() is None


def test_format_ms():
    assert streams.format_ms(65000) == "1:05" and streams.format_ms(3725000) == "1:02:05"
