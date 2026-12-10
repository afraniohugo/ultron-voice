import hashlib
import json

import pytest

from ultron_voice.actions import (
    ActionAudit,
    ActionDenied,
    ActionDispatcher,
    ActionFailed,
    ConfirmationRequired,
)


class FakeBackend:
    def __init__(self, result=None):
        self.calls = []
        self.result = result if result is not None else {"is_error": False, "text": "ok"}
        self.error = None

    def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if self.error:
            raise self.error
        return self.result


def _dispatcher(tmp_path, backend, **kwargs):
    return ActionDispatcher(backend, audit=ActionAudit(tmp_path / "audit.jsonl"), **kwargs)


def test_read_only_status_uses_existing_tool(tmp_path):
    backend = FakeBackend({"is_error": False, "text": "runtime ok", "structured": {"h": 1}})
    out = _dispatcher(tmp_path, backend).execute("status")
    assert out["status"] == "ok" and out["evidence"] == "runtime ok"
    assert backend.calls == [("ultron_status", {})]


def test_unknown_action_and_extra_arguments_are_denied(tmp_path):
    dispatcher = _dispatcher(tmp_path, FakeBackend())
    with pytest.raises(ActionDenied, match="NOT_ALLOWED"):
        dispatcher.execute("ultron_shell", {"command": "dir"})
    with pytest.raises(ActionDenied, match="ARGUMENT_NOT_ALLOWED"):
        dispatcher.execute("status", {"command": "dir"})
    with pytest.raises(ActionDenied, match="MISSING_ARGUMENT"):
        dispatcher.execute("mission_status", {})


def test_mutating_action_needs_single_use_confirmation(tmp_path):
    backend = FakeBackend({"is_error": False, "text": "dispatched", "structured": {"mission_id": "m1"}})
    dispatcher = _dispatcher(tmp_path, backend)
    with pytest.raises(ConfirmationRequired) as exc:
        dispatcher.execute("dispatch_mission", {"prompt": "corrigir", "harness": "hermes"})
    pending = exc.value.pending_id
    assert backend.calls == []
    out = dispatcher.confirm(pending)
    assert out["call_id"] == "m1"
    assert backend.calls == [("ultron_mission_dispatch", {"prompt": "corrigir", "harness": "hermes"})]
    with pytest.raises(ActionDenied, match="UNKNOWN_PENDING"):
        dispatcher.confirm(pending)


def test_pending_action_expires(tmp_path):
    now = [100.0]
    dispatcher = _dispatcher(tmp_path, FakeBackend(), clock=lambda: now[0], pending_ttl_s=10)
    with pytest.raises(ConfirmationRequired) as exc:
        dispatcher.execute("remember", {"key": "k", "content": "c", "source": "s"})
    now[0] = 111.0
    with pytest.raises(ActionDenied, match="EXPIRED"):
        dispatcher.confirm(exc.value.pending_id)


def test_backend_failure_is_reported_and_audited(tmp_path):
    backend = FakeBackend()
    backend.error = RuntimeError("socket down")
    dispatcher = _dispatcher(tmp_path, backend)
    with pytest.raises(ActionFailed, match="BACKEND_FAILED"):
        dispatcher.execute("status")
    line = json.loads((tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert line["status"] == "error" and line["code"] == "ACTION_BACKEND_FAILED"


def test_tool_error_and_missing_evidence_are_failures(tmp_path):
    with pytest.raises(ActionFailed, match="TOOL_ERROR"):
        _dispatcher(tmp_path, FakeBackend({"is_error": True, "text": "denied"})).execute("status")
    with pytest.raises(ActionFailed, match="NO_EVIDENCE"):
        _dispatcher(tmp_path, FakeBackend({"is_error": False, "text": ""})).execute("status")


def test_audit_records_hash_not_content(tmp_path):
    secret_text = "conteúdo privado da conversa"
    _dispatcher(tmp_path, FakeBackend()).execute(
        "remember", {"key": "k", "content": secret_text, "source": "teste"}, confirmed=True)
    lines = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert secret_text not in "\n".join(lines)
    entry = json.loads(lines[-1])
    expected = hashlib.sha256(json.dumps(
        {"key": "k", "content": secret_text, "source": "teste"},
        ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert entry["args_sha256"] == expected
    assert entry["arg_keys"] == ["content", "key", "source"]


def test_open_app_only_from_allowlist(tmp_path):
    launched = []
    dispatcher = _dispatcher(tmp_path, FakeBackend(),
                             local_launcher=lambda app: launched.append(app) or {"pid": 123})
    out = dispatcher.execute("open_app", {"app": "notepad"})
    assert launched == ["notepad"] and out["structured"] == {"pid": 123}
    with pytest.raises(ActionDenied, match="APP_NOT_ALLOWED"):
        dispatcher.execute("open_app", {"app": "cmd"})


def test_audit_failure_after_success_is_reported_not_hidden_as_action_failure(tmp_path):
    blocker = tmp_path / "audit-dir"
    blocker.mkdir()  # a directory cannot be opened as an audit file
    dispatcher = ActionDispatcher(FakeBackend(), audit=ActionAudit(blocker))
    out = dispatcher.execute("status")
    assert out["status"] == "ok" and out["audit_error"] == "ACTION_AUDIT_UNAVAILABLE"


def test_pending_can_be_cancelled(tmp_path):
    dispatcher = _dispatcher(tmp_path, FakeBackend())
    with pytest.raises(ConfirmationRequired) as exc:
        dispatcher.execute("dispatch_mission", {"prompt": "x", "harness": "hermes"})
    assert dispatcher.cancel_pending(exc.value.pending_id) is True
    assert dispatcher.cancel_pending(exc.value.pending_id) is False
