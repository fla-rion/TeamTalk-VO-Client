"""Tests für die reine Python-Logik der Android-App (src/teamtalk_vo/core.py)."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from teamtalk_vo import core


def test_chat_history_roundtrip_search_export(tmp_path):
    h = core.ChatHistory(tmp_path)
    h.append("srv:1", "Anna: Hallo Welt", "channel")
    h.append("srv:1", "Bob: tschüss", "channel")
    h.append("srv:1", "Privat von Anna: geheim", "private", partner="Anna")
    assert len(h.load("srv:1")) == 2
    assert [e["text"] for e in h.search("srv:1", "hallo")] == ["Anna: Hallo Welt"]
    assert h.partners("srv:1") == ["Anna"]
    assert "geheim" in h.export_text("srv:1", "Anna")
    h.clear("srv:1")
    assert h.load("srv:1") == []


def test_chat_history_limit(tmp_path):
    h = core.ChatHistory(tmp_path)
    for i in range(core.MAX_HISTORY + 20):
        h.append("s", f"m{i}", "channel")
    entries = h.load("s")
    assert len(entries) == core.MAX_HISTORY and entries[-1]["text"] == f"m{core.MAX_HISTORY + 19}"


def test_saved_messages_dedupe_and_expiry(tmp_path):
    p = tmp_path / "s.json"
    s = core.SavedMessages(p)
    assert s.add("hi", "x") and not s.add("hi", "x") and not s.add("  ")
    old = [{"text": "alt", "timestamp": time.time() - 40 * 86400, "server": ""}]
    core.write_json(p, old + s.items)
    assert [m["text"] for m in core.SavedMessages(p).items] == ["hi"]


def test_notes_bookmarks_session(tmp_path):
    n = core.ChannelNotes(tmp_path / "n.json")
    n.set("s", "/a/", "Notiz")
    assert core.ChannelNotes(tmp_path / "n.json").get("s", "/a/") == "Notiz"
    n.set("s", "/a/", " ")
    assert n.get("s", "/a/") == ""
    b = core.Bookmarks(tmp_path / "b.json")
    for i in range(12):
        b.add(f"b{i}", "s", "/x/")
    assert len(b.items) == core.Bookmarks.MAX
    assert not b.add("", "s", "/")
    h = core.SessionHistory(tmp_path / "h.json")
    h.log("connect", "Verbunden", server="s")
    assert "Verbunden" in h.lines()[0] and "Verbunden" in h.export_text()


def test_pronunciation():
    p = core.Pronunciation([
        {"find": "tt", "replace": "Team Talk", "whole_word": True},
        {"find": r"\d+", "replace": "Zahl", "use_regex": True},
        {"find": "(kaputt", "replace": "x", "use_regex": True},
        {"find": "aus", "replace": "an", "enabled": False}])
    assert p.apply("TT mit 42 aus") == "Team Talk mit Zahl aus"
    assert p.apply("attt") == "attt"


def test_notification_rules_specificity():
    r = core.NotificationRules([
        {"event": "", "scope": "global", "action": "tts"},
        {"event": "chat_message", "scope": "channel", "value": "Lobby", "action": "none"},
        {"event": "chat_message", "scope": "user", "value": "Anna", "action": "both"},
        {"event": "chat_message", "scope": "global", "keyword": "dringend", "action": "sound"}])
    assert r.action("user_join") == "tts"
    assert r.action("chat_message", channel="lobby") == "none"
    assert r.action("chat_message", channel="Lobby", user="anna") == "both"
    assert r.action("chat_message", message="Das ist DRINGEND") == "sound"
    assert r.allow_tts("user_join") and not r.allow_sound("user_join")
    assert core.NotificationRules().action("x") == "both"
    assert "Stumm" in core.rule_label({"event": "chat_message", "scope": "user", "value": "A",
                                       "action": "none"})


def test_watcher_autoreply_mute():
    assert core.watched(["anna"], "Anna") and core.watched(["x", "bob"], "", "BOB")
    assert not core.watched([], "Anna") and not core.watched([" "], "")
    a = core.AutoReply()
    assert not a.should_reply(1, True, False, now=0)
    assert a.should_reply(1, True, True, now=1000)
    assert not a.should_reply(1, True, True, now=1100)
    assert a.should_reply(1, True, True, now=1400)
    assert core.in_window("12:30", "12:00", "13:00") and not core.in_window("13:00", "12:00", "13:00")
    assert core.in_window("23:30", "22:00", "06:00") and core.in_window("05:00", "22:00", "06:00")
    assert core.muted_by_schedule([{"start": "08:00", "end": "09:00"}], "08:30")
    assert core.muted_by_schedule([{"start": "08:00", "end": "09:00"}], "10:00") is None
    assert core.parse_time("7:05") == "07:05" and core.parse_time("25:00") is None
    assert core.parse_time("abc") is None


def test_talk_time():
    t = core.TalkTime()
    t.update(1, "Anna", True, 0)
    t.update(1, "Anna", False, 30)
    t.update(2, "Bob", True, 40)
    t.update(1, "Anna", True, 50)
    lines = t.lines(60)
    assert lines[0].startswith("Anna, 40 Sek.") and "2 Wortmeldungen" in lines[0]
    assert lines[1].startswith("Bob, 20 Sek.") and "1 Wortmeldung" in lines[1]
    assert core.format_duration(125) == "2 Min. 5 Sek." and core.format_duration(7300) == "2 Std. 1 Min."


def test_macro():
    assert core.expand_macro("Hi {user} in {channel} {unbekannt}", user="A", channel="L") == \
        "Hi A in L {unbekannt}"


def test_tt_url_and_xml():
    s = core.parse_tt_url("tt://example.org?tcpport=1234&encrypted=1&username=u&password=p&channel=/a/&chanpasswd=c")
    assert (s.host, s.tcp_port, s.udp_port, s.encrypted, s.username, s.channel, s.channel_password) == \
        ("example.org", 1234, 1234, True, "u", "/a/", "c")
    assert core.parse_tt_url("http://x") is None and core.parse_tt_url("tt://") is None
    url = core.build_tt_url(s)
    again = core.parse_tt_url(url)
    assert again.host == s.host and again.channel == "/a/" and again.encrypted
    xml = ("<teamtalk><host><name>Mein</name><address>h.de</address><tcpport>11</tcpport>"
           "<encrypted>true</encrypted><auth><username>x</username><nickname>N</nickname></auth>"
           "<join><channel>/q/</channel></join><joincode>abc</joincode></host></teamtalk>")
    p = core.parse_server_text(xml)
    assert (p.name, p.host, p.tcp_port, p.udp_port, p.encrypted, p.nickname, p.channel, p.join_code) == \
        ("Mein", "h.de", 11, 11, True, "N", "/q/", "abc")
    assert core.parse_server_text("<teamtalk/>") is None
    assert core.parse_server_text("<kaputt") is None and core.parse_server_text("text") is None


def test_join_code():
    assert core.looks_like_join_code("abc123") and not core.looks_like_join_code("tt://x")
    assert not core.looks_like_join_code("a b") and not core.looks_like_join_code("")
    xml = b"<teamtalk><host><address>j.de</address></host></teamtalk>"
    got = core.resolve_join_code("Code1", fetch=lambda url: (xml if "joincode=Code1" in url else b""))
    assert got.host == "j.de" and got.join_code == "Code1"
    assert core.resolve_join_code("x1", fetch=lambda u: b"<teamtalk/>") is None
    with pytest.raises(core.JoinCodeError):
        core.resolve_join_code("x1", fetch=lambda u: b"Fehler")
    def boom(u):
        raise OSError("offline")
    with pytest.raises(core.JoinCodeError):
        core.resolve_join_code("x1", fetch=boom)


def test_backup_roundtrip(tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    core.write_json(src / "servers.json", [{"name": "S", "host": "h", "password": "geheim"}])
    core.write_json(src / "settings.json", {"volume": 70})
    plain = json.loads(core.make_backup(src, include_passwords=False))
    assert plain["files"]["servers.json"][0]["password"] == ""
    full = core.make_backup(src)
    assert "geheim" in full
    done = core.restore_backup(dst, full)
    assert "servers.json" in done and core.read_json(dst / "settings.json", {})["volume"] == 70
    with pytest.raises(ValueError):
        core.restore_backup(dst, "kein json")


def test_updater_picks_newest_android_release():
    def rel(tag, asset=True, draft=False):
        return {"tag_name": tag, "name": tag, "published_at": "2026-12-01T10:00:00Z", "body": "n",
                "draft": draft, "prerelease": False,
                "assets": [{"name": f"TeamTalk-VO-Client-{tag[1:]}-android.apk", "size": 5,
                            "browser_download_url": f"https://x/{tag}.apk"}] if asset else
                          [{"name": "x.dmg", "size": 1, "browser_download_url": "u"}]}
    data = json.dumps([rel("v11.9.0", asset=False), rel("v11.4.0"), rel("v11.10.0"),
                       rel("v12.0.0", draft=True)])
    info = core.newest_android_release(data)
    assert info.tag == "v11.10.0" and info.apk_url.endswith("v11.10.0.apk") and info.size == 5
    assert core.update_available("v11.4.0", info) and not core.update_available("v11.10.0", info)
    assert not core.update_available("", info) and not core.update_available("v1", None)
    assert core.check_for_update("v11.4.0", lambda url: data).tag == "v11.10.0"
    assert core.check_for_update("v11.10.0", lambda url: data) is None
    assert core.newest_android_release("kaputt") is None
    assert core.newest_android_release(json.dumps([rel("v1.0.0", asset=False)])) is None


def test_shortcuts():
    assert core.find_shortcut(62, core.KEY_CTRL) == "ptt"
    assert core.find_shortcut(62, 0) is None
    assert core.find_shortcut(62, core.KEY_CTRL | 0x100000) == "ptt"  # Num-Lock stört nicht
    assert core.find_shortcut(19, core.KEY_CTRL) == "volume_up"
    assert core.find_shortcut(19, core.KEY_CTRL | core.KEY_SHIFT) == "gain_up"
    assert core.find_shortcut(8, core.KEY_CTRL) == "tab_1" and core.find_shortcut(8, core.KEY_ALT) == "bookmark_1"
    assert core.find_shortcut(85, 0) == "stream_pause" and core.find_shortcut(131, 0) == "help"
    assert core.find_shortcut(29, core.KEY_CTRL) is None  # Strg+A ist nicht belegt
    # jede Kombination ist eindeutig
    seen = {(k, tuple(sorted(m))) for k, m, _, _ in core.SHORTCUTS}
    assert len(seen) == len(core.SHORTCUTS)
    assert "Strg plus Leertaste: Sprechen (halten oder umschalten)" in core.shortcut_help()


def test_sync_payload_roundtrip():
    servers = [{"name": "A", "host": "a.de", "tcp_port": 1, "udp_port": 1, "password": "geheim",
                "channel_password": "x", "join_code": "jc", "nickname": "N"}]
    settings = {"rules": [{"event": "chat_message", "action": "none"}],
                "pron_rules": [{"find": "tt", "replace": "Team Talk"},
                               {"find": "x+", "replace": "y", "use_regex": True}],
                "status_templates": ["Mittag"]}
    pl = core.build_sync_payload("dev", settings, servers, now=100.0)
    assert pl["version"] == 1 and pl["sender_id"] == "dev" and pl["timestamp"] == 100.0
    assert "password" not in json.dumps(core.seal_payload(pl, bytes(32))["server_profiles"]) and pl["server_profiles"][0]["joincode"] == "jc"
    assert pl["tts"]["pronunciation_dict"] == {"tt": "Team Talk"}
    assert "channel_bookmarks" not in pl  # nichts Vorhandenes → nichts senden
    empty = core.build_sync_payload("dev", {}, [], now=1.0)
    assert set(empty) == {"version", "sender_id", "timestamp", "what"}
    off = core.build_sync_payload("dev", settings, servers, what={"notifications": True}, now=1.0)
    assert "server_profiles" not in off and "notifications" in off

    other_settings, other_servers = {}, [{"host": "a.de", "tcp_port": 1, "password": "mein"}]
    desktop = {"server_profiles": [{"host": "a.de", "tcp_port": 1, "name": "dup", "password": "böse"},
                                   {"host": "b.de", "tcp_port": "5", "name": "B", "client_name": "TT",
                                    "joincode": "j", "elevenlabs_api_key": "KEY"}, {"name": "ohne host"}],
               "notifications": {"notification_rules": [{"event": "", "action": "tts"}]},
               "tts": {"pronunciation_dict": {"vo": "VoiceOver"}},
               "channel_bookmarks": [{"name": "k", "channel_id": 3, "server_key": "s"}],
               "status_templates": ["Weg", 5]}
    changes = core.apply_sync_payload(desktop, other_settings, other_servers)
    assert len(other_servers) == 2 and other_servers[0]["password"] == "mein"
    assert other_servers[1] == {"name": "B", "host": "b.de", "tcp_port": 5, "udp_port": 5,
                                "client_name": "TT", "join_code": "j"}
    assert other_settings["rules"][0]["action"] == "tts" and other_settings["pron_rules"][0]["find"] == "vo"
    assert other_settings["desktop_bookmarks"][0]["channel_id"] == 3
    assert other_settings["status_templates"] == ["Weg", "5"] and len(changes) == 5
    # Doppeltes Anwenden fügt nichts hinzu
    core.apply_sync_payload(desktop, other_settings, other_servers)
    assert len(other_servers) == 2 and len(other_settings["pron_rules"]) == 1


def test_encrypted_backup_and_sync_secrets(tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    core.write_json(src / "servers.json", [{"name": "S", "host": "h", "password": "geheim"}])
    text = core.make_backup(src, passphrase="pw123")
    assert "geheim" not in text and core.backup_is_encrypted(text)
    with pytest.raises(ValueError):
        core.restore_backup(dst, text)
    with pytest.raises(ValueError):
        core.restore_backup(dst, text, "falsch")
    core.restore_backup(dst, text, "pw123")
    assert core.read_json(dst / "servers.json", [])[0]["password"] == "geheim"

    secret = bytes(range(32))
    servers = [{"name": "S", "host": "h", "tcp_port": 10333, "password": "geheim", "channel_password": "kk"}]
    wire = core.seal_payload(core.build_sync_payload("dev", {}, servers), secret)
    assert "geheim" not in json.dumps(wire) and "secret_enc" in wire["server_profiles"][0]
    got = core.unseal_payload(wire, secret)
    local = [{"name": "S", "host": "h", "tcp_port": 10333, "password": ""}]
    changes = core.apply_sync_payload(got, {}, local)
    assert local[0]["password"] == "geheim" and local[0]["channel_password"] == "kk" and changes
    other = core.unseal_payload(wire, bytes(32))
    assert "_secrets" not in other["server_profiles"][0] or not other["server_profiles"][0].get("_secrets")


def test_update_detection_by_tag_and_build_time():
    info = core.UpdateInfo("v11.5.0", "n", "2026-12-17", "", "a-android.apk", "u", 1,
                           core.parse_iso_utc("2026-12-17T10:00:00Z"))
    assert core.update_available("v11.4.0", info)
    assert not core.update_available("v11.5.0", info)
    assert not core.update_available("v12.0.0", info)
    old_build = core.parse_iso_utc("2026-12-16T10:00:00Z")
    new_build = core.parse_iso_utc("2026-12-18T10:00:00Z")
    assert core.update_available("test-build", info, old_build)      # Testbuild älter als Release
    assert not core.update_available("test-build", info, new_build)
    assert not core.update_available("", info)                       # nichts bekannt: kein Alarm
    assert not core.update_available("v11.4.0", None)


def test_version_code_grows_with_tag():
    codes = [core.version_code_for(t) for t in ("v1.7.0", "v11.4.0", "v11.5.0", "v11.5.1", "v12.0.0")]
    assert codes == sorted(codes) and len(set(codes)) == len(codes)
    assert core.version_code_for("v11.5.0") == 1_105_000_000 < 2_100_000_000
    assert "Testbuild" in core.describe_version("test-build", 0, "1.7.0")
