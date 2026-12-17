"""Gespeicherte Server (JSON-Datei im App-Datenordner)."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import List


@dataclass
class Server:
    name: str = ""
    host: str = ""
    tcp_port: int = 10333
    udp_port: int = 10333
    nickname: str = ""
    username: str = ""
    password: str = ""
    encrypted: bool = False
    channel: str = ""           # Kanalpfad, der nach der Anmeldung betreten wird
    channel_password: str = ""
    join_code: str = ""
    favorite: bool = False
    client_name: str = ""

    @property
    def label(self) -> str:
        return self.name or f"{self.host}:{self.tcp_port}"


class ServerList:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.servers: List[Server] = []
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        known = {f.name for f in fields(Server)}
        self.servers = [Server(**{k: v for k, v in item.items() if k in known})
                        for item in raw if isinstance(item, dict)]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(s) for s in self.servers], ensure_ascii=False,
                                  indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def put(self, server: Server) -> None:
        """Server speichern; gleicher Name ersetzt den vorhandenen Eintrag."""
        for i, existing in enumerate(self.servers):
            if existing.label == server.label:
                self.servers[i] = server
                break
        else:
            self.servers.append(server)
        self.save()

    def remove(self, label: str) -> None:
        self.servers = [s for s in self.servers if s.label != label]
        self.save()

    def sorted(self) -> List["Server"]:
        """Favoriten zuerst, dann alphabetisch."""
        return sorted(self.servers, key=lambda s: (not s.favorite, s.label.lower()))

    def find(self, label: str):
        return next((s for s in self.servers if s.label == label), None)
