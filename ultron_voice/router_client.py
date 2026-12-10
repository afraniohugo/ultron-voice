"""Authorized client for the existing AFRANTECH AI Router (OpenAI-compatible).

No second router, no automatic credit purchase and no secret in logs. Model
selection is capability-driven: the catalog is authoritative and a request is
refused when no approved model can serve it. Public-only routes require an
explicit public scope and are never used for private conversation by default.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator, Sequence

import httpx

DEFAULT_BASE_URL = os.environ.get("ULTRON_ROUTER_URL", "http://127.0.0.1:18891")
DEFAULT_TOKEN_FILE = os.environ.get(
    "ULTRON_ROUTER_TOKEN_FILE",
    r"E:\IA LOCAL\services\ai-router\secrets\gateway_token",
)
DEFAULT_TOKEN_ENV = "ULTRON_ROUTER_TOKEN"
PUBLIC_TASKS = ("classify_public", "summarize_public", "draft_public")


class RouterError(RuntimeError):
    """Base error carrying only a stable code, never prompt or token text."""

    def __init__(self, code: str, *, status: int | None = None):
        super().__init__(code)
        self.code = code
        self.status = status


class RouterAuthError(RouterError):
    pass


class RouterPolicyError(RouterError):
    pass


class RouterUnavailable(RouterError):
    pass


class RouterCircuitOpen(RouterUnavailable):
    pass


@dataclass(frozen=True)
class RouterCapabilities:
    ready: bool
    version: str
    models: tuple[str, ...]
    public_only: bool
    streaming: bool
    tool_calling: bool
    max_chars: int
    local_adapter: bool
    private_peer: str
    guard_blocked: bool


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    finish_reason: str | None
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float


@dataclass
class _Breaker:
    threshold: int = 3
    cooldown_s: float = 30.0
    failures: int = 0
    open_until: float = 0.0

    def allow(self, now: float) -> bool:
        return self.failures < self.threshold or now >= self.open_until

    def success(self) -> None:
        self.failures = 0
        self.open_until = 0.0

    def failure(self, now: float) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.open_until = now + self.cooldown_s


class RouterClient:
    """Thread-safe client; failures are classified and retried with a bounded budget."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        token: str | None = None,
        token_file: str | os.PathLike[str] | None = DEFAULT_TOKEN_FILE,
        token_env: str = DEFAULT_TOKEN_ENV,
        model: str | None = None,
        preferred_models: Sequence[str] = (),
        timeout: float = 60.0,
        max_retries: int = 2,
        retry_base_s: float = 0.25,
        max_retry_after_s: float = 30.0,
        breaker_threshold: int = 3,
        breaker_cooldown_s: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        clock=time.monotonic,
        sleep=time.sleep,
    ) -> None:
        if not isinstance(base_url, str) or not base_url.startswith(("http://127.0.0.1", "http://localhost")):
            raise ValueError("ROUTER_LOCAL_URL_REQUIRED")
        if max_retries < 0:
            raise ValueError("ROUTER_INVALID_RETRIES")
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._token_file = Path(token_file) if token_file else None
        self._token_env = token_env
        self.model = model
        self.preferred_models = tuple(preferred_models)
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_base_s = retry_base_s
        self.max_retry_after_s = max_retry_after_s
        self._breaker = _Breaker(breaker_threshold, breaker_cooldown_s)
        self._lock = threading.Lock()
        self._clock = clock
        self._sleep = sleep
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout, connect=5.0),
            transport=transport,
            headers={"User-Agent": "ultron-voice/0.2"},
        )
        self._catalog: tuple[float, tuple[str, ...]] | None = None

    def __repr__(self) -> str:  # never include the token
        return f"RouterClient(base_url={self.base_url!r}, model={self.model!r})"

    def close(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    # -- credentials ------------------------------------------------------ #
    def _read_token(self) -> str:
        if self._token:
            return self._token
        value = os.environ.get(self._token_env)
        if value:
            return value.strip()
        if self._token_file is not None:
            try:
                value = self._token_file.read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise RouterAuthError("ROUTER_TOKEN_UNAVAILABLE") from exc
            if value:
                return value
        raise RouterAuthError("ROUTER_TOKEN_UNAVAILABLE")

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._read_token()}"}

    # -- transport -------------------------------------------------------- #
    def _request(self, method: str, path: str, *, json_body: dict | None = None,
                 auth: bool = True) -> httpx.Response:
        headers = self._headers() if auth else {}
        last: RouterError | None = None
        for attempt in range(self.max_retries + 1):
            now = self._clock()
            with self._lock:
                if not self._breaker.allow(now):
                    raise RouterCircuitOpen("ROUTER_CIRCUIT_OPEN")
            try:
                response = self._client.request(method, path, json=json_body, headers=headers)
            except httpx.TimeoutException as exc:
                last = RouterUnavailable("ROUTER_TIMEOUT")
                self._record_failure()
            except httpx.TransportError as exc:
                last = RouterUnavailable("ROUTER_UNREACHABLE")
                self._record_failure()
            else:
                if response.status_code < 400:
                    self._record_success()
                    return response
                code = _error_code(response)
                if response.status_code in (401, 403):
                    raise RouterAuthError(code, status=response.status_code)
                if response.status_code == 400:
                    raise RouterPolicyError(code, status=400)
                if response.status_code == 429:
                    last = RouterUnavailable(code, status=429)
                    last.retry_after = _retry_after(response)  # type: ignore[attr-defined]
                    self._record_failure()
                elif response.status_code >= 500:
                    last = RouterUnavailable(code, status=response.status_code)
                    self._record_failure()
                else:
                    raise RouterPolicyError(code, status=response.status_code)
            if attempt < self.max_retries:
                delay = self.retry_base_s * (2 ** attempt)
                if last is not None and getattr(last, "retry_after", None):
                    delay = min(float(last.retry_after), self.max_retry_after_s)
                self._sleep(delay)
        raise last or RouterUnavailable("ROUTER_UNAVAILABLE")

    def _record_success(self) -> None:
        with self._lock:
            self._breaker.success()

    def _record_failure(self) -> None:
        with self._lock:
            self._breaker.failure(self._clock())

    # -- discovery -------------------------------------------------------- #
    def health(self) -> dict:
        response = self._request("GET", "/health", auth=False)
        try:
            data = response.json()
        except ValueError as exc:
            raise RouterUnavailable("ROUTER_INVALID_HEALTH") from exc
        if not isinstance(data, dict):
            raise RouterUnavailable("ROUTER_INVALID_HEALTH")
        return data

    def models(self, *, refresh: bool = False) -> tuple[str, ...]:
        now = self._clock()
        with self._lock:
            if not refresh and self._catalog and now - self._catalog[0] < 30:
                return self._catalog[1]
        response = self._request("GET", "/v1/models")
        try:
            payload = response.json()
            names = tuple(
                item["id"] for item in payload.get("data", [])
                if isinstance(item, dict) and isinstance(item.get("id"), str)
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise RouterUnavailable("ROUTER_INVALID_CATALOG") from exc
        with self._lock:
            self._catalog = (now, names)
        return names

    def capabilities(self) -> RouterCapabilities:
        health = self.health()
        models = self.models(refresh=True)
        public = health.get("public_capabilities") or {}
        local = health.get("local_adapter") == "enabled"
        models_list = list(models)
        # A lone public model means the gateway cannot serve private chat now.
        public_only = bool(public) and not local and all(
            "public" in name for name in models_list
        )
        return RouterCapabilities(
            ready=health.get("ready") is True,
            version=str(health.get("version", "")),
            models=models,
            public_only=public_only,
            streaming=bool(public.get("streaming", True)) if public_only else True,
            tool_calling=bool(public.get("tool_calling", True)) if public_only else True,
            max_chars=int(public.get("max_chars", 0) or 0),
            local_adapter=local,
            private_peer=str(health.get("editorial_private_peer", "unknown")),
            guard_blocked=bool((health.get("guard") or {}).get("blocked")),
        )

    def select_model(self, preferred: Sequence[str] | None = None) -> str:
        if self.model:
            return self.model
        catalog = self.models()
        for name in tuple(preferred or ()) + self.preferred_models:
            if name in catalog:
                return name
        if len(catalog) == 1:
            return catalog[0]
        if not catalog:
            raise RouterPolicyError("ROUTER_NO_MODEL")
        raise RouterPolicyError("ROUTER_MODEL_SELECTION_AMBIGUOUS")

    # -- inference -------------------------------------------------------- #
    def _payload(self, messages: Sequence[dict], *, model: str | None,
                 max_tokens: int | None, tools: Sequence[dict] | None,
                 stream: bool, public_safe: bool, afra_task: str | None) -> dict:
        if not messages or any(not isinstance(m, dict) or m.get("role") not in
                               ("system", "user", "assistant", "tool") for m in messages):
            raise ValueError("ROUTER_INVALID_MESSAGES")
        payload: dict = {
            "model": model or self.select_model(),
            "messages": [dict(m) for m in messages],
        }
        if max_tokens is not None:
            if not isinstance(max_tokens, int) or not 1 <= max_tokens <= 4096:
                raise ValueError("ROUTER_INVALID_MAX_TOKENS")
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = list(tools)
        if stream:
            payload["stream"] = True
        if public_safe:
            payload["public_safe"] = True
        if afra_task:
            if afra_task not in PUBLIC_TASKS:
                raise ValueError("ROUTER_INVALID_PUBLIC_TASK")
            payload["afra_task"] = afra_task
        return payload

    def complete(
        self,
        messages: Sequence[dict],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        tools: Sequence[dict] | None = None,
        public_safe: bool = False,
        afra_task: str | None = None,
    ) -> Completion:
        payload = self._payload(messages, model=model, max_tokens=max_tokens,
                                tools=tools, stream=False, public_safe=public_safe,
                                afra_task=afra_task)
        started = self._clock()
        response = self._request("POST", "/v1/chat/completions", json_body=payload)
        elapsed = (self._clock() - started) * 1000
        try:
            data = response.json()
            choice = data["choices"][0]
            text = choice["message"]["content"]
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise RouterUnavailable("ROUTER_INVALID_RESPONSE") from exc
        if not isinstance(text, str):
            raise RouterUnavailable("ROUTER_INVALID_RESPONSE")
        return Completion(
            text=text,
            model=str(data.get("model", payload["model"])),
            finish_reason=choice.get("finish_reason"),
            prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
            completion_tokens=int(usage.get("completion_tokens", 0) or 0),
            latency_ms=round(elapsed, 1),
        )

    def stream(
        self,
        messages: Sequence[dict],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        tools: Sequence[dict] | None = None,
        public_safe: bool = False,
        afra_task: str | None = None,
    ) -> Iterator[str]:
        """Yield content deltas from an SSE completion.

        The public-only route rejects streaming; the caller must fall back to
        ``complete`` when the gateway reports that limitation.
        """
        payload = self._payload(messages, model=model, max_tokens=max_tokens,
                                tools=tools, stream=True, public_safe=public_safe,
                                afra_task=afra_task)
        headers = self._headers()
        failure: RouterError | None = None
        for attempt in range(self.max_retries + 1):
            with self._lock:
                if not self._breaker.allow(self._clock()):
                    raise RouterCircuitOpen("ROUTER_CIRCUIT_OPEN")
            emitted = False
            try:
                with self._client.stream("POST", "/v1/chat/completions", json=payload,
                                         headers=headers) as response:
                    if response.status_code >= 400:
                        response.read()
                        code = _error_code(response)
                        if response.status_code in (401, 403):
                            raise RouterAuthError(code, status=response.status_code)
                        if response.status_code == 400:
                            raise RouterPolicyError(code, status=400)
                        if response.status_code == 429 or response.status_code >= 500:
                            failure = RouterUnavailable(code, status=response.status_code)
                            self._record_failure()
                        else:
                            raise RouterPolicyError(code, status=response.status_code)
                    else:
                        try:
                            for line in response.iter_lines():
                                if not line or not line.startswith("data:"):
                                    continue
                                data = line[5:].strip()
                                if data == "[DONE]":
                                    break
                                try:
                                    event = json.loads(data)
                                    delta = event["choices"][0].get("delta", {}).get("content")
                                except (ValueError, KeyError, IndexError, TypeError):
                                    raise RouterUnavailable("ROUTER_INVALID_STREAM") from None
                                if isinstance(delta, str) and delta:
                                    emitted = True
                                    yield delta
                        except httpx.TransportError as exc:
                            if emitted:
                                raise RouterUnavailable("ROUTER_STREAM_INTERRUPTED") from exc
                            failure = RouterUnavailable("ROUTER_STREAM_FAILED")
                            self._record_failure()
                        else:
                            self._record_success()
                            return
            except httpx.TransportError as exc:
                if emitted:
                    raise RouterUnavailable("ROUTER_STREAM_INTERRUPTED") from exc
                failure = RouterUnavailable("ROUTER_STREAM_FAILED")
                self._record_failure()
            if attempt < self.max_retries:
                self._sleep(self.retry_base_s * (2 ** attempt))
        raise failure or RouterUnavailable("ROUTER_UNAVAILABLE")


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _error_code(response: httpx.Response) -> str:
    try:
        payload = response.json()
        error = payload.get("error")
        if isinstance(error, dict) and isinstance(error.get("code"), str):
            return error["code"]
        if isinstance(error, str):
            return error
    except ValueError:
        pass
    return f"ROUTER_HTTP_{response.status_code}"


__all__ = [
    "RouterClient", "RouterCapabilities", "Completion", "RouterError",
    "RouterAuthError", "RouterPolicyError", "RouterUnavailable",
    "RouterCircuitOpen", "PUBLIC_TASKS",
]
