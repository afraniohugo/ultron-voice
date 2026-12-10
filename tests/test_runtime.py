import json
import os
import threading
import time

import pytest

from ultron_voice.runtime import (
    JsonlLogger,
    Watchdog,
    health_report,
    pid_alive,
    recover_orphan_lease,
    redact,
)


def test_redact_hides_secrets_recursively():
    out = redact({"token": "abc", "nested": {"api_key": "x", "safe": 1},
                  "text": "ok", "long": "y" * 5000})
    assert out["token"] == "[redacted]"
    assert out["nested"] == {"api_key": "[redacted]", "safe": 1}
    assert out["text"] == "ok" and len(out["long"]) < 5000


def test_logger_appends_json_and_rotates(tmp_path):
    path = tmp_path / "voice.jsonl"
    logger = JsonlLogger(path, max_bytes=1024, backups=2)
    for index in range(40):
        logger.log("info", "tick", index=index, token="segredo")
    lines = path.read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[-1])
    assert entry["event"] == "tick" and entry["token"] == "[redacted]"
    assert (tmp_path / "voice.jsonl.1").exists()


def test_health_report_bounds_failures_and_timeouts():
    def timeout():
        time.sleep(0.2)
        return "late"

    report = health_report({"ok": lambda: 42, "bad": lambda: 1 / 0, "slow": timeout},
                           timeout_s=0.05)
    assert report["ok"] is False
    assert report["checks"]["ok"]["ok"] is True
    assert report["checks"]["bad"]["detail"] == "ZeroDivisionError"
    assert report["checks"]["slow"]["detail"] == "timeout"


def test_watchdog_restarts_with_backoff_then_recovers():
    state = {"fail": 2, "restarts": 0}

    def probe():
        if state["fail"]:
            raise RuntimeError("down")
        return "up"

    def restart():
        state["restarts"] += 1
        state["fail"] -= 1

    dog = Watchdog(probe, restart, backoff_base_s=0.01, backoff_max_s=0.02, max_restarts=5)
    assert dog.tick() == "RESTARTED"
    assert dog.tick() == "RESTARTED"
    assert dog.tick() == "OK"
    assert state["restarts"] == 2


def test_watchdog_opens_circuit_after_repeated_restarts():
    dog = Watchdog(lambda: (_ for _ in ()).throw(RuntimeError("down")),
                   lambda: None, backoff_base_s=0.001, backoff_max_s=60,
                   max_restarts=1)
    assert dog.tick() == "RESTARTED"
    assert dog.tick() == "CIRCUIT_OPEN"


def test_pid_alive_for_self_and_impossible_pid():
    assert pid_alive(os.getpid()) is True
    assert pid_alive(2_147_483_646) is False
    assert pid_alive(0) is False


def _owner(path, pid):
    path.write_text(json.dumps({"pid": pid, "purpose": "test"}), encoding="utf-8")


def test_orphan_lease_is_archived_only_when_owner_dead_and_lock_free(tmp_path):
    lock = tmp_path / "audio.lock"
    lock.write_bytes(b"0")
    _owner(tmp_path / "audio.lock.owner.json", 2_147_483_646)
    result = recover_orphan_lease(lock)
    assert result["verdict"] == "owner_dead" and result["action"] == "recovered"
    assert result["archived_to"] and not (tmp_path / "audio.lock.owner.json").exists()


def test_live_owner_metadata_is_preserved(tmp_path):
    lock = tmp_path / "audio.lock"
    lock.write_bytes(b"0")
    meta = tmp_path / "audio.lock.owner.json"
    _owner(meta, os.getpid())
    result = recover_orphan_lease(lock)
    assert result["verdict"] == "owner_alive" and meta.exists()


def test_dead_owner_with_held_lock_is_not_stolen(tmp_path):
    from ultron_voice.runtime import try_lock_handle, unlock_handle

    lock = tmp_path / "audio.lock"
    lock.write_bytes(b"0")
    _owner(tmp_path / "audio.lock.owner.json", 2_147_483_646)
    with lock.open("a+b") as handle:
        assert try_lock_handle(handle)
        try:
            result = recover_orphan_lease(lock)
        finally:
            unlock_handle(handle)
    assert result["verdict"] == "owner_dead_lock_held"
    assert (tmp_path / "audio.lock.owner.json").exists()


def test_device_lease_recovers_stale_metadata(tmp_path, monkeypatch):
    from ultron_voice import live_audio

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    runtime_dir = tmp_path / "UltronVoice" / "runtime"
    runtime_dir.mkdir(parents=True)
    lock = runtime_dir / "audio-device.lock"
    lock.write_bytes(b"0")
    _owner(runtime_dir / "audio-device.lock.owner.json", 2_147_483_646)
    with live_audio.device_lease():
        owner = json.loads((runtime_dir / "audio-device.lock.owner.json").read_text())
        assert owner["pid"] == os.getpid()
    assert not (runtime_dir / "audio-device.lock.owner.json").exists()
    assert list(runtime_dir.glob("audio-device.lock.orphan-*.json"))
