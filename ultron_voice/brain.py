"""Thinking adapters for the conversation pipeline.

Order is Cloud First / Local Last over already-authorized infrastructure:
the AI Router is the primary path; the Ultron Next Brain tool is the fallback
when the router cannot serve a private request. No new router or provider.

A public-only router route is never fed private conversation by default: it
requires an explicit opt-in and receives a single public-safe user message.
"""
from __future__ import annotations

import json
import threading
from typing import Iterable, Iterator

from .router_client import (
    RouterAuthError,
    RouterClient,
    RouterError,
    RouterPolicyError,
    RouterUnavailable,
)


class BrainError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class BrainUnavailable(BrainError):
    pass


def _last_user(messages: list[dict]) -> str:
    for message in reversed(messages):
        if message.get("role") == "user" and isinstance(message.get("content"), str):
            return message["content"]
    raise ValueError("BRAIN_NO_USER_MESSAGE")


class RouterThink:
    """Stream from AI Router; refuse private content on a public-only route."""

    def __init__(self, router: RouterClient, *, allow_public: bool = False,
                 max_tokens: int = 512, public_task: str = "draft_public",
                 public_max_chars: int = 1200) -> None:
        self.router = router
        self.allow_public = allow_public
        self.max_tokens = max_tokens
        self.public_task = public_task
        self.public_max_chars = public_max_chars

    def capabilities(self):
        return self.router.capabilities()

    def __call__(self, messages: list[dict], cancel: threading.Event) -> Iterator[str]:
        if cancel.is_set():
            return
        try:
            caps = self.capabilities()
        except RouterError as exc:
            raise BrainUnavailable(exc.code) from exc
        if caps.guard_blocked:
            raise BrainUnavailable("GAMEGUARD_ACTIVE")
        if caps.public_only:
            if not self.allow_public:
                raise BrainUnavailable("PRIVATE_ROUTE_UNAVAILABLE")
            prompt = _last_user(messages).strip()
            limit = min(self.public_max_chars, caps.max_chars or self.public_max_chars)
            if not prompt or len(prompt) > limit:
                raise BrainUnavailable("PUBLIC_MESSAGE_LIMIT")
            try:
                completion = self.router.complete(
                    [{"role": "user", "content": prompt}],
                    public_safe=True, afra_task=self.public_task, max_tokens=self.max_tokens,
                )
            except RouterError as exc:
                raise BrainUnavailable(exc.code) from exc
            if completion.text:
                yield completion.text
            return
        try:
            try:
                yield from self.router.stream(messages, max_tokens=self.max_tokens)
            except RouterPolicyError as exc:
                # Some routes accept only non-streaming completions.
                if exc.status != 400:
                    raise
                completion = self.router.complete(messages, max_tokens=self.max_tokens)
                if completion.text:
                    yield completion.text
        except (RouterAuthError, RouterUnavailable, RouterPolicyError) as exc:
            raise BrainUnavailable(exc.code) from exc


def extract_brain_text(result: dict) -> str:
    """Read the Brain reply from structured content or a JSON text envelope."""
    if not isinstance(result, dict):
        raise BrainUnavailable("BRAIN_INVALID_RESULT")
    if result.get("is_error"):
        raise BrainUnavailable("BRAIN_TOOL_ERROR")
    structured = result.get("structured")
    if isinstance(structured, dict):
        for key in ("reply", "response", "text", "content", "message"):
            value = structured.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    text = result.get("text")
    if not isinstance(text, str):
        raise BrainUnavailable("BRAIN_INVALID_RESULT")
    stripped = text.strip()
    if not stripped:
        raise BrainUnavailable("BRAIN_EMPTY_REPLY")
    try:
        payload = json.loads(stripped)
    except ValueError:
        return stripped
    if isinstance(payload, dict):
        for key in ("reply", "response", "text", "content", "message"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return stripped


def chunk_text(text: str, size: int = 40) -> Iterator[str]:
    if size < 1:
        raise ValueError("BRAIN_INVALID_CHUNK")
    for start in range(0, len(text), size):
        yield text[start:start + size]


class McpThink:
    """Fallback through the existing Ultron Next Brain tool (authorized MCP)."""

    def __init__(self, gateway, *, tool: str = "ultron_brain_chat",
                 max_history: int = 10, chunk_size: int = 40) -> None:
        self.gateway = gateway
        self.tool = tool
        self.max_history = max_history
        self.chunk_size = chunk_size

    def __call__(self, messages: list[dict], cancel: threading.Event) -> Iterator[str]:
        if cancel.is_set():
            return
        prompt = _last_user(messages)
        history = [
            {"role": m["role"], "content": m["content"]}
            for m in messages
            if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
        ][-self.max_history:]
        if history and history[-1]["role"] == "user" and history[-1]["content"] == prompt:
            history = history[:-1]
        try:
            result = self.gateway.call_tool(self.tool, {"prompt": prompt, "history": history})
        except Exception as exc:
            raise BrainUnavailable("BRAIN_TOOL_UNAVAILABLE") from exc
        text = extract_brain_text(result)
        for chunk in chunk_text(text, self.chunk_size):
            if cancel.is_set():
                return
            yield chunk


class FallbackThink:
    """Try primary, fall back only when it reports unavailability."""

    def __init__(self, primary, fallback, *, on_event=None) -> None:
        self.primary = primary
        self.fallback = fallback
        self.on_event = on_event
        self.last_used = "primary"
        self.last_reason: str | None = None

    def __call__(self, messages: list[dict], cancel: threading.Event) -> Iterator[str]:
        emitted = False
        try:
            for chunk in self.primary(messages, cancel):
                emitted = True
                yield chunk
            self.last_used = "primary"
        except BrainUnavailable as exc:
            if cancel.is_set() or emitted or exc.code == "GAMEGUARD_ACTIVE":
                raise
            self.last_reason = exc.code
            self.last_used = "fallback"
            if self.on_event is not None:
                try:
                    self.on_event({"kind": "brain_fallback", "reason": exc.code})
                except Exception:
                    pass
            yield from self.fallback(messages, cancel)


__all__ = [
    "BrainError", "BrainUnavailable", "RouterThink", "McpThink",
    "FallbackThink", "extract_brain_text", "chunk_text",
]
