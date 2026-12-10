"""Headless controller for the Ultron Voice console.

Turns a transcript into either a deterministic allowlisted action or a normal
conversation turn. Every action result is summarized from real evidence; the
controller never announces success that the backend did not return.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass

from .actions import ActionDispatcher, ActionError, ConfirmationRequired
from .commands import Command, parse_command
from .pipeline import VoicePipeline


@dataclass
class ConsoleOutcome:
    kind: str
    command: Command
    result: dict | None = None
    code: str | None = None

    def as_dict(self) -> dict:
        return {"kind": self.kind, "text": self.command.text,
                "action": self.command.action, "result": self.result, "code": self.code}


def summarize_result(result: dict) -> str:
    """Short spoken summary, strictly bounded by the returned evidence."""
    action = str(result.get("action") or "ação")
    evidence = result.get("evidence")
    data = None
    if isinstance(evidence, str) and evidence.strip():
        try:
            data = json.loads(evidence)
        except ValueError:
            data = None
    if isinstance(data, dict):
        for key in ("summary", "message", "state", "status", "phase"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return f"{action}: {value.strip()[:240]}"
        for key in ("missions", "items", "results"):
            value = data.get(key)
            if isinstance(value, list):
                return f"{action}: {len(value)} item(ns) retornado(s)."
    if isinstance(evidence, str) and evidence.strip():
        flat = " ".join(evidence.split())
        return f"{action} concluído. {flat[:240]}"
    return f"{action} concluído, com recibo do servidor."


class VoiceConsole:
    def __init__(self, *, pipeline: VoicePipeline,
                 actions: ActionDispatcher | None = None,
                 on_event=None) -> None:
        self.pipeline = pipeline
        self.actions = actions
        self.on_event = on_event
        self._pending: str | None = None
        self._lock = threading.Lock()

    @property
    def pending_id(self) -> str | None:
        with self._lock:
            return self._pending

    def _emit(self, kind: str, **data) -> None:
        if self.on_event is not None:
            try:
                self.on_event({"kind": kind, **data})
            except Exception:
                pass

    def _say(self, text: str) -> None:
        try:
            self.pipeline.say(text)
        except Exception:
            self._emit("speech_error", text=text)

    def handle_text(self, text: str) -> ConsoleOutcome:
        with self._lock:
            pending = self._pending
        command = parse_command(text, pending_id=pending)

        if command.kind == "interrupt":
            self.pipeline.interrupt()
            self._emit("interrupted")
            return ConsoleOutcome("interrupted", command)

        if command.kind == "confirm":
            if not pending or self.actions is None:
                command = Command("chat", command.text)
            else:
                with self._lock:
                    self._pending = None
                try:
                    result = self.actions.confirm(pending)
                except ActionError as exc:
                    self._say(f"Não consegui confirmar: {exc.code}.")
                    self._emit("action_error", code=exc.code)
                    return ConsoleOutcome("action_error", command, code=exc.code)
                self._say(summarize_result(result))
                self._emit("action_done", result=result)
                return ConsoleOutcome("action", command, result=result)

        if command.kind == "cancel_pending":
            with self._lock:
                self._pending = None
            if self.actions is not None and pending:
                self.actions.cancel_pending(pending)
            self._say("Ação pendente cancelada.")
            return ConsoleOutcome("cancelled", command)

        if command.kind == "action":
            if self.actions is None:
                self._say("As ações operacionais não estão conectadas nesta sessão.")
                return ConsoleOutcome("action_unavailable", command,
                                      code="ACTION_UNAVAILABLE")
            try:
                result = self.actions.execute(command.action, command.args)
            except ConfirmationRequired as exc:
                with self._lock:
                    self._pending = exc.pending_id
                self._say("Essa ação precisa de confirmação. Diga confirme para executar.")
                self._emit("confirmation_required", pending_id=exc.pending_id,
                           action=command.action)
                return ConsoleOutcome("confirmation_required", command,
                                      result={"pending_id": exc.pending_id})
            except ActionError as exc:
                self._say(f"Não consegui executar: {exc.code}.")
                self._emit("action_error", code=exc.code)
                return ConsoleOutcome("action_error", command, code=exc.code)
            self._say(summarize_result(result))
            self._emit("action_done", result=result)
            return ConsoleOutcome("action", command, result=result)

        if command.kind in ("new_session", "quit"):
            self._emit(command.kind)
            return ConsoleOutcome(command.kind, command)

        turn = self.pipeline.respond(command.text)
        self._emit("chat_done", text=turn.text, interrupted=turn.interrupted,
                   metrics=turn.metrics.as_dict(), model=getattr(turn, "model", None),
                   route=getattr(getattr(self.pipeline, "think", None), "last_used", None))
        return ConsoleOutcome("chat", command, result={
            "text": turn.text, "interrupted": turn.interrupted,
            "metrics": turn.metrics.as_dict(),
        })

    def run_continuous(self, listen, *, cancel: threading.Event | None = None,
                       max_turns: int | None = None) -> int:
        cancel = cancel or threading.Event()
        turns = 0
        attempts = 0
        while not cancel.is_set() and (max_turns is None or attempts < max_turns):
            self._emit("listening")
            captured = listen(cancel)
            attempts += 1
            if cancel.is_set():
                break
            transcript = (captured or {}).get("transcript") if isinstance(captured, dict) else ""
            if isinstance(transcript, str) and transcript.strip():
                self._emit("transcript", text=transcript)
                self.handle_text(transcript)
                turns += 1
        return turns


__all__ = ["VoiceConsole", "ConsoleOutcome", "summarize_result"]
