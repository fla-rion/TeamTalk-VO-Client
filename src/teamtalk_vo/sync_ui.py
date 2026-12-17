"""Bereich „Geräte-Sync“: Einstellungen mit anderen Geräten im WLAN abgleichen (auch mit dem Desktop-Client)."""
from __future__ import annotations

import dataclasses
import time
from pathlib import Path

import toga

from . import android, core, sync
from .more import button, choice, column, display, heading, row, set_choices, status_label, text_in
from .servers import Server


class SyncMixin:
    def _init_sync(self) -> None:
        self.sync = sync.SyncService(
            Path(self.paths.data), android.device_name(), self._sync_build, self._sync_received,
            on_info=lambda text: self._loop.call_soon_threadsafe(self._sync_say, text))
        self._sync_what = {k: self.settings.get(f"sync_{k}", True) for k in core.SYNC_WHAT}

    def _start_sync_if_enabled(self) -> None:
        if self.settings.get("sync_enabled", False):
            self._sync_set_running(True)

    # -- Aufbau --
    def _build_sync(self) -> toga.Box:
        self.sw_sync = toga.Switch("Sync-Dienst aktiv (andere Geräte dürfen Daten senden)",
                                   value=self.sync.running, on_change=self._sync_toggle)
        self.sync_info = display("Dieses Gerät", 90)
        self.sync_code = status_label()
        self.sync_host = text_in("Adresse des anderen Geräts (z. B. 192.168.1.20)")
        self.sync_port = text_in("Kopplungs-Port")
        self.sync_code_in = text_in("6-stelliger Code")
        self.sync_devices = choice("Gekoppelte Geräte")
        self.sync_status = status_label()
        what = []
        self._sync_switches = {}
        for key, label in core.SYNC_WHAT.items():
            sw = toga.Switch(label, value=self._sync_what[key],
                             on_change=lambda w, k=key: self._sync_what_changed(k, w))
            self._sync_switches[key] = sw
            what.append(row(sw))
        return column(
            toga.Label("Gleicht Server, Regeln und mehr mit anderen Geräten im selben WLAN ab. "
                       "Funktioniert auch mit dem Desktop-Client. Passwörter werden nie übertragen."),
            row(self.sw_sync),
            self.sync_info,
            heading("Koppeln"),
            toga.Label("Variante 1: Dieses Gerät zeigt einen Code, das andere gibt ihn ein."),
            row(button("Kopplung starten", self._sync_start_pairing),
                button("Erreichbarkeit prüfen", self._sync_selftest)),
            self.sync_code,
            toga.Label("Variante 2: Code des anderen Geräts hier eingeben."),
            row(self.sync_host), row(self.sync_port), row(self.sync_code_in),
            row(button("Mit Gerät koppeln", self._sync_pair)),
            heading("Geräte"),
            row(self.sync_devices),
            row(button("An dieses Gerät senden", self._sync_push_one),
                button("An alle senden", self._sync_push_all)),
            row(button("Kopplung aufheben", self._sync_unpair)),
            heading("Was wird abgeglichen"),
            *what,
            toga.Label("Leere Listen werden nie gesendet, damit auf dem anderen Gerät nichts verloren geht."),
            self.sync_status,
            self.more_status,
        )

    def _refresh_sync(self) -> None:
        self.sw_sync.value = self.sync.running
        addrs = android.local_addresses() or [("?", sync.local_ip())]
        self.sync_info.value = (f"Name: {self.sync.store.name}\n"
                                + "\n".join(f"Adresse: {ip} ({name})" for name, ip in addrs)
                                + f"\nSync-Port: {self.sync.port}")
        self._sync_dev_map = {}
        labels = []
        for d in self.sync.store.devices():
            last = time.strftime("%d.%m. %H:%M", time.localtime(d["last_sync"])) if d.get("last_sync") else "noch nie"
            label = f"{d.get('name') or 'Gerät'}, {d.get('platform', '')}, zuletzt {last}"
            self._sync_dev_map[label] = d["id"]
            labels.append(label)
        set_choices(self.sync_devices, labels)

    def _sync_say(self, text: str) -> None:
        self.sync_status.text = text
        android.announce(text)

    # -- Dienst --
    def _sync_toggle(self, widget) -> None:
        if getattr(self, "_ready", False):
            self._sync_set_running(bool(widget.value))
            self._save_setting("sync_enabled", bool(widget.value))

    def _sync_set_running(self, on: bool) -> None:
        if on:
            android.multicast(True)
            ok = self.sync.start()
            self._sync_say("Sync-Dienst läuft" if ok else "Sync-Port ist belegt")
            self._refresh_sync()
        else:
            self.sync.stop()
            android.multicast(False)
            self._sync_say("Sync-Dienst beendet")

    def _sync_what_changed(self, key: str, widget) -> None:
        self._sync_what[key] = bool(widget.value)
        self._save_setting(f"sync_{key}", bool(widget.value))

    # -- Koppeln --
    def _sync_start_pairing(self, widget) -> None:
        code, port = self.sync.start_pairing()
        android.wifi_boost(True)
        addrs = android.local_addresses() or [("?", sync.local_ip())]
        ips = " oder ".join(ip for _, ip in addrs)
        self.sync_code.text = (f"Code {' '.join(code)}, Adresse {ips}, Port {port}. "
                               "Gilt fünf Minuten. Diese App offen und den Bildschirm an lassen. "
                               "Gib alles auf dem anderen Gerät ein.")
        android.announce(self.sync_code.text)
        self._loop.create_task(self._sync_pairing_watch())

    async def _sync_pairing_watch(self) -> None:
        import asyncio
        while self.sync.pairing_code:
            await asyncio.sleep(2)
        android.wifi_boost(False)
        self._refresh_sync()

    def _sync_selftest(self, widget) -> None:
        """Prüft, ob das Gerät über seine eigenen Adressen erreichbar ist."""
        if not self.sync.pairing_port and not self.sync.running:
            self._sync_say("Erst „Kopplung starten“ oder den Sync-Dienst einschalten")
            return
        import threading
        port = self.sync.pairing_port or self.sync.port
        addrs = android.local_addresses()

        def work():
            res = sync.reachability(addrs, port)
            self._loop.call_soon_threadsafe(self._sync_selftest_done, res, port)
        threading.Thread(target=work, daemon=True).start()
        self._sync_say("Prüfe …")

    def _sync_selftest_done(self, res, port: int) -> None:
        if not res:
            self._sync_say("Keine Netzwerkadresse gefunden. Ist WLAN an?")
            return
        parts = [f"{ip} ({name}): {'erreichbar' if ok else 'nicht erreichbar'}" for name, ip, ok in res]
        self._sync_say(f"Port {port}: " + "; ".join(parts))

    def _sync_pair(self, widget) -> None:
        host, code = (self.sync_host.value or "").strip(), (self.sync_code_in.value or "").strip()
        try:
            port = int((self.sync_port.value or "").strip())
        except ValueError:
            self._sync_say("Der Port muss eine Zahl sein")
            return
        if not host or not code:
            self._sync_say("Adresse und Code eingeben")
            return
        self._sync_say("Koppele …")
        self.sync.pair_with(host, port, code, lambda ok, msg: self._loop.call_soon_threadsafe(self._sync_paired, ok, msg))

    def _sync_paired(self, ok: bool, msg: str) -> None:
        self._sync_say(f"Gekoppelt mit {msg}" if ok else f"Kopplung fehlgeschlagen: {msg}")
        self.sync_code_in.value = ""
        self._refresh_sync()

    def _sync_unpair(self, widget) -> None:
        dev = getattr(self, "_sync_dev_map", {}).get(self.sync_devices.value or "")
        if dev:
            self.sync.unpair(dev)
            self._refresh_sync()
            self._sync_say("Kopplung aufgehoben")

    # -- Senden --
    def _sync_build(self) -> dict:
        servers = [dataclasses.asdict(s) for s in self.servers.servers]
        return core.build_sync_payload(self.sync.store.device_id, self.settings, servers,
                                       dict(self._sync_what))

    def _sync_push_one(self, widget) -> None:
        dev = getattr(self, "_sync_dev_map", {}).get(self.sync_devices.value or "")
        if not dev:
            self._sync_say("Kein Gerät ausgewählt")
            return
        self._sync_say("Sende …")
        self.sync.push(dev, lambda ok, msg: self._loop.call_soon_threadsafe(self._sync_pushed, ok, msg))

    def _sync_push_all(self, widget) -> None:
        self._sync_say("Sende an alle …")
        self.sync.push_all(lambda ok, total: self._loop.call_soon_threadsafe(
            self._sync_say, f"An {ok} von {total} Geräten gesendet" if total else "Keine Geräte gekoppelt"))

    def _sync_pushed(self, ok: bool, msg: str) -> None:
        self._sync_say("Gesendet" if ok else f"Senden fehlgeschlagen: {msg}")
        self._refresh_sync()

    # -- Empfangen (läuft im Netzwerk-Thread → in die UI-Schleife holen) --
    def _sync_received(self, peer: str, payload: dict) -> None:
        self._loop.call_soon_threadsafe(self._sync_apply, peer, payload)

    def _sync_apply(self, peer: str, payload: dict) -> None:
        servers = [dataclasses.asdict(s) for s in self.servers.servers]
        original = [dict(s) for s in servers]
        changes = core.apply_sync_payload(payload, self.settings, servers)
        known = Server.__dataclass_fields__
        for i, entry in enumerate(servers):
            if i >= len(original) or entry != original[i]:
                self.servers.put(Server(**{k: v for k, v in entry.items() if k in known}))
        try:
            self._settings_path.write_text(__import__("json").dumps(self.settings), encoding="utf-8")
        except OSError:
            pass
        self.pron.update(self.settings.get("pron_rules", []))
        self.rules.rules = list(self.settings.get("rules", []))
        self._refresh_server_choice(select=self.server_choice.value)
        device = (self.sync.store.get(peer) or {}).get("name", "Gerät")
        if changes:
            self._sync_say(f"Von {device} empfangen: {', '.join(changes)}")
        self._refresh_sync()
