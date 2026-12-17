"""Geräte-Sync im lokalen Netzwerk – wire-kompatibel zum Desktop-Client (settings_sync.py).

Kopplung mit 6-stelligem Code, dauerhaftes Geheimnis je Geräte-Paar, HMAC-SHA256-signierte
Nachrichten, mDNS (zeroconf, optional). Reine Python-Logik ohne Android-Abhängigkeit.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import socket
import struct
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import core

SYNC_PORT = 19882
MDNS_TYPE = "_ttvocsync._tcp.local."
MAX_MESSAGE = 10 * 1024 * 1024
MAX_CLOCK_SKEW = 300
CODE_VALID_SECONDS = 300
PLATFORM = "Android"


def reachability(addresses: List[tuple], port: int, timeout: float = 2.0) -> List[tuple]:
    """Prüft, ob der eigene Port über jede Adresse des Geräts erreichbar ist: (Schnittstelle, Adresse, ok)."""
    out = []
    for name, ip in addresses:
        try:
            socket.create_connection((ip, port), timeout=timeout).close()
            out.append((name, ip, True))
        except OSError:
            out.append((name, ip, False))
    return out


def local_ip() -> str:
    """Eigene Adresse im WLAN (es werden keine Daten gesendet)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


# -- Rahmen: 4 Byte Länge, dann JSON ----------------------------------------

def send_framed(sock: socket.socket, data: bytes) -> None:
    sock.sendall(struct.pack(">I", len(data)) + data)


def _recvall(sock: socket.socket, n: int) -> Optional[bytes]:
    buf = b""
    while len(buf) < n:
        try:
            chunk = sock.recv(n - len(buf))
        except OSError:
            return None
        if not chunk:
            return None
        buf += chunk
    return buf


def recv_framed(sock: socket.socket, timeout: float = 10.0) -> Optional[bytes]:
    sock.settimeout(timeout)
    head = _recvall(sock, 4)
    if head is None:
        return None
    length = struct.unpack(">I", head)[0]
    return _recvall(sock, length) if length <= MAX_MESSAGE else None


def _send_json(sock: socket.socket, obj: dict) -> None:
    send_framed(sock, json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _recv_json(sock: socket.socket, timeout: float = 10.0) -> Optional[dict]:
    raw = recv_framed(sock, timeout)
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def sign(secret: bytes, payload: bytes) -> str:
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()


# -- Geräteliste ---------------------------------------------------------------

class DeviceStore:
    """Eigene Kennung und gekoppelte Geräte (inkl. Geheimnis) in einer privaten JSON-Datei."""

    def __init__(self, path: Path, name: str) -> None:
        self.path = Path(path)
        self.data = {"self": {"id": str(uuid.uuid4()), "name": name}, "devices": {}}
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(stored, dict) and stored.get("self", {}).get("id"):
                self.data = stored
        except (OSError, ValueError):
            pass
        self.data["self"]["name"] = name
        self._lock = threading.Lock()
        self.save()

    @property
    def device_id(self) -> str:
        return self.data["self"]["id"]

    @property
    def name(self) -> str:
        return self.data["self"]["name"]

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    def devices(self) -> List[dict]:
        with self._lock:
            return [dict(v, id=k) for k, v in self.data["devices"].items()]

    def get(self, device_id: str) -> Optional[dict]:
        with self._lock:
            d = self.data["devices"].get(device_id)
            return dict(d, id=device_id) if d else None

    def upsert(self, device_id: str, **fields) -> None:
        with self._lock:
            entry = self.data["devices"].setdefault(device_id, {"name": "", "platform": "", "secret": "",
                                                                "host": "", "port": SYNC_PORT,
                                                                "last_sync": 0.0})
            entry.update({k: v for k, v in fields.items() if v is not None})
            self.save()

    def remove(self, device_id: str) -> None:
        with self._lock:
            self.data["devices"].pop(device_id, None)
            self.save()


# -- Dienst ---------------------------------------------------------------------

class SyncService:
    def __init__(self, data_dir: Path, device_name: str,
                 build_payload: Callable[[], Dict[str, Any]],
                 apply_payload: Callable[[str, Dict[str, Any]], None],
                 port: int = SYNC_PORT, on_info: Optional[Callable[[str], None]] = None) -> None:
        self.on_info = on_info or (lambda text: None)
        self.store = DeviceStore(Path(data_dir) / "sync_devices.json", device_name)
        self._build, self._apply = build_payload, apply_payload
        self.port = port
        self._listener: Optional[socket.socket] = None
        self._running = False
        self._pairing_sock: Optional[socket.socket] = None
        self._zc = None
        self._zc_info = None
        self.pairing_code = ""
        self.pairing_port = 0

    # -- Lebenszyklus --
    def start(self) -> bool:
        if self._running:
            return True
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", self.port))
        except OSError:
            sock.close()
            return False
        sock.listen(5)
        sock.settimeout(1.0)
        self._listener = sock
        self.port = sock.getsockname()[1]
        self._running = True
        threading.Thread(target=self._listen_loop, daemon=True).start()
        threading.Thread(target=self._start_mdns, daemon=True).start()
        return True

    def stop(self) -> None:
        self._running = False
        for s in (self._listener, self._pairing_sock):
            try:
                if s:
                    s.close()
            except OSError:
                pass
        try:
            if self._zc:
                if self._zc_info:
                    self._zc.unregister_service(self._zc_info)
                self._zc.close()
        except Exception:
            pass
        self._zc = None

    @property
    def running(self) -> bool:
        return self._running

    # -- mDNS (optional) --
    def _start_mdns(self) -> None:
        try:
            from zeroconf import ServiceBrowser, ServiceInfo, Zeroconf
        except ImportError:
            return
        try:
            ip = local_ip()
            self._zc = Zeroconf()
            self._zc_info = ServiceInfo(
                MDNS_TYPE, f"{self.store.device_id}.{MDNS_TYPE}", addresses=[socket.inet_aton(ip)],
                port=self.port, properties={"device_id": self.store.device_id, "name": self.store.name})
            self._zc.register_service(self._zc_info)
            service = self

            class Listener:
                def add_service(self, zc, type_, name):
                    service._mdns_found(zc, type_, name)

                def update_service(self, zc, type_, name):
                    service._mdns_found(zc, type_, name)

                def remove_service(self, zc, type_, name):
                    pass
            ServiceBrowser(self._zc, MDNS_TYPE, Listener())
        except Exception:
            pass

    def _mdns_found(self, zc, type_, name) -> None:
        try:
            info = zc.get_service_info(type_, name)
            props = {(k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
                     for k, v in (info.properties or {}).items()}
            peer = props.get("device_id", "")
            if peer and peer != self.store.device_id and self.store.get(peer) and info.addresses:
                self.store.upsert(peer, host=socket.inet_ntoa(info.addresses[0]), port=int(info.port))
        except Exception:
            pass

    # -- Kopplung: dieses Gerät zeigt den Code --
    def start_pairing(self) -> tuple:
        """Wartet auf ein anderes Gerät. Liefert (Code, Port)."""
        self.stop_pairing()
        self.pairing_code = f"{secrets.randbelow(1_000_000):06d}"
        deadline = time.time() + CODE_VALID_SECONDS
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", 0))
        sock.listen(2)
        sock.settimeout(1.0)
        self._pairing_sock = sock
        self.pairing_port = sock.getsockname()[1]
        code = self.pairing_code
        threading.Thread(target=self._pairing_loop, args=(sock, code, deadline), daemon=True).start()
        return code, self.pairing_port

    def stop_pairing(self) -> None:
        try:
            if self._pairing_sock:
                self._pairing_sock.close()
        except OSError:
            pass
        self._pairing_sock = None
        self.pairing_code = ""

    def _pairing_loop(self, sock: socket.socket, code: str, deadline: float) -> None:
        attempts = 0
        while time.time() < deadline and attempts < 5:
            try:
                conn, addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            attempts += 1
            self.on_info(f"Kopplungsversuch von {addr[0]}")
            try:
                if self._pairing_handle(conn, addr[0], code):
                    self.on_info("Kopplung erfolgreich")
                    break
                self.on_info("Kopplung fehlgeschlagen: falscher Code oder Abbruch")
            finally:
                conn.close()
        try:
            sock.close()
        except OSError:
            pass
        if self.pairing_code == code:
            self.pairing_code = ""

    def _pairing_handle(self, conn: socket.socket, host: str, code: str) -> bool:
        _send_json(conn, {"type": "hello", "device_id": self.store.device_id,
                          "name": self.store.name, "platform": PLATFORM})
        msg = _recv_json(conn)
        if not msg or msg.get("type") != "code":
            return False
        if not hmac.compare_digest(str(msg.get("code", "")), code):
            _send_json(conn, {"type": "error", "reason": "Ungültiger Code"})
            return False
        secret = secrets.token_hex(32)
        _send_json(conn, {"type": "ok", "device_id": self.store.device_id, "name": self.store.name,
                          "platform": PLATFORM, "shared_secret": secret})
        peer = str(msg.get("peer_device_id", ""))
        if peer:
            self.store.upsert(peer, name=str(msg.get("peer_name", "Unbekannt")),
                              platform=str(msg.get("peer_platform", "")), secret=secret, host=host)
        return True

    # -- Kopplung: dieses Gerät gibt den Code ein --
    def pair_with(self, host: str, port: int, code: str,
                  done: Callable[[bool, str], None]) -> None:
        threading.Thread(target=self._pair_run, args=(host, int(port), code.strip(), done), daemon=True).start()

    def _pair_run(self, host, port, code, done) -> None:
        try:
            sock = socket.create_connection((host, port), timeout=15.0)
        except OSError as exc:
            done(False, f"Verbindung zu {host} Port {port} nicht möglich ({exc}). "
                        "Gleiches WLAN? Adresse und Port richtig?")
            return
        try:
            hello = _recv_json(sock)
            if not hello or hello.get("type") != "hello":
                done(False, "Unerwartetes Protokoll")
                return
            _send_json(sock, {"type": "code", "code": code, "peer_device_id": self.store.device_id,
                              "peer_name": self.store.name, "peer_platform": PLATFORM})
            resp = _recv_json(sock)
            if not resp:
                done(False, "Keine Antwort nach der Code-Eingabe")
            elif resp.get("type") == "error":
                done(False, str(resp.get("reason", "Abgelehnt")))
            elif resp.get("type") == "ok" and resp.get("device_id") and resp.get("shared_secret"):
                self.store.upsert(str(resp["device_id"]), name=str(resp.get("name", "Unbekannt")),
                                  platform=str(resp.get("platform", "")),
                                  secret=str(resp["shared_secret"]), host=host)
                done(True, str(resp.get("name", "Gerät")))
            else:
                done(False, "Unerwartete Antwort")
        except Exception as exc:
            done(False, f"Fehler beim Koppeln: {exc}")
        finally:
            sock.close()

    def unpair(self, device_id: str) -> None:
        self.store.remove(device_id)

    # -- Senden --
    def push(self, device_id: str, done: Callable[[bool, str], None], payload=None) -> None:
        payload = payload if payload is not None else self._build()
        threading.Thread(target=self._push_run, args=(device_id, payload, done), daemon=True).start()

    def _push_run(self, device_id: str, payload: dict, done) -> None:
        dev = self.store.get(device_id)
        if not dev or not dev.get("secret"):
            done(False, "Gerät nicht gekoppelt")
            return
        if not dev.get("host"):
            done(False, "Adresse unbekannt: Gerät muss im selben WLAN sein")
            return
        secret = bytes.fromhex(dev["secret"])
        try:
            sock = socket.create_connection((dev["host"], int(dev.get("port") or SYNC_PORT)), timeout=15.0)
        except OSError as exc:
            done(False, f"Nicht erreichbar: {exc}")
            return
        try:
            _send_json(sock, {"device_id": self.store.device_id})
            ack = _recv_json(sock)
            if not ack or ack.get("type") != "ident_ok":
                done(False, "Das Gerät hat die Kopplung nicht erkannt")
                return
            body = json.dumps(core.seal_payload(payload, secret), ensure_ascii=False)
            _send_json(sock, {"msg": body, "sig": sign(secret, body.encode("utf-8"))})
            resp = _recv_json(sock, 15.0)
            ok = bool(resp) and resp.get("type") == "ack"
            if ok:
                self.store.upsert(device_id, last_sync=time.time())
            done(ok, "Gesendet" if ok else str((resp or {}).get("msg", "Keine Antwort")))
        except Exception as exc:
            done(False, str(exc))
        finally:
            sock.close()

    def push_all(self, done: Callable[[int, int], None]) -> None:
        devices = self.store.devices()
        if not devices:
            done(0, 0)
            return
        results: List[bool] = []
        lock = threading.Lock()
        payload = self._build()

        def one(ok: bool, _msg: str) -> None:
            with lock:
                results.append(ok)
                if len(results) == len(devices):
                    done(sum(results), len(devices))
        for d in devices:
            self.push(d["id"], one, payload)

    # -- Empfangen --
    def _listen_loop(self) -> None:
        while self._running:
            try:
                conn, addr = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn, addr[0]), daemon=True).start()

    def _handle(self, conn: socket.socket, host: str) -> None:
        try:
            ident = _recv_json(conn, 5.0)
            peer = str((ident or {}).get("device_id", ""))
            dev = self.store.get(peer) if peer else None
            if not dev or not dev.get("secret"):
                return  # Unbekanntes Gerät: kommentarlos ablehnen
            _send_json(conn, {"type": "ident_ok"})
            env = _recv_json(conn)
            try:
                msg, sig = env["msg"], env["sig"]
                valid = hmac.compare_digest(sign(bytes.fromhex(dev["secret"]), msg.encode("utf-8")), sig)
                payload = json.loads(msg) if valid else None
            except (TypeError, KeyError, ValueError):
                payload = None
            if not isinstance(payload, dict):
                _send_json(conn, {"type": "error", "msg": "Authentifizierung fehlgeschlagen"})
                return
            if abs(time.time() - float(payload.get("timestamp", 0))) > MAX_CLOCK_SKEW:
                _send_json(conn, {"type": "error", "msg": "Uhrzeiten der Geräte weichen zu stark ab"})
                return
            _send_json(conn, {"type": "ack", "msg": "OK"})
            self.store.upsert(peer, host=host, last_sync=time.time())
            self._apply(peer, core.unseal_payload(payload, bytes.fromhex(dev["secret"])))
        except Exception:
            pass
        finally:
            conn.close()
