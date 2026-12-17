"""Netzwerktest des Geräte-Syncs über Loopback: Kopplung, Senden, Ablehnung."""
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from teamtalk_vo import sync


def wait(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def pair(tmp_path):
    received = []
    a = sync.SyncService(tmp_path / "a", "Gerät A", lambda: {"version": 1, "timestamp": time.time(), "x": 1},
                         lambda peer, p: received.append((peer, p)), port=0)
    b = sync.SyncService(tmp_path / "b", "Gerät B", lambda: {"version": 1, "timestamp": time.time(), "y": 2},
                         lambda peer, p: received.append((peer, p)), port=0)
    assert a.start() and b.start()
    # Loopback statt WLAN-Adresse
    yield a, b, received
    a.stop()
    b.stop()


def do_pair(a, b):
    code, port = a.start_pairing()
    result = []
    b.pair_with("127.0.0.1", port, code, lambda ok, msg: result.append((ok, msg)))
    assert wait(lambda: result)
    return result[0]


def test_pairing_and_push(pair):
    a, b, received = pair
    assert do_pair(a, b) == (True, "Gerät A")
    assert wait(lambda: a.store.get(b.store.device_id))
    assert a.store.get(b.store.device_id)["secret"] == b.store.get(a.store.device_id)["secret"]
    a.store.upsert(b.store.device_id, port=b.port)
    b.store.upsert(a.store.device_id, port=a.port)
    done = []
    b.push(a.store.device_id, lambda ok, msg: done.append((ok, msg)))
    assert wait(lambda: done) and done[0] == (True, "Gesendet")
    assert wait(lambda: received)
    assert received[0][0] == b.store.device_id and received[0][1]["y"] == 2
    totals = []
    a.push_all(lambda ok, total: totals.append((ok, total)))
    assert wait(lambda: totals) and totals[0] == (1, 1)


def test_wrong_code_is_rejected(pair):
    a, b, _ = pair
    code, port = a.start_pairing()
    wrong = "000000" if code != "000000" else "111111"
    result = []
    b.pair_with("127.0.0.1", port, wrong, lambda ok, msg: result.append((ok, msg)))
    assert wait(lambda: result) and result[0] == (False, "Ungültiger Code")
    assert a.store.devices() == [] and b.store.devices() == []


def test_unknown_or_forged_sender_gets_nothing(pair):
    a, b, received = pair
    b.store.upsert(a.store.device_id, secret="ab" * 32, host="127.0.0.1", port=a.port, name="A")
    done = []
    b.push(a.store.device_id, lambda ok, msg: done.append((ok, msg)))  # A kennt B nicht
    assert wait(lambda: done) and done[0][0] is False and not received
    # gekoppelt, aber falsches Geheimnis
    a.store.upsert(b.store.device_id, secret="cd" * 32, host="127.0.0.1", name="B")
    done.clear()
    b.push(a.store.device_id, lambda ok, msg: done.append((ok, msg)))
    assert wait(lambda: done) and done[0][0] is False and not received


def test_stale_timestamp_is_rejected(pair):
    a, b, received = pair
    do_pair(a, b)
    wait(lambda: a.store.get(b.store.device_id))
    b.store.upsert(a.store.device_id, port=a.port, host="127.0.0.1")
    done = []
    b.push(a.store.device_id, lambda ok, msg: done.append((ok, msg)), payload={"timestamp": time.time() - 3600})
    assert wait(lambda: done) and done[0][0] is False and not received


def test_unpair_and_store_persistence(pair, tmp_path):
    a, b, _ = pair
    do_pair(a, b)
    wait(lambda: a.store.get(b.store.device_id))
    again = sync.DeviceStore(tmp_path / "a" / "sync_devices.json", "Neu")
    assert again.device_id == a.store.device_id and again.get(b.store.device_id)
    a.unpair(b.store.device_id)
    assert a.store.get(b.store.device_id) is None


def test_reachability_and_info_callback(pair):
    a, b, _ = pair
    res = sync.reachability([("lo", "127.0.0.1"), ("kaputt", "203.0.113.1")], a.port, timeout=0.5)
    assert res[0] == ("lo", "127.0.0.1", True) and res[1][2] is False


def test_pairing_attempt_is_reported(tmp_path):
    seen = []
    a = sync.SyncService(tmp_path / "a", "A", dict, lambda p, d: None, port=0, on_info=seen.append)
    b = sync.SyncService(tmp_path / "b", "B", dict, lambda p, d: None, port=0)
    code, port = a.start_pairing()
    out = []
    b.pair_with("127.0.0.1", port, "999999" if code != "999999" else "000000", lambda ok, m: out.append(ok))
    assert wait(lambda: out) and wait(lambda: len(seen) >= 2)
    assert seen[0].startswith("Kopplungsversuch von 127.0.0.1") and "fehlgeschlagen" in seen[1]
    a.stop_pairing()
