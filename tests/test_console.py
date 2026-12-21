import threading
from types import SimpleNamespace

import pytest

from ultron_voice.actions import ActionDenied, ActionDispatcher, ActionAudit, ConfirmationRequired
from ultron_voice.console import VoiceConsole, summarize_result


class FakePipeline:
    def __init__(self):
        self.spoken = []
        self.responses = []
        self.interrupted = False

    def say(self, text):
        self.spoken.append(text)
        return SimpleNamespace(text=text)

    def respond(self, text):
        self.responses.append(text)
        return SimpleNamespace(text="resposta", interrupted=False,
                               metrics=SimpleNamespace(as_dict=lambda: {"total_ms": 1}))

    def interrupt(self):
        self.interrupted = True


class FakeActions:
    def __init__(self, error=None):
        self.calls = []
        self.error = error
        self.confirmed = []

    def execute(self, name, args):
        self.calls.append((name, args))
        if self.error:
            raise self.error
        return {"status": "ok", "action": name, "tool": "t", "evidence": '{"state": "pronto"}',
                "structured": None, "duration_ms": 1, "call_id": None}

    def confirm(self, pending_id):
        self.confirmed.append(pending_id)
        return {"status": "ok", "action": "dispatch_mission", "tool": "t",
                "evidence": "dispatched", "structured": None, "duration_ms": 1,
                "call_id": "m1"}

    def cancel_pending(self, pending_id):
        return True


def _console(pipeline=None, actions=None):
    return VoiceConsole(pipeline=pipeline or FakePipeline(), actions=actions)


def test_plain_text_goes_to_conversation():
    pipeline = FakePipeline()
    outcome = _console(pipeline).handle_text("qual é a capital do Brasil?")
    assert outcome.kind == "chat" and pipeline.responses == ["qual é a capital do Brasil?"]


def test_action_result_is_spoken_from_evidence():
    pipeline = FakePipeline()
    actions = FakeActions()
    outcome = _console(pipeline, actions).handle_text("status")
    assert outcome.kind == "action" and actions.calls == [("status", {})]
    assert pipeline.spoken == ["status: pronto"]


def test_confirmation_flow_is_single_use():
    pipeline = FakePipeline()
    actions = FakeActions(error=ConfirmationRequired("act_123"))
    console = _console(pipeline, actions)
    first = console.handle_text("delegue ao hermes corrigir")
    assert first.kind == "confirmation_required" and console.pending_id == "act_123"
    second = console.handle_text("confirme")
    assert second.kind == "action" and actions.confirmed == ["act_123"]
    assert console.pending_id is None
    third = console.handle_text("confirme")
    assert third.kind == "chat"  # no pending: normal conversation


def test_action_error_never_claims_success():
    pipeline = FakePipeline()
    console = _console(pipeline, FakeActions(error=ActionDenied("ACTION_APP_NOT_ALLOWED")))
    outcome = console.handle_text("abra o cmd")
    assert outcome.kind == "action_error" and outcome.code == "ACTION_APP_NOT_ALLOWED"
    assert "Não consegui" in pipeline.spoken[0]
    assert "concluído" not in pipeline.spoken[0]


def test_interrupt_command():
    pipeline = FakePipeline()
    assert _console(pipeline).handle_text("pare").kind == "interrupted"
    assert pipeline.interrupted is True


def test_summary_never_invents_details():
    assert summarize_result({"action": "x", "evidence": "raw text"}) == "x concluído. raw text"
    assert summarize_result({"action": "x"}) == "x concluído, com recibo do servidor."


def test_continuous_loop_until_cancel():
    pipeline = FakePipeline()
    console = _console(pipeline)
    turns = iter([{"transcript": "um"}, {"transcript": ""}, {"transcript": "dois"}])
    count = console.run_continuous(lambda cancel: next(turns, {"transcript": ""}), max_turns=3)
    assert count == 2 and pipeline.responses == ["um", "dois"]


def test_push_to_talk_stops_after_one_attempt_even_without_speech():
    pipeline = FakePipeline()
    console = _console(pipeline)
    calls = []
    count = console.run_continuous(lambda cancel: calls.append(1) or {"transcript": ""},
                                   max_turns=1)
    assert count == 0 and len(calls) == 1
