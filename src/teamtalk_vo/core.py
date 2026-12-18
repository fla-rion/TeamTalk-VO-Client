"""Reine Python-Logik der Android-App (ohne Java/Toga, daher auf jedem Rechner testbar).

Portierung der Desktop-Module: Chat-Verlauf, gespeicherte Nachrichten, Kanalnotizen,
Sitzungsverlauf, Aussprache-Wörterbuch, Benachrichtigungsregeln, Nutzerwatcher,
Auto-Antwort, Stumm-Zeitplan, Redezeit-Statistik, Kanal-Lesezeichen, Makros,
tt://-Links, .tt-Dateien, Beitrittscodes und Einstellungs-Sicherung.
"""
from __future__ import annotations

import base64
import calendar
import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlencode, urlparse

# ----------------------------------------------------------------------
# JSON-Ablage
# ----------------------------------------------------------------------


def read_json(path: Path, default):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def write_json(path: Path, data) -> None:
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", text).strip("_") or "x"


# ----------------------------------------------------------------------
# Chat-Verlauf (Kanal und privat), Suche, Export
# ----------------------------------------------------------------------

MAX_HISTORY = 500


class ChatHistory:
    def __init__(self, data_dir: Path) -> None:
        self.dir = Path(data_dir) / "chat_history"

    def _path(self, server: str, partner: str = "") -> Path:
        if partner:
            return self.dir / safe_name(server) / "private" / f"{safe_name(partner)}.json"
        return self.dir / safe_name(server) / "channel.json"

    def load(self, server: str, partner: str = "") -> List[dict]:
        return read_json(self._path(server, partner), [])

    def append(self, server: str, text: str, kind: str, partner: str = "") -> None:
        entries = self.load(server, partner)
        entries.append({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "text": text, "kind": kind})
        write_json(self._path(server, partner), entries[-MAX_HISTORY:])

    def clear(self, server: str, partner: str = "") -> None:
        try:
            self._path(server, partner).unlink()
        except OSError:
            pass

    def partners(self, server: str) -> List[str]:
        d = self.dir / safe_name(server) / "private"
        return sorted(p.stem for p in d.glob("*.json")) if d.exists() else []

    def search(self, server: str, query: str, partner: str = "") -> List[dict]:
        q = query.strip().lower()
        if not q:
            return []
        return [e for e in self.load(server, partner) if q in e.get("text", "").lower()]

    def export_text(self, server: str, partner: str = "") -> str:
        return "\n".join(f"[{e.get('ts', '')}] {e.get('text', '')}"
                         for e in self.load(server, partner))


def filter_lines(lines: List[str], query: str) -> List[str]:
    q = query.strip().lower()
    return [l for l in lines if q in l.lower()] if q else list(lines)


# ----------------------------------------------------------------------
# Gespeicherte Nachrichten, Notizen, Sitzungsverlauf, Lesezeichen
# ----------------------------------------------------------------------


class SavedMessages:
    MAX = 500

    def __init__(self, path: Path, max_age_days: int = 30) -> None:
        self.path = Path(path)
        items = read_json(self.path, [])
        cutoff = time.time() - max_age_days * 86400 if max_age_days > 0 else 0
        self.items: List[dict] = [i for i in items if isinstance(i, dict)
                                  and float(i.get("timestamp", 0)) >= cutoff]

    def add(self, text: str, server: str = "") -> bool:
        text = text.strip()
        if not text or any(i["text"] == text and i.get("server") == server for i in self.items):
            return False
        self.items.append({"text": text, "timestamp": time.time(), "server": server})
        self.items = self.items[-self.MAX:]
        write_json(self.path, self.items)
        return True

    def remove(self, index: int) -> None:
        if 0 <= index < len(self.items):
            self.items.pop(index)
            write_json(self.path, self.items)

    def clear(self) -> None:
        self.items = []
        write_json(self.path, self.items)


class ChannelNotes:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.notes: Dict[str, str] = {str(k): str(v) for k, v in read_json(self.path, {}).items()}

    @staticmethod
    def _key(server: str, channel_path: str) -> str:
        return f"{server}|{channel_path}"

    def get(self, server: str, channel_path: str) -> str:
        return self.notes.get(self._key(server, channel_path), "")

    def set(self, server: str, channel_path: str, text: str) -> None:
        key = self._key(server, channel_path)
        if text.strip():
            self.notes[key] = text
        else:
            self.notes.pop(key, None)
        write_json(self.path, self.notes)


SESSION_LABELS = {
    "connect": "Verbunden", "disconnect": "Getrennt", "channel_join": "Kanal betreten",
    "channel_leave": "Kanal verlassen", "user_login": "Benutzer angemeldet",
    "user_logout": "Benutzer abgemeldet", "kicked": "Hinausgeworfen", "banned": "Gebannt",
    "file_added": "Datei hinzugefügt", "file_removed": "Datei entfernt",
}


class SessionHistory:
    MAX = 2000

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def log(self, kind: str, desc: str, server: str = "", channel: str = "", user: str = "") -> None:
        entries = read_json(self.path, [])
        entry = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "type": kind, "desc": desc}
        for k, v in (("server", server), ("channel", channel), ("user", user)):
            if v:
                entry[k] = v
        entries.append(entry)
        write_json(self.path, entries[-self.MAX:])

    def load(self) -> List[dict]:
        return read_json(self.path, [])

    def lines(self) -> List[str]:
        return [f"{e.get('ts', '')}, {SESSION_LABELS.get(e.get('type', ''), e.get('type', ''))}, "
                f"{e.get('desc', '')}" for e in reversed(self.load())]

    def export_text(self) -> str:
        return "\n".join(reversed(self.lines()))


class Bookmarks:
    MAX = 9

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.items: List[dict] = read_json(self.path, [])

    def add(self, name: str, server: str, channel_path: str) -> bool:
        if len(self.items) >= self.MAX or not name.strip():
            return False
        self.items.append({"name": name.strip(), "server": server, "path": channel_path})
        write_json(self.path, self.items)
        return True

    def remove(self, index: int) -> None:
        if 0 <= index < len(self.items):
            self.items.pop(index)
            write_json(self.path, self.items)

    def for_server(self, server: str) -> List[dict]:
        return [b for b in self.items if not b.get("server") or b["server"] == server]


# ----------------------------------------------------------------------
# Aussprache-Wörterbuch (TTS)
# ----------------------------------------------------------------------


class Pronunciation:
    """Regeln: {find, replace, whole_word, use_regex, case_sensitive, enabled}."""

    def __init__(self, rules: Optional[List[dict]] = None) -> None:
        self.update(rules or [])

    def update(self, rules: List[dict]) -> None:
        self.rules = [r for r in rules if isinstance(r, dict)]
        self._compiled = []
        for r in self.rules:
            find = str(r.get("find", "")).strip()
            if not find or not r.get("enabled", True):
                continue
            pattern = find if r.get("use_regex") else re.escape(find)
            if not r.get("use_regex") and r.get("whole_word"):
                pattern = r"\b" + pattern + r"\b"
            try:
                flags = 0 if r.get("case_sensitive") else re.IGNORECASE
                self._compiled.append((re.compile(pattern, flags), str(r.get("replace", ""))))
            except re.error:
                pass

    def apply(self, text: str) -> str:
        for pattern, replacement in self._compiled:
            try:
                text = pattern.sub(replacement, text)
            except (re.error, IndexError):
                pass
        return text


# ----------------------------------------------------------------------
# Benachrichtigungsregeln
# ----------------------------------------------------------------------

EVENTS = [
    ("user_join", "Benutzer betritt Kanal"), ("user_leave", "Benutzer verlässt Kanal"),
    ("user_login", "Benutzer meldet sich an"), ("user_logout", "Benutzer meldet sich ab"),
    ("chat_message", "Kanalnachricht"), ("private_msg", "Privatnachricht"),
    ("broadcast", "Rundruf"), ("channel_join", "Ich betrete einen Kanal"),
    ("connected", "Verbunden"), ("disconnected", "Getrennt"), ("file", "Dateien"),
]
SCOPES = [("global", "Global"), ("server", "Server"), ("channel", "Kanal"), ("user", "Benutzer")]
ACTIONS = [("both", "Ansage und Ton"), ("tts", "Nur Ansage"), ("sound", "Nur Ton"), ("none", "Stumm")]
_PRIORITY = {s: i for i, (s, _) in enumerate(SCOPES)}


def _label(table, key: str) -> str:
    return dict(table).get(key, key)


class NotificationRules:
    """Spezifischste Regel gewinnt: Benutzer > Kanal > Server > Global."""

    def __init__(self, rules: Optional[List[dict]] = None) -> None:
        self.rules: List[dict] = list(rules or [])

    def action(self, event: str, server: str = "", channel: str = "", user: str = "",
               message: str = "") -> str:
        best, result = -1, "both"
        ctx = {"server": server, "channel": channel, "user": user}
        for rule in self.rules:
            if rule.get("event") and rule["event"] != event:
                continue
            keyword = str(rule.get("keyword", "")).strip().lower()
            if keyword and keyword not in message.lower():
                continue
            scope = rule.get("scope", "global")
            value = str(rule.get("value", "")).strip().lower()
            if scope != "global" and (not value or value != ctx.get(scope, "").strip().lower()):
                continue
            # Bereich zählt am meisten, bei Gleichstand gewinnen Ereignis und Stichwort,
            # danach die spätere Regel.
            score = _PRIORITY.get(scope, 0) * 4 + (2 if rule.get("event") else 0) + (1 if keyword else 0)
            if score >= best:
                best, result = score, rule.get("action", "both")
        return result

    def allow_tts(self, event: str, **ctx) -> bool:
        return self.action(event, **ctx) in ("both", "tts")

    def allow_sound(self, event: str, **ctx) -> bool:
        return self.action(event, **ctx) in ("both", "sound")


def rule_label(rule: dict) -> str:
    parts = [_label(EVENTS, rule.get("event", "")) if rule.get("event") else "Alle Ereignisse"]
    if rule.get("keyword"):
        parts.append(f"Stichwort {rule['keyword']}")
    scope = _label(SCOPES, rule.get("scope", "global"))
    parts.append(f"{scope} {rule['value']}" if rule.get("value") else scope)
    parts.append("→ " + _label(ACTIONS, rule.get("action", "both")))
    return ", ".join(parts)


# ----------------------------------------------------------------------
# Nutzerwatcher, Favoriten, Auto-Antwort, Stumm-Zeitplan
# ----------------------------------------------------------------------


def watched(names: List[str], nickname: str, username: str = "") -> bool:
    wanted = {n.strip().lower() for n in names if n.strip()}
    return bool(wanted & {nickname.strip().lower(), username.strip().lower()} - {""})


class AutoReply:
    COOLDOWN = 300

    def __init__(self) -> None:
        self._last: Dict[int, float] = {}

    def should_reply(self, user_id: int, enabled: bool, away: bool, now: Optional[float] = None) -> bool:
        if not (enabled and away):
            return False
        now = time.time() if now is None else now
        if now - self._last.get(user_id, 0) < self.COOLDOWN:
            return False
        self._last[user_id] = now
        return True

    def reset(self) -> None:
        self._last.clear()


def in_window(now: str, start: str, end: str) -> bool:
    """now/start/end als HH:MM; Fenster über Mitternacht erlaubt."""
    if not (start and end):
        return False
    return start <= now < end if start <= end else (now >= start or now < end)


def muted_by_schedule(schedule: List[dict], now: Optional[str] = None) -> Optional[dict]:
    now = now or time.strftime("%H:%M")
    return next((r for r in schedule if in_window(now, r.get("start", ""), r.get("end", ""))), None)


def parse_time(text: str) -> Optional[str]:
    m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", text or "")
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    return None


# ----------------------------------------------------------------------
# Redezeit-Statistik
# ----------------------------------------------------------------------


def format_duration(seconds: float) -> str:
    total = int(round(max(0.0, seconds)))
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} Std. {minutes} Min."
    if minutes:
        return f"{minutes} Min. {secs} Sek."
    return f"{secs} Sek."


class TalkTime:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._totals: Dict[int, List[float]] = {}
        self._running: Dict[int, float] = {}
        self._names: Dict[int, str] = {}

    def update(self, user_id: int, name: str, talking: bool, now: float) -> None:
        self._names[user_id] = name
        if talking:
            self._running.setdefault(user_id, now)
        else:
            self.stop(user_id, now)

    def stop(self, user_id: int, now: float) -> None:
        start = self._running.pop(user_id, None)
        if start is not None:
            acc = self._totals.setdefault(user_id, [0.0, 0])
            acc[0] += max(0.0, now - start)
            acc[1] += 1

    def lines(self, now: float) -> List[str]:
        totals = {u: list(v) for u, v in self._totals.items()}
        for uid, start in self._running.items():
            acc = totals.setdefault(uid, [0.0, 0])
            acc[0] += max(0.0, now - start)
            acc[1] += 1
        grand = sum(v[0] for v in totals.values())
        rows = sorted(totals.items(), key=lambda kv: -kv[1][0])
        out = []
        for uid, (secs, turns) in rows:
            share = secs / grand * 100 if grand > 0 else 0
            n = "1 Wortmeldung" if turns == 1 else f"{int(turns)} Wortmeldungen"
            out.append(f"{self._names.get(uid, uid)}, {format_duration(secs)}, {share:.0f} %, {n}")
        return out


# ----------------------------------------------------------------------
# Makros (Textbausteine mit Platzhaltern)
# ----------------------------------------------------------------------


def expand_macro(text: str, **ctx) -> str:
    """Platzhalter {user}, {channel}, {server}, {time}, {date}."""
    values = {"time": time.strftime("%H:%M"), "date": time.strftime("%d.%m.%Y"),
              "user": "", "channel": "", "server": ""}
    values.update({k: str(v) for k, v in ctx.items()})
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), text)


# ----------------------------------------------------------------------
# tt://-Links, .tt-Dateien, Beitrittscodes
# ----------------------------------------------------------------------


@dataclass
class ParsedServer:
    name: str = ""
    host: str = ""
    tcp_port: int = 10333
    udp_port: int = 10333
    encrypted: bool = False
    username: str = ""
    password: str = ""
    nickname: str = ""
    channel: str = ""
    channel_password: str = ""
    join_code: str = ""


def _int(value, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _flag(value) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "ja")


def parse_tt_url(url: str) -> Optional[ParsedServer]:
    """tt://host?tcpport=…&udpport=…&encrypted=1&username=…&password=…&channel=…&chanpasswd=…"""
    text = (url or "").strip()
    if not text.lower().startswith("tt://"):
        return None
    parsed = urlparse(text)
    host = parsed.hostname or parsed.netloc.split("?")[0]
    if not host:
        return None
    q = {k.lower(): unquote(v[0]) for k, v in parse_qs(parsed.query).items()}
    tcp = _int(q.get("tcpport"), 10333)
    return ParsedServer(
        name=host, host=host, tcp_port=tcp, udp_port=_int(q.get("udpport"), tcp),
        encrypted=_flag(q.get("encrypted", "")), username=q.get("username", ""),
        password=q.get("password", ""), nickname=q.get("nickname", ""),
        channel=q.get("channel", ""), channel_password=q.get("chanpasswd", ""))


def build_tt_url(s: ParsedServer) -> str:
    query = {"tcpport": s.tcp_port, "udpport": s.udp_port}
    if s.encrypted:
        query["encrypted"] = 1
    for key, value in (("username", s.username), ("password", s.password),
                       ("channel", s.channel), ("chanpasswd", s.channel_password)):
        if value:
            query[key] = value
    return f"tt://{s.host}?{urlencode(query)}"


def parse_tt_xml(text: str, fallback_name: str = "TeamTalk") -> Optional[ParsedServer]:
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    host_node = root.find("host")
    if host_node is None:
        return None

    def val(parent, tag, default=""):
        node = parent.find(tag)
        return (node.text or default).strip() if node is not None and node.text else default

    host = val(host_node, "address")
    if not host:
        return None
    tcp = _int(val(host_node, "tcpport"), 10333)
    server = ParsedServer(
        name=val(host_node, "name") or fallback_name, host=host, tcp_port=tcp,
        udp_port=_int(val(host_node, "udpport"), tcp), encrypted=_flag(val(host_node, "encrypted")))
    auth = host_node.find("auth")
    if auth is not None:
        server.username = val(auth, "username")
        server.password = val(auth, "password")
        server.nickname = val(auth, "nickname")
    join = host_node.find("join")
    if join is not None:
        server.channel = val(join, "channel")
        server.channel_password = val(join, "password")
    server.join_code = val(host_node, "joincode")
    return server


def parse_server_text(text: str) -> Optional[ParsedServer]:
    """tt://-Link oder Inhalt einer .tt-Datei."""
    text = (text or "").strip()
    if text.lower().startswith("tt://"):
        return parse_tt_url(text)
    if text.startswith("<"):
        return parse_tt_xml(text)
    return None


JOINCODE_URL = "https://www.bearware.dk/teamtalk/tt5servers.php"
_JOINCODE_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")


class JoinCodeError(Exception):
    pass


def looks_like_join_code(text: str) -> bool:
    text = (text or "").strip()
    return bool(text) and not text.lower().startswith("tt://") and bool(_JOINCODE_RE.match(text))


def resolve_join_code(code: str, fetch: Optional[Callable[[str], bytes]] = None) -> Optional[ParsedServer]:
    """Blockiert (Netzwerk) – nur aus einem Hintergrund-Thread aufrufen."""
    code = (code or "").strip()
    if not code:
        return None
    url = JOINCODE_URL + "?" + urlencode({"client": "TeamTalkVOClient", "version": "",
                                          "os": "Android", "action": "joincode", "joincode": code})

    def default_fetch(u: str) -> bytes:
        req = urllib.request.Request(u, headers={"User-Agent": "TeamTalk VO Client"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.read()

    try:
        data = (fetch or default_fetch)(url)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise JoinCodeError(str(exc)) from exc
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if "<teamtalk" not in text.lower():
        raise JoinCodeError("Unerwartete Antwort")
    parsed = parse_tt_xml(text, fallback_name=code)
    if parsed and not parsed.join_code:
        parsed.join_code = code
    return parsed


# ----------------------------------------------------------------------
# Einstellungs-Sicherung
# ----------------------------------------------------------------------

BACKUP_VERSION = 1
BACKUP_FILES = ("servers.json", "settings.json", "bookmarks.json", "channel_notes.json",
                "saved_messages.json")


KDF_ROUNDS = 400_000


def _backup_key(passphrase: str, salt: bytes, rounds: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, rounds, 32)


def _encrypt_text(text: str, passphrase: str) -> str:
    salt, nonce = os.urandom(16), os.urandom(16)
    key = _backup_key(passphrase, salt, KDF_ROUNDS)
    plain = text.encode("utf-8")
    cipher = bytes(a ^ b for a, b in zip(plain, _keystream(key, nonce, len(plain))))
    tag = hmac.new(key, b"ttvoc-backup-v2" + nonce + cipher, hashlib.sha256).digest()
    return json.dumps({"version": 2, "encrypted": True, "kdf": "pbkdf2-sha256", "rounds": KDF_ROUNDS,
                       "salt": base64.b64encode(salt).decode(), "nonce": base64.b64encode(nonce).decode(),
                       "data": base64.b64encode(cipher).decode(), "tag": base64.b64encode(tag).decode()})


def backup_is_encrypted(text: str) -> bool:
    try:
        return bool(json.loads(text).get("encrypted"))
    except (ValueError, AttributeError):
        return False


def _decrypt_text(envelope: dict, passphrase: str) -> str:
    try:
        salt = base64.b64decode(envelope["salt"])
        nonce = base64.b64decode(envelope["nonce"])
        cipher = base64.b64decode(envelope["data"])
        tag = base64.b64decode(envelope["tag"])
        rounds = int(envelope.get("rounds", KDF_ROUNDS))
    except (KeyError, ValueError, TypeError):
        raise ValueError("Keine gültige Sicherung")
    key = _backup_key(passphrase, salt, rounds)
    good = hmac.new(key, b"ttvoc-backup-v2" + nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(good, tag):
        raise ValueError("Falsches Passwort oder beschädigte Sicherung")
    plain = bytes(a ^ b for a, b in zip(cipher, _keystream(key, nonce, len(cipher))))
    return plain.decode("utf-8")


def make_backup(data_dir: Path, include_passwords: bool = True, passphrase: str = "") -> str:
    """Sicherung als JSON. Mit Passphrase wird alles verschlüsselt (empfohlen, wenn Passwörter
    enthalten sind)."""
    data_dir = Path(data_dir)
    files = {}
    for name in BACKUP_FILES:
        content = read_json(data_dir / name, [] if name in ("servers.json", "bookmarks.json",
                                                            "saved_messages.json") else {})
        if name == "servers.json" and not include_passwords:
            content = [{**s, "password": "", "channel_password": ""} for s in content if isinstance(s, dict)]
        files[name] = content
    text = json.dumps({"version": BACKUP_VERSION, "files": files}, ensure_ascii=False, indent=1)
    return _encrypt_text(text, passphrase) if passphrase else text


def restore_backup(data_dir: Path, text: str, passphrase: str = "") -> List[str]:
    """Stellt eine Sicherung wieder her; liefert die wiederhergestellten Dateien."""
    try:
        payload = json.loads(text)
        if isinstance(payload, dict) and payload.get("encrypted"):
            if not passphrase:
                raise ValueError("Die Sicherung ist verschlüsselt: Passwort eingeben")
            payload = json.loads(_decrypt_text(payload, passphrase))
        files = payload["files"]
    except (KeyError, TypeError):
        raise ValueError("Keine gültige Sicherung")
    except json.JSONDecodeError:
        raise ValueError("Keine gültige Sicherung")
    restored = []
    for name in BACKUP_FILES:
        if name in files:
            write_json(Path(data_dir) / name, files[name])
            restored.append(name)
    return restored


# ----------------------------------------------------------------------
# Updater (GitHub-Releases)
# ----------------------------------------------------------------------

RELEASES_API = "https://api.github.com/repos/fla-rion/TeamTalk-VO-Client/releases?per_page=20"
APK_SUFFIX = "-android.apk"


@dataclass
class UpdateInfo:
    tag: str
    name: str
    date: str
    notes: str
    apk_name: str
    apk_url: str
    size: int
    published: float = 0.0      # Veröffentlichung als Unix-Zeit (UTC)


def parse_iso_utc(text: str) -> float:
    """'2026-12-17T10:00:00Z' → Unix-Zeit; Unlesbares → 0."""
    try:
        return float(calendar.timegm(time.strptime((text or "")[:19], "%Y-%m-%dT%H:%M:%S")))
    except ValueError:
        return 0.0


def version_code_for(tag: str) -> int:
    """Streng wachsender Android-versionCode aus dem Release-Tag: v11.5.0 → 1105000000."""
    v = (version_tuple(tag) + (0, 0, 0))[:3]
    return v[0] * 100_000_000 + v[1] * 1_000_000 + v[2] * 10_000


def version_tuple(text: str) -> tuple:
    """'v11.4.0' → (11, 4, 0); Unlesbares → ()."""
    nums = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in nums[:4])


def newest_android_release(releases_json: str) -> Optional[UpdateInfo]:
    """Neuestes veröffentlichtes Release mit Android-APK aus der GitHub-Antwort."""
    try:
        data = json.loads(releases_json)
    except ValueError:
        return None
    best = None
    for r in data if isinstance(data, list) else []:
        if r.get("draft") or r.get("prerelease"):
            continue
        asset = next((a for a in r.get("assets", [])
                      if str(a.get("name", "")).lower().endswith(APK_SUFFIX)), None)
        if asset is None:
            continue
        info = UpdateInfo(r.get("tag_name", ""), r.get("name") or r.get("tag_name", ""),
                          (r.get("published_at") or "")[:10], (r.get("body") or "").strip(),
                          asset["name"], asset["browser_download_url"], int(asset.get("size", 0)),
                          parse_iso_utc(r.get("published_at") or ""))
        if best is None or version_tuple(info.tag) > version_tuple(best.tag):
            best = info
    return best


def update_available(current_tag: str, info: Optional[UpdateInfo], built_at: float = 0.0) -> bool:
    """Entscheidet, ob `info` neuer ist als die laufende App.

    1. Release-Tag der App lesbar (v11.5.0): Versionsnummern vergleichen.
    2. Sonst (Test- oder Entwicklungsbuild): Bauzeit der App mit der Veröffentlichung vergleichen.
    3. Ohne beides wird kein Update behauptet (aber Neuinstallation bleibt manuell möglich)."""
    if info is None:
        return False
    current = version_tuple(current_tag)
    if current:
        return version_tuple(info.tag) > current
    if built_at and info.published:
        return info.published > built_at + 60
    return False


def check_for_update(current_tag: str, fetch: Callable[[str], str],
                     built_at: float = 0.0) -> Optional[UpdateInfo]:
    """Liefert das neuere Release oder None. Blockiert – nur im Hintergrund-Thread aufrufen."""
    info = newest_android_release(fetch(RELEASES_API))
    return info if update_available(current_tag, info, built_at) else None


def describe_version(current_tag: str, built_at: float, app_version: str) -> str:
    if version_tuple(current_tag):
        return f"Version {app_version}, Release {current_tag}"
    if current_tag:
        return f"Version {app_version}, Testbuild {current_tag}"
    return f"Version {app_version}, Entwicklungsstand"


# ----------------------------------------------------------------------
# Tastenkürzel (Hardware-Tastatur)
# ----------------------------------------------------------------------

# Android-KeyEvent-Werte (stabil seit API 1)
KEY_SHIFT, KEY_ALT, KEY_CTRL = 0x1, 0x2, 0x1000
_KEYCODES = {"SPACE": 62, "UP": 19, "DOWN": 20, "LEFT": 21, "RIGHT": 22, "F1": 131,
             "PLAY_PAUSE": 85, "STOP": 86, "NEXT": 87, "PREVIOUS": 88}
_KEYCODES.update({chr(c): 29 + (c - 65) for c in range(65, 91)})   # A=29 … Z=54
_KEYCODES.update({str(d): 7 + d for d in range(10)})                 # 0=7 … 9=16

# (Taste, Umschalter, Aktion, Beschreibung) – Umschalter: c=Strg, a=Alt, s=Umschalt
SHORTCUTS = [
    ("SPACE", "c", "ptt", "Sprechen (halten oder umschalten)"),
    ("M", "c", "mute_all", "Alle stummschalten ein oder aus"),
    ("UP", "c", "volume_up", "Lautstärke lauter"),
    ("DOWN", "c", "volume_down", "Lautstärke leiser"),
    ("UP", "cs", "gain_up", "Mikrofonverstärkung höher"),
    ("DOWN", "cs", "gain_down", "Mikrofonverstärkung niedriger"),
    ("V", "c", "vox", "Sprachaktivierung ein oder aus"),
    ("1", "c", "tab_1", "Reiter Verbindung"),
    ("2", "c", "tab_2", "Reiter Kanäle"),
    ("3", "c", "tab_3", "Reiter Chat"),
    ("4", "c", "tab_4", "Reiter Audio"),
    ("5", "c", "tab_5", "Reiter Mehr"),
    ("L", "c", "focus_chat", "Zum Chat, Nachricht schreiben"),
    ("R", "c", "reply", "Dem letzten Absender privat antworten"),
    ("T", "c", "talk_time", "Redezeit ansagen"),
    ("I", "c", "status", "Status, Kanal und Benutzer ansagen"),
    ("U", "c", "users", "Benutzer im Kanal ansagen"),
    ("W", "c", "leave", "Kanal verlassen"),
    ("P", "c", "stream_pause", "Streaming pausieren oder fortsetzen"),
    ("RIGHT", "c", "stream_forward", "Streaming 10 Sekunden vor"),
    ("LEFT", "c", "stream_back", "Streaming 10 Sekunden zurück"),
    ("N", "c", "stream_next", "Nächster Titel"),
    ("B", "c", "stream_prev", "Vorheriger Titel"),
    ("S", "c", "stream_stop", "Streaming beenden"),
    ("F", "c", "chat_search", "Chat durchsuchen"),
    ("O", "c", "record", "Aufnahme starten oder beenden"),
    ("F1", "", "help", "Tastenkürzel vorlesen"),
    ("PLAY_PAUSE", "", "stream_pause", "Medientaste Wiedergabe oder Pause"),
    ("STOP", "", "stream_stop", "Medientaste Stopp"),
    ("NEXT", "", "stream_next", "Medientaste nächster Titel"),
    ("PREVIOUS", "", "stream_prev", "Medientaste vorheriger Titel"),
] + [(str(d), "a", f"bookmark_{d}", f"Zum Lesezeichen {d} springen") for d in range(1, 10)]


def _mods_of(letters: str) -> int:
    return (KEY_CTRL if "c" in letters else 0) | (KEY_ALT if "a" in letters else 0) | \
        (KEY_SHIFT if "s" in letters else 0)


def find_shortcut(keycode: int, meta_state: int) -> Optional[str]:
    """Aktion zu einer Taste. Es müssen genau die geforderten Umschalter gedrückt sein
    (Strg, Alt, Umschalt); andere Meta-Bits wie Num-Lock werden ignoriert."""
    pressed = meta_state & (KEY_CTRL | KEY_ALT | KEY_SHIFT)
    for key, mods, action, _ in SHORTCUTS:
        if _KEYCODES.get(key) == keycode and _mods_of(mods) == pressed:
            return action
    return None


def shortcut_label(key: str, mods: str) -> str:
    parts = [n for letter, n in (("c", "Strg"), ("a", "Alt"), ("s", "Umschalt")) if letter in mods]
    names = {"PLAY_PAUSE": "Wiedergabe/Pause", "STOP": "Stopp", "NEXT": "Weiter",
             "PREVIOUS": "Zurück", "UP": "Pfeil hoch", "DOWN": "Pfeil runter",
             "LEFT": "Pfeil links", "RIGHT": "Pfeil rechts", "SPACE": "Leertaste"}
    return " plus ".join(parts + [names.get(key, key)])


def shortcut_help() -> List[str]:
    return [f"{shortcut_label(k, m)}: {d}" for k, m, _, d in SHORTCUTS]


# ----------------------------------------------------------------------
# Geräte-Sync: Nutzdaten (Format des Desktop-Clients, Version 1)
# ----------------------------------------------------------------------

SYNC_WHAT = {"server_profiles": "Serverliste (ohne Passwörter)",
             "notifications": "Benachrichtigungsregeln",
             "tts": "Aussprache-Wörterbuch",
             "status": "Statusvorlagen und Lesezeichen"}
_SYNC_SERVER_KEYS = ("name", "host", "tcp_port", "udp_port", "nickname", "username", "encrypted",
                     "client_name", "channel")


SECRET_FIELDS = ("password", "channel_password")


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = b""
    counter = 0
    while len(out) < length:
        out += hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        counter += 1
    return out[:length]


def seal_secrets(secret: bytes, values: dict) -> str:
    """Verschlüsselt Passwörter mit dem Kopplungsgeheimnis (wie der Desktop-Client).

    HMAC-SHA256 im Zählermodus; die Echtheit sichert die Signatur des Gesamtpakets."""
    key = hmac.new(secret, b"ttvoc-sync-secrets-v1", hashlib.sha256).digest()
    nonce = os.urandom(16)
    plain = json.dumps(values, ensure_ascii=False).encode("utf-8")
    cipher = bytes(a ^ b for a, b in zip(plain, _keystream(key, nonce, len(plain))))
    return base64.b64encode(nonce + cipher).decode("ascii")


def open_secrets(secret: bytes, blob: str) -> dict:
    raw = base64.b64decode(blob)
    nonce, cipher = raw[:16], raw[16:]
    key = hmac.new(secret, b"ttvoc-sync-secrets-v1", hashlib.sha256).digest()
    plain = bytes(a ^ b for a, b in zip(cipher, _keystream(key, nonce, len(cipher))))
    data = json.loads(plain.decode("utf-8"))
    if not isinstance(data, dict):
        return {}
    return {k: str(v) for k, v in data.items() if k in SECRET_FIELDS + ("elevenlabs_api_key",)}


def seal_payload(payload: dict, secret: bytes) -> dict:
    """Ersetzt die Klartext-Passwörter (_secrets) je Serverprofil durch verschlüsselte."""
    profiles = payload.get("server_profiles")
    if not isinstance(profiles, list):
        return payload
    out = []
    for p in profiles:
        p = dict(p)
        values = p.pop("_secrets", None)
        if values:
            p["secret_enc"] = seal_secrets(secret, values)
        out.append(p)
    return {**payload, "server_profiles": out}


def unseal_payload(payload: dict, secret: bytes) -> dict:
    profiles = payload.get("server_profiles")
    if not isinstance(profiles, list):
        return payload
    out = []
    for p in profiles:
        if not isinstance(p, dict):
            continue
        p = dict(p)
        blob = p.pop("secret_enc", None)
        p.pop("_secrets", None)
        if blob:
            try:
                p["_secrets"] = open_secrets(secret, str(blob))
            except (ValueError, TypeError):
                pass
        out.append(p)
    return {**payload, "server_profiles": out}


def build_sync_payload(device_id: str, settings: dict, servers: List[dict],
                       what: Optional[Dict[str, bool]] = None, now: Optional[float] = None) -> dict:
    """Leere Listen werden bewusst nie gesendet, damit der Desktop nichts verliert."""
    what = {k: True for k in SYNC_WHAT} if what is None else what
    payload: dict = {"version": 1, "sender_id": device_id,
                     "timestamp": time.time() if now is None else now, "what": what}
    if what.get("server_profiles") and servers:
        profiles = []
        for s in servers:
            p = {k: s[k] for k in _SYNC_SERVER_KEYS if k in s}
            if s.get("join_code"):
                p["joincode"] = s["join_code"]
            secret_values = {k: s[k] for k in SECRET_FIELDS if s.get(k)}
            if secret_values:
                p["_secrets"] = secret_values
            profiles.append(p)
        payload["server_profiles"] = profiles
    if what.get("notifications") and settings.get("rules"):
        payload["notifications"] = {"notification_rules": list(settings["rules"])}
    if what.get("tts"):
        simple = {r["find"]: r.get("replace", "") for r in settings.get("pron_rules", [])
                  if r.get("find") and not r.get("use_regex") and r.get("enabled", True)}
        if simple:
            payload["tts"] = {"pronunciation_dict": simple}
    if what.get("status"):
        if settings.get("desktop_bookmarks"):
            payload["channel_bookmarks"] = list(settings["desktop_bookmarks"])
        if settings.get("status_templates"):
            payload["status_templates"] = list(settings["status_templates"])
    return payload


def apply_sync_payload(payload: dict, settings: dict, servers: List[dict]) -> List[str]:
    """Wendet empfangene Daten an (Einstellungen und Serverliste werden verändert).

    Gibt eine Liste lesbarer Änderungen zurück. Passwörter kommen nur verschlüsselt an und ersetzen lokale nur, wenn sie mitgeschickt wurden."""
    changes: List[str] = []
    new_servers = 0
    existing = {f"{s.get('host', '')}:{s.get('tcp_port', 0)}": s for s in servers}
    updated_pw = 0
    for p in payload.get("server_profiles", []) or []:
        if not isinstance(p, dict) or not p.get("host"):
            continue
        key = f"{p['host']}:{_int(p.get('tcp_port'), 10333)}"
        incoming = {k: v for k, v in (p.get("_secrets") or {}).items() if k in SECRET_FIELDS and v}
        if key in existing:
            local = existing[key]
            changed = {k: v for k, v in incoming.items() if local.get(k) != v}
            if changed:
                local.update(changed)
                updated_pw += 1
            continue
        entry = {k: p[k] for k in _SYNC_SERVER_KEYS if k in p}
        entry["tcp_port"] = _int(p.get("tcp_port"), 10333)
        entry["udp_port"] = _int(p.get("udp_port"), entry["tcp_port"])
        entry["join_code"] = str(p.get("joincode", ""))
        entry.update(incoming)
        servers.append(entry)
        existing[key] = entry
        new_servers += 1
    if new_servers:
        changes.append(f"{new_servers} neue Server")
    if updated_pw:
        changes.append(f"Passwörter von {updated_pw} Servern")
    rules = (payload.get("notifications") or {}).get("notification_rules")
    if isinstance(rules, list):
        settings["rules"] = [r for r in rules if isinstance(r, dict)]
        changes.append("Benachrichtigungsregeln")
    pron = (payload.get("tts") or {}).get("pronunciation_dict")
    if isinstance(pron, dict) and pron:
        have = {r.get("find") for r in settings.get("pron_rules", [])}
        added = [{"find": k, "replace": str(v), "whole_word": False, "use_regex": False,
                  "case_sensitive": True, "enabled": True} for k, v in pron.items() if k and k not in have]
        if added:
            settings["pron_rules"] = list(settings.get("pron_rules", [])) + added
            changes.append(f"{len(added)} Ausspracheregeln")
    if isinstance(payload.get("channel_bookmarks"), list):
        settings["desktop_bookmarks"] = payload["channel_bookmarks"]
        changes.append("Lesezeichen")
    if isinstance(payload.get("status_templates"), list):
        settings["status_templates"] = [str(t) for t in payload["status_templates"]]
        changes.append("Statusvorlagen")
    return changes
