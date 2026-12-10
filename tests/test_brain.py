import json
import threading
from types import SimpleNamespace

import pytest

from ultron_voice.brain import (
    BrainUnavailable,
    FallbackThink,
    McpThink,
    RouterThink,
    extract_brain_text,
    chunk_text,
)
from ultron_voice.router_client import RouterCapabilities, RouterPolicyError


class FakeRouter:
    def __init__(self, *, public_only=False, chunks=("Olá", "!")):
        self.public_only = public_only
        self.chunks = chunks
        self.calls = []

    def capabilities(self):
        return RouterCapabilities(ready=True, version="0.2", models=("m",),
                                  public_only=self.public_only, streaming=not self.public_only,
                                  tool_calling=not self.public_only, max_chars=1200,
                                  local_adapter=False, private_peer="unavailable",
                                  guard_blocked=False)

    def stream(self, messages, **kwargs):
        self.calls.append(("stream", messages, kwargs))
        yield from self.chunks

    def complete(self, messages, **kwargs):
        self.calls.append(("complete", messages, kwargs))
        return SimpleNamespace(text="".join(self.chunks))


def test_private_route_streams_by_default():
    router = FakeRouter()
    out = list(RouterThink(router)([{"role": "user", "content": "segredo"}], threading.Event()))
    assert "".join(out) == "Olá!"
    assert router.calls[0][0] == "stream"


def test_public_only_route_refuses_private_conversation():
    router = FakeRouter(public_only=True)
    with pytest.raises(BrainUnavailable, match="PRIVATE_ROUTE_UNAVAILABLE"):
        list(RouterThink(router)([{"role": "user", "content": "segredo"}], threading.Event()))
    assert router.calls == []


def test_public_opt_in_sends_one_public_message_without_history():
    router = FakeRouter(public_only=True)
    think = RouterThink(router, allow_public=True)
    messages = [{"role": "system", "content": "sistema"},
                {"role": "user", "content": "antiga"},
                {"role": "assistant", "content": "resposta"},
                {"role": "user", "content": "notícia pública"}]
    list(think(messages, threading.Event()))
    kind, sent, kwargs = router.calls[0]
    assert kind == "complete" and sent == [{"role": "user", "content": "notícia pública"}]
    assert kwargs["public_safe"] is True and kwargs["afra_task"] == "draft_public"


def test_stream_policy_falls_back_to_complete():
    class Router(FakeRouter):
        def stream(self, messages, **kwargs):
            raise RouterPolicyError("cloud_public_nonstream_only", status=400)
            yield  # pragma: no cover

    router = Router()
    out = list(RouterThink(router)([{"role": "user", "content": "oi"}], threading.Event()))
    assert "".join(out) == "Olá!" and router.calls[0][0] == "complete"


def test_extract_brain_text_variants():
    assert extract_brain_text({"text": json.dumps({"reply": "certo"})}) == "certo"
    assert extract_brain_text({"structured": {"response": "ok"}}) == "ok"
    assert extract_brain_text({"text": "direto"}) == "direto"
    with pytest.raises(BrainUnavailable, match="TOOL_ERROR"):
        extract_brain_text({"is_error": True, "text": "x"})
    with pytest.raises(BrainUnavailable, match="EMPTY"):
        extract_brain_text({"text": "   "})


class FakeGateway:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def call_tool(self, name, args):
        self.calls.append((name, args))
        return self.result


def test_mcp_think_sends_bounded_history_and_chunks_reply():
    gateway = FakeGateway({"text": json.dumps({"reply": "resposta longa"})})
    messages = [{"role": "system", "content": "s"},
                {"role": "user", "content": "um"},
                {"role": "assistant", "content": "dois"},
                {"role": "user", "content": "agora"}]
    out = list(McpThink(gateway, chunk_size=5)(messages, threading.Event()))
    assert "".join(out) == "resposta longa" and len(out) > 1
    name, args = gateway.calls[0]
    assert name == "ultron_brain_chat" and args["prompt"] == "agora"
    assert args["history"] == [{"role": "user", "content": "um"},
                               {"role": "assistant", "content": "dois"}]


def test_fallback_only_on_unavailability():
    def unavailable(messages, cancel):
        raise BrainUnavailable("PRIVATE_ROUTE_UNAVAILABLE")
        yield  # pragma: no cover

    def fallback(messages, cancel):
        yield "reserva"

    think = FallbackThink(unavailable, fallback)
    assert "".join(think([{"role": "user", "content": "x"}], threading.Event())) == "reserva"
    assert think.last_used == "fallback" and think.last_reason == "PRIVATE_ROUTE_UNAVAILABLE"

    def broken(messages, cancel):
        raise ValueError("bug")
        yield  # pragma: no cover

    with pytest.raises(ValueError):
        list(FallbackThink(broken, fallback)([{"role": "user", "content": "x"}], threading.Event()))


def test_no_fallback_after_partial_output_or_during_gameguard():
    def partial(messages, cancel):
        yield "parcial"
        raise BrainUnavailable("ROUTER_TIMEOUT")

    def fallback(messages, cancel):
        yield "reserva"

    with pytest.raises(BrainUnavailable):
        list(FallbackThink(partial, fallback)([{"role": "user", "content": "x"}],
                                              threading.Event()))

    def guarded(messages, cancel):
        raise BrainUnavailable("GAMEGUARD_ACTIVE")
        yield  # pragma: no cover

    with pytest.raises(BrainUnavailable, match="GAMEGUARD"):
        list(FallbackThink(guarded, fallback)([{"role": "user", "content": "x"}],
                                              threading.Event()))


def test_chunk_text_rejects_zero():
    with pytest.raises(ValueError, match="INVALID_CHUNK"):
        list(chunk_text("abc", 0))
