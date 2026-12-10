"""Operational resilience primitives for Ultron Voice.

Structured JSONL logs with secret redaction, bounded health probes, a
single-watchdog with backoff and circuit opening, and orphan-lease recovery
that never steals a lock still held by a live process.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

SECRET_MARKERS = ("token", "secret", "password", "api_key", "apikey",
                  "authorization", "credential", "cookie")


def redact(fields: dict) -> dict:
    out: dict = {}
    for key, value in fields.items():
        if any(marker in str(key).lower() for marker in SECRET_MARKERS):
            out[key] = "[redacted]"
        elif isinstance(value, dict):
            out[key] = redact(value)
        elif isinstance(value, str) and len(value) > 2000:
            out[key] = value[:2000] + "…"
        else:
            out[key] = value
    return out


class JsonlLogger:
    """Append-only structured log with size rotation; thread-safe."""

    def __init__(self, path: str | os.PathLike[str], *, max_bytes: int = 5_000_000,
                 backups: int = 3) -> None:
        if max_bytes < 1024 or not 0 <= backups <= 9:
            raise ValueError("LOG_INVALID_ROTATION")
        self.path = Path(path)
        self.max_bytes = max_bytes
        self.backups = backups
        self._lock = threading.Lock()

    def log(self, level: str, event: str, **fields) -> dict:
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "level": str(level)[:20],
            "event": str(event)[:120],
            "id": uuid.uuid4().hex[:12],
            **redact(fields),
        }
        line = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._rotate_if_needed(len(line) + 1)
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                return record  # logging never breaks the caller
        return record

    def _rotate_if_needed(self, incoming: int) -> None:
        try:
            size = self.path.stat().st_size
        except OSError:
            return
        if size + incoming <= self.max_bytes:
            return
        for index in range(self.backups, 0, -1):
            source = self.path if index == 1 else self.path.with_name(
                f"{self.path.name}.{index - 1}")
            target = self.path.with_name(f"{self.path.name}.{index}")
            if source.exists():
                os.replace(source, target)
        if self.backups == 0:
            self.path.unlink(missing_ok=True)


def health_report(checks: dict[str, Callable[[], object]], *, timeout_s: float = 5.0) -> dict:
    """Run bounded probes; one timeout never blocks the report."""
    if not isinstance(checks, dict) or not checks:
        raise ValueError("HEALTH_NO_CHECKS")
    if not 0 < timeout_s <= 60:
        raise ValueError("HEALTH_INVALID_TIMEOUT")
    results: dict[str, dict] = {}
    executor = ThreadPoolExecutor(max_workers=min(8, len(checks)))
    started = time.monotonic()
    try:
        futures = {}
        for name, probe in checks.items():
            if not callable(probe):
                raise ValueError("HEALTH_INVALID_PROBE")
            futures[name] = (probe, executor.submit(probe))
        for name, (probe, future) in futures.items():
            began = time.monotonic()
            try:
                detail = future.result(timeout=timeout_s)
                results[name] = {"ok": True, "detail": _bounded(detail),
                                 "latency_ms": round((time.monotonic() - began) * 1000, 1)}
            except FutureTimeout:
                results[name] = {"ok": False, "detail": "timeout",
                                 "latency_ms": round((time.monotonic() - began) * 1000, 1)}
            except Exception as exc:
                results[name] = {"ok": False, "detail": type(exc).__name__,
                                 "latency_ms": round((time.monotonic() - began) * 1000, 1)}
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    return {"ok": all(item["ok"] for item in results.values()),
            "checks": results,
            "total_ms": round((time.monotonic() - started) * 1000, 1)}


def _bounded(value) -> object:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = str(value)
    return text[:500]


@dataclass
class Watchdog:
    """One watchdog for one supervised component; no duplicate monitors."""

    probe: Callable[[], object]
    restart: Callable[[], object]
    interval_s: float = 10.0
    backoff_base_s: float = 5.0
    backoff_max_s: float = 60.0
    max_restarts: int = 5
    window_s: float = 300.0
    logger: JsonlLogger | None = None
    clock: Callable[[], float] = time.monotonic
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)
    _restarts: list[float] = field(default_factory=list, init=False)
    _failures: int = field(default=0, init=False)
    _open_until: float = field(default=0.0, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="ultron-voice-watchdog",
                                            daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=max(5.0, self.interval_s))

    def tick(self) -> str:
        """One supervision step; returns OK, RESTARTED, BACKOFF or CIRCUIT_OPEN."""
        now = self.clock()
        with self._lock:
            if now < self._open_until:
                return "CIRCUIT_OPEN"
            self._restarts = [t for t in self._restarts if now - t <= self.window_s]
            if len(self._restarts) >= self.max_restarts:
                self._open_until = now + self.backoff_max_s
                self._log("error", "watchdog_circuit_open", restarts=len(self._restarts))
                return "CIRCUIT_OPEN"
        try:
            self.probe()
        except Exception as exc:
            with self._lock:
                self._failures += 1
                failures = self._failures
                delay = min(self.backoff_base_s * (2 ** (failures - 1)), self.backoff_max_s)
            self._log("warn", "watchdog_probe_failed", failures=failures,
                      error=type(exc).__name__, backoff_s=delay)
            if self._stop.wait(delay):
                return "BACKOFF"
            try:
                self.restart()
            except Exception as restart_exc:
                self._log("error", "watchdog_restart_failed",
                          error=type(restart_exc).__name__)
                return "BACKOFF"
            with self._lock:
                self._restarts.append(self.clock())
            self._log("info", "watchdog_restarted", failures=failures)
            return "RESTARTED"
        else:
            with self._lock:
                if self._failures:
                    self._log("info", "watchdog_recovered", failures=self._failures)
                self._failures = 0
            return "OK"

    def _run(self) -> None:
        while not self._stop.is_set():
            self.tick()
            if self._stop.wait(self.interval_s):
                break

    def _log(self, level: str, event: str, **fields) -> None:
        if self.logger is not None:
            self.logger.log(level, event, **fields)


# -- orphan leases -------------------------------------------------------- #

def pid_alive(pid: int) -> bool:
    """Conservative check: True when the PID exists or cannot be verified."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        return True
    import ctypes as C
    from ctypes import wintypes as W
    kernel32 = C.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    kernel32.OpenProcess.restype = C.c_void_p
    kernel32.CloseHandle.argtypes = [C.c_void_p]
    kernel32.CloseHandle.restype = W.BOOL
    handle = kernel32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
    if not handle:
        error = C.get_last_error()
        return error == 5  # access denied means the process exists
    kernel32.CloseHandle(handle)
    return True


def try_lock_handle(handle) -> bool:
    """Non-blocking exclusive byte lock matching live_audio.device_lease."""
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def unlock_handle(handle) -> None:
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_UN)


def write_lease_owner(lock_path: Path, *, purpose: str = "audio") -> Path:
    meta = lock_path.with_name(lock_path.name + ".owner.json")
    payload = {"pid": os.getpid(), "purpose": purpose,
               "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    tmp = meta.with_name(meta.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, meta)
    return meta


def clear_lease_owner(lock_path: Path) -> None:
    meta = lock_path.with_name(lock_path.name + ".owner.json")
    try:
        current = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if current.get("pid") == os.getpid():
        meta.unlink(missing_ok=True)


def recover_orphan_lease(lock_path: str | os.PathLike[str]) -> dict:
    """Archive owner metadata only when its process is dead and the lock is free."""
    path = Path(lock_path)
    meta = path.with_name(path.name + ".owner.json")
    evidence = {"lock": str(path), "metadata": str(meta), "verdict": "no_metadata",
                "action": "none", "lock_free": None, "owner_pid": None,
                "owner_alive": None, "archived_to": None}
    try:
        owner = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return evidence
    pid = owner.get("pid") if isinstance(owner, dict) else None
    evidence["owner_pid"] = pid
    if not isinstance(pid, int):
        evidence["verdict"] = "invalid_metadata"
        return evidence
    alive = pid_alive(pid)
    evidence["owner_alive"] = alive
    if alive:
        evidence["verdict"] = "owner_alive"
        return evidence
    try:
        with path.open("a+b") as handle:
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            locked = try_lock_handle(handle)
            evidence["lock_free"] = locked
            if not locked:
                evidence["verdict"] = "owner_dead_lock_held"
                return evidence
            try:
                archive = meta.with_name(
                    meta.name.replace(".owner.json",
                                      f".orphan-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json"))
                os.replace(meta, archive)
                evidence.update(verdict="owner_dead", action="recovered",
                                archived_to=str(archive))
            finally:
                unlock_handle(handle)
    except OSError:
        evidence["verdict"] = "inspection_failed"
    return evidence


__all__ = [
    "JsonlLogger", "redact", "health_report", "Watchdog", "pid_alive",
    "try_lock_handle", "unlock_handle", "write_lease_owner", "clear_lease_owner",
    "recover_orphan_lease",
]
