"""Allowlisted operational actions for the voice assistant.

Every real action goes through an existing authorized backend (Ultron Next MCP
or a fixed local app allowlist), is confirm-gated when mutating, and leaves an
audit record with a hash of the arguments - never their content.

The assistant may only report success when the backend returned evidence.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

AUDIT_PATH = Path(os.environ.get(
    "ULTRON_VOICE_ACTION_AUDIT",
    r"E:\IA LOCAL\logs\ultron_voice\actions\audit.jsonl",
))
MAX_PAYLOAD = 20_000
LOCAL_APPS = {
    "notepad": "notepad.exe",
    "calculadora": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
}


class ActionError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class ActionDenied(ActionError):
    pass


class ConfirmationRequired(ActionError):
    def __init__(self, pending_id: str):
        super().__init__("ACTION_CONFIRMATION_REQUIRED")
        self.pending_id = pending_id


class ActionFailed(ActionError):
    pass


@dataclass(frozen=True)
class ActionSpec:
    name: str
    description: str
    tool: str | None = None
    allowed_args: tuple[str, ...] = ()
    required_args: tuple[str, ...] = ()
    read_only: bool = True
    requires_confirmation: bool = False


DEFAULT_ACTIONS: dict[str, ActionSpec] = {
    "status": ActionSpec(
        "status", "Estado do runtime Ultron/AFRANTECH", "ultron_status"),
    "brain_status": ActionSpec(
        "brain_status", "Estado da IA do Ultron e da rota no AI Router", "ultron_brain_status"),
    "mission_list": ActionSpec(
        "mission_list", "Listar missões em andamento", "ultron_mission_list",
        allowed_args=("state", "limit")),
    "mission_status": ActionSpec(
        "mission_status", "Consultar uma missão", "ultron_mission_status",
        allowed_args=("mission_id",), required_args=("mission_id",)),
    "memory_search": ActionSpec(
        "memory_search", "Buscar na memória compartilhada", "ultron_memory_search",
        allowed_args=("query", "scope", "limit"), required_args=("query",)),
    "file_list": ActionSpec(
        "file_list", "Listar arquivos autorizados", "ultron_fs_list",
        allowed_args=("path", "recursive", "max_depth", "pattern", "include_hidden", "limit")),
    "file_read": ActionSpec(
        "file_read", "Ler um arquivo autorizado", "ultron_fs_read",
        allowed_args=("path", "offset", "limit"), required_args=("path",)),
    "screenshot": ActionSpec(
        "screenshot", "Capturar a tela do PC", "ultron_screenshot"),
    "dispatch_mission": ActionSpec(
        "dispatch_mission", "Delegar uma missão a um harness (Hermes/OpenCode/etc.)",
        "ultron_mission_dispatch",
        allowed_args=("prompt", "harness", "mission_id", "model", "agent", "cwd", "title",
                      "idempotency_key", "archive", "max_runtime_ms", "max_attempts",
                      "fallback_models", "fallback_harnesses", "auto_recover"),
        required_args=("prompt", "harness"), read_only=False, requires_confirmation=True),
    "remember": ActionSpec(
        "remember", "Gravar um fato na memória compartilhada", "ultron_memory_remember",
        allowed_args=("key", "content", "source", "scope"),
        required_args=("key", "content", "source"), read_only=False,
        requires_confirmation=True),
    "open_app": ActionSpec(
        "open_app", "Abrir um aplicativo permitido", None,
        allowed_args=("app",), required_args=("app",), read_only=False),
}


class ToolBackend(Protocol):
    def call_tool(self, name: str, arguments: dict) -> dict: ...


class McpToolBackend:
    """Adapter from McpGateway to the dispatcher's narrow contract."""

    def __init__(self, gateway):
        self.gateway = gateway

    def call_tool(self, name: str, arguments: dict) -> dict:
        return self.gateway.call_tool(name, arguments)


class ActionAudit:
    def __init__(self, path: str | os.PathLike[str] | None = AUDIT_PATH):
        self.path = Path(path) if path is not None else None
        self._lock = threading.Lock()

    def record(self, event: dict) -> None:
        if self.path is None:
            return
        line = json.dumps(event, ensure_ascii=False, sort_keys=True)
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError:
                # Audit failure must never silently authorize an action.
                raise ActionFailed("ACTION_AUDIT_UNAVAILABLE") from None


@dataclass
class PendingAction:
    id: str
    action: str
    arguments: dict
    created: float
    expires: float


@dataclass
class ActionResult:
    action: str
    tool: str | None
    evidence: str
    structured: object = None
    duration_ms: float = 0.0
    call_id: str | None = None

    def as_dict(self) -> dict:
        return {
            "status": "ok",
            "action": self.action,
            "tool": self.tool,
            "evidence": self.evidence,
            "structured": self.structured,
            "duration_ms": self.duration_ms,
            "call_id": self.call_id,
        }


class ActionDispatcher:
    def __init__(
        self,
        backend: ToolBackend,
        *,
        audit: ActionAudit | None = None,
        actions: dict[str, ActionSpec] | None = None,
        clock: Callable[[], float] = time.monotonic,
        pending_ttl_s: float = 120.0,
        local_launcher: Callable[[str], dict] | None = None,
    ) -> None:
        self.backend = backend
        self.audit = audit if audit is not None else ActionAudit()
        self.actions = dict(actions or DEFAULT_ACTIONS)
        self._clock = clock
        self._ttl = pending_ttl_s
        self._local_launcher = local_launcher or _launch_app
        self._pending: dict[str, PendingAction] = {}
        self._lock = threading.Lock()

    # -- validation ------------------------------------------------------- #
    def spec(self, name: str) -> ActionSpec:
        if not isinstance(name, str) or name not in self.actions:
            raise ActionDenied("ACTION_NOT_ALLOWED")
        return self.actions[name]

    def _validate(self, spec: ActionSpec, arguments: dict | None) -> dict:
        args = {} if arguments is None else arguments
        if not isinstance(args, dict):
            raise ActionDenied("ACTION_INVALID_ARGUMENTS")
        extra = set(args) - set(spec.allowed_args)
        if extra:
            raise ActionDenied("ACTION_ARGUMENT_NOT_ALLOWED")
        missing = set(spec.required_args) - set(args)
        if missing:
            raise ActionDenied("ACTION_MISSING_ARGUMENT")
        for key, value in args.items():
            _validate_value(key, value)
        if len(json.dumps(args, ensure_ascii=False)) > MAX_PAYLOAD:
            raise ActionDenied("ACTION_PAYLOAD_TOO_LARGE")
        return dict(args)

    # -- execution -------------------------------------------------------- #
    def propose(self, name: str, arguments: dict | None = None) -> dict:
        spec = self.spec(name)
        args = self._validate(spec, arguments)
        pending = PendingAction(
            id="act_" + uuid.uuid4().hex,
            action=name,
            arguments=args,
            created=self._clock(),
            expires=self._clock() + self._ttl,
        )
        self._audit(name, spec.tool, args, "pending", None, 0.0, pending.id)
        with self._lock:
            now = self._clock()
            for key in [key for key, item in self._pending.items() if item.expires < now]:
                self._pending.pop(key, None)
            if len(self._pending) >= 32:
                oldest = min(self._pending.values(), key=lambda item: item.created)
                self._pending.pop(oldest.id, None)
            self._pending[pending.id] = pending
        return {
            "status": "confirmation_required",
            "pending_id": pending.id,
            "action": name,
            "description": spec.description,
            "arg_keys": sorted(args),
            "expires_in_s": self._ttl,
        }

    def confirm(self, pending_id: str) -> dict:
        with self._lock:
            pending = self._pending.pop(pending_id, None)
        if pending is None:
            raise ActionDenied("ACTION_UNKNOWN_PENDING")
        if self._clock() > pending.expires:
            raise ActionDenied("ACTION_PENDING_EXPIRED")
        return self.execute(pending.action, pending.arguments, confirmed=True)

    def cancel_pending(self, pending_id: str) -> bool:
        with self._lock:
            return self._pending.pop(pending_id, None) is not None

    def execute(self, name: str, arguments: dict | None = None, *,
                confirmed: bool = False) -> dict:
        spec = self.spec(name)
        args = self._validate(spec, arguments)
        if spec.requires_confirmation and not confirmed:
            proposal = self.propose(name, args)
            raise ConfirmationRequired(proposal["pending_id"])
        started = self._clock()
        try:
            if spec.tool is None:
                result = self._run_local(spec, args)
            else:
                raw = self.backend.call_tool(spec.tool, args)
                result = self._from_mcp(spec, raw)
        except ActionError as exc:
            try:
                self._audit(name, spec.tool, args, "error", exc.code,
                            (self._clock() - started) * 1000, None)
            except ActionError:
                pass
            raise
        except Exception:
            try:
                self._audit(name, spec.tool, args, "error", "ACTION_BACKEND_FAILED",
                            (self._clock() - started) * 1000, None)
            except ActionError:
                pass
            raise ActionFailed("ACTION_BACKEND_FAILED") from None
        result.duration_ms = round((self._clock() - started) * 1000, 1)
        payload = result.as_dict()
        try:
            self._audit(name, spec.tool, args, "ok", None, result.duration_ms, None)
        except ActionError:
            # The action really ran; report the audit gap instead of a false failure.
            payload["audit_error"] = "ACTION_AUDIT_UNAVAILABLE"
        return payload

    def _from_mcp(self, spec: ActionSpec, raw: dict) -> ActionResult:
        if not isinstance(raw, dict):
            raise ActionFailed("ACTION_INVALID_RESULT")
        if raw.get("is_error"):
            raise ActionFailed("ACTION_TOOL_ERROR")
        text = raw.get("text")
        structured = raw.get("structured")
        if not isinstance(text, str):
            text = ""
        if not text.strip() and structured is None:
            raise ActionFailed("ACTION_NO_EVIDENCE")
        call_id = None
        if isinstance(structured, dict):
            for key in ("call_id", "approval_id", "mission_id", "receipt_id"):
                value = structured.get(key)
                if isinstance(value, str) and value:
                    call_id = value
                    break
        return ActionResult(spec.name, spec.tool, text[:4000], structured, call_id=call_id)

    def _run_local(self, spec: ActionSpec, args: dict) -> ActionResult:
        if spec.name != "open_app":
            raise ActionDenied("ACTION_LOCAL_NOT_ALLOWED")
        app = args.get("app")
        if app not in LOCAL_APPS:
            raise ActionDenied("ACTION_APP_NOT_ALLOWED")
        receipt = self._local_launcher(app)
        if not isinstance(receipt, dict) or not receipt:
            raise ActionFailed("ACTION_NO_EVIDENCE")
        return ActionResult(spec.name, None, json.dumps(receipt, sort_keys=True),
                            structured=receipt)

    def _audit(self, action: str, tool: str | None, args: dict, status: str,
               code: str | None, duration_ms: float, pending_id: str | None) -> None:
        canonical = json.dumps(args, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        self.audit.record({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "action": action,
            "tool": tool,
            "arg_keys": sorted(args),
            "args_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            "status": status,
            "code": code,
            "duration_ms": round(duration_ms, 1),
            "pending_id": pending_id,
        })


def _validate_value(key: str, value) -> None:
    if isinstance(value, str):
        if not value or len(value) > 200_000 or "\x00" in value:
            raise ActionDenied("ACTION_INVALID_ARGUMENT_VALUE")
        return
    if isinstance(value, bool) or isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ActionDenied("ACTION_INVALID_ARGUMENT_VALUE")
        return
    if isinstance(value, list) and len(value) <= 8 and all(isinstance(v, str) for v in value):
        return
    raise ActionDenied("ACTION_INVALID_ARGUMENT_VALUE")


def _launch_app(app: str) -> dict:
    exe = LOCAL_APPS[app]
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen([exe], close_fds=True, creationflags=flags)
    return {"app": app, "pid": proc.pid}


__all__ = [
    "ActionDispatcher", "ActionSpec", "ActionResult", "ActionAudit",
    "ActionError", "ActionDenied", "ActionFailed", "ConfirmationRequired",
    "DEFAULT_ACTIONS", "LOCAL_APPS", "McpToolBackend", "ToolBackend",
]
