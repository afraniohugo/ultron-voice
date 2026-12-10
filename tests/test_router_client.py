import json

import httpx
import pytest

from ultron_voice.router_client import (
    RouterAuthError,
    RouterCircuitOpen,
    RouterClient,
    RouterPolicyError,
    RouterUnavailable,
)


def _client(handler, tmp_path, **kwargs):
    token = tmp_path / "token"
    token.write_text("test-token-value", encoding="utf-8")
    kwargs.setdefault("sleep", lambda _s: None)
    return RouterClient(token_file=token, transport=httpx.MockTransport(handler), **kwargs)


def _json(payload, status=200, headers=None):
    return httpx.Response(status, json=payload, headers=headers)


def test_health_needs_no_token_and_models_use_bearer(tmp_path):
    seen = []

    def handler(request):
        seen.append((request.url.path, request.headers.get("Authorization")))
        if request.url.path == "/health":
            return _json({"ready": True, "version": "0.2"})
        return _json({"object": "list", "data": [{"id": "afrantech/gemini-public"}]})

    client = _client(handler, tmp_path)
    assert client.health()["ready"] is True
    assert client.models() == ("afrantech/gemini-public",)
    assert seen == [("/health", None), ("/v1/models", "Bearer test-token-value")]
    assert "test-token-value" not in repr(client)


def test_complete_returns_text_and_usage(tmp_path):
    def handler(request):
        body = json.loads(request.content)
        assert body["model"] == "afrantech/gemini-public"
        assert "public_safe" not in body
        return _json({"model": "afrantech/gemini-public", "choices": [
            {"message": {"content": "Olá"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2}})

    client = _client(handler, tmp_path, model="afrantech/gemini-public")
    out = client.complete([{"role": "user", "content": "oi"}])
    assert out.text == "Olá" and out.completion_tokens == 2 and out.finish_reason == "stop"


def test_public_scope_fields_are_explicit(tmp_path):
    def handler(request):
        body = json.loads(request.content)
        assert body["public_safe"] is True and body["afra_task"] == "draft_public"
        return _json({"choices": [{"message": {"content": "ok"}}]})

    client = _client(handler, tmp_path, model="afrantech/gemini-public")
    assert client.complete([{"role": "user", "content": "texto público"}],
                           public_safe=True, afra_task="draft_public").text == "ok"
    with pytest.raises(ValueError, match="PUBLIC_TASK"):
        client.complete([{"role": "user", "content": "x"}], afra_task="private_chat")


def test_unauthorized_is_not_retried(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return _json({"error": {"code": "unauthorized"}}, status=401)

    client = _client(handler, tmp_path, model="m", max_retries=5)
    with pytest.raises(RouterAuthError, match="unauthorized"):
        client.complete([{"role": "user", "content": "oi"}])
    assert calls == ["/v1/chat/completions"]


def test_429_honours_retry_after_then_succeeds(tmp_path):
    attempts = []
    sleeps = []

    def handler(request):
        attempts.append(1)
        if len(attempts) < 3:
            return _json({"error": {"code": "quota_admission_denied"}}, status=429,
                         headers={"Retry-After": "2"})
        return _json({"choices": [{"message": {"content": "ok"}}]})

    client = _client(handler, tmp_path, model="m", max_retries=2, sleep=sleeps.append)
    assert client.complete([{"role": "user", "content": "oi"}]).text == "ok"
    assert len(attempts) == 3 and sleeps == [2.0, 2.0]


def test_5xx_exhausts_budget_and_opens_circuit(tmp_path):
    now = [0.0]
    calls = []

    def handler(request):
        calls.append(1)
        return _json({"error": {"code": "upstream_error"}}, status=503)

    client = _client(handler, tmp_path, model="m", max_retries=2,
                     breaker_threshold=3, breaker_cooldown_s=10, clock=lambda: now[0])
    with pytest.raises(RouterUnavailable):
        client.complete([{"role": "user", "content": "oi"}])
    assert len(calls) == 3
    with pytest.raises(RouterCircuitOpen):
        client.complete([{"role": "user", "content": "oi"}])
    assert len(calls) == 3
    now[0] = 11.0
    with pytest.raises(RouterUnavailable):
        client.complete([{"role": "user", "content": "oi"}])


def test_model_selection_prefers_configured_order(tmp_path):
    def handler(request):
        if request.url.path == "/health":
            return _json({"ready": True})
        return _json({"data": [{"id": "a"}, {"id": "b"}]})

    client = _client(handler, tmp_path, preferred_models=("b", "a"))
    assert client.select_model() == "b"
    client.preferred_models = ()
    with pytest.raises(RouterPolicyError, match="AMBIGUOUS"):
        client.select_model()


def test_capabilities_detect_public_only_route(tmp_path):
    def handler(request):
        if request.url.path == "/health":
            return _json({"ready": True, "version": "0.2", "local_adapter": "disabled",
                          "editorial_private_peer": "unavailable",
                          "guard": {"blocked": False},
                          "public_capabilities": {"streaming": False, "tool_calling": False,
                                                  "max_chars": 1200}})
        return _json({"data": [{"id": "afrantech/gemini-public"}]})

    caps = _client(handler, tmp_path).capabilities()
    assert caps.public_only is True and caps.streaming is False and caps.max_chars == 1200
    assert caps.private_peer == "unavailable"


def test_stream_yields_content_deltas(tmp_path):
    def handler(request):
        body = json.loads(request.content)
        assert body["stream"] is True
        events = [
            b'data: {"choices":[{"delta":{"content":"Ol"}}]}\n\n',
            b'data: {"choices":[{"delta":{"content":"\xc3\xa1"}}]}\n\n',
            b"data: [DONE]\n\n",
        ]
        return httpx.Response(200, content=b"".join(events),
                              headers={"content-type": "text/event-stream"})

    client = _client(handler, tmp_path, model="m")
    assert "".join(client.stream([{"role": "user", "content": "oi"}])) == "Olá"


def test_stream_retries_before_first_chunk(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return _json({"error": {"code": "upstream_error"}}, status=503)
        return httpx.Response(200, content=b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n',
                              headers={"content-type": "text/event-stream"})

    client = _client(handler, tmp_path, model="m", max_retries=1)
    assert "".join(client.stream([{"role": "user", "content": "oi"}])) == "ok"
    assert len(calls) == 2


def test_stream_never_retries_after_partial_output(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)

        def broken():
            yield b'data: {"choices":[{"delta":{"content":"Oi"}}]}\n\n'
            raise httpx.ReadError("connection lost")

        return httpx.Response(200, content=broken(),
                              headers={"content-type": "text/event-stream"})

    client = _client(handler, tmp_path, model="m", max_retries=3)
    received = []
    with pytest.raises(RouterUnavailable, match="STREAM_INTERRUPTED"):
        for chunk in client.stream([{"role": "user", "content": "oi"}]):
            received.append(chunk)
    assert received == ["Oi"] and len(calls) == 1
