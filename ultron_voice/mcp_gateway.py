"""Threaded client for the authorized Ultron Next MCP server.

One persistent streamable-HTTP session owned by a background event loop.
Callers use the synchronous ``call_tool`` from any thread. The bearer token is
read from an existing protected file and never logged or returned.

This module does not start a second gateway: it connects to the running
Ultron Next endpoint that already owns the tools, permissions and audit trail.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

DEFAULT_URL = os.environ.get("ULTRON_MCP_URL", "http://127.0.0.1:8768/mcp")
DEFAULT_TOKEN_FILE = os.environ.get(
    "ULTRON_MCP_TOKEN_FILE",
    r"C:\Users\Afranio\AppData\Local\UltronCommander\user-state\secrets\opencode-local.token",
)
_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{2,80}$")
MAX_RESULT_TEXT = 100_000


class McpError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class McpAuthError(McpError):
    pass


class McpUnavailable(McpError):
    pass


def normalize_tool_result(result: Any, *, max_text: int = MAX_RESULT_TEXT) -> dict:
    """Convert an MCP CallToolResult to a bounded plain dict."""
    texts: list[str] = []
    for item in getattr(result, "content", None) or []:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            texts.append(text)
    joined = "\n".join(texts)
    structured = getattr(result, "structuredContent", None)
    if structured is None:
        structured = getattr(result, "structured_content", None)
    return {
        "is_error": bool(getattr(result, "isError", False) or getattr(result, "is_error", False)),
        "text": joined[:max_text],
        "truncated": len(joined) > max_text,
        "structured": structured,
    }


class McpGateway:
    """Synchronous facade over one MCP session; reconnects on the next call."""

    def __init__(
        self,
        *,
        url: str = DEFAULT_URL,
        token_file: str | os.PathLike[str] | None = DEFAULT_TOKEN_FILE,
        timeout: float = 30.0,
        connect_timeout: float = 15.0,
        client_name: str = "ultron-voice",
    ) -> None:
        if not isinstance(url, str) or not url.startswith(("http://127.0.0.1", "http://localhost")):
            raise ValueError("MCP_LOCAL_URL_REQUIRED")
        if not 0 < timeout <= 300 or not 0 < connect_timeout <= 60:
            raise ValueError("MCP_INVALID_TIMEOUT")
        self.url = url
        self._token_file = Path(token_file) if token_file else None
        self.timeout = timeout
        self.connect_timeout = connect_timeout
        self.client_name = client_name
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._session = None
        self._stack: contextlib.AsyncExitStack | None = None
        self._failures = 0

    # -- lifecycle -------------------------------------------------------- #
    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            loop = asyncio.new_event_loop()
            thread = threading.Thread(
                target=self._run_loop, args=(loop,),
                name="ultron-voice-mcp", daemon=True,
            )
            self._loop = loop
            self._thread = thread
            thread.start()

    def _run_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        try:
            loop.run_forever()
        finally:
            try:
                loop.run_until_complete(self._close_async())
            except Exception:
                pass
            loop.close()

    def stop(self) -> None:
        with self._lock:
            loop, thread = self._loop, self._thread
            self._loop = self._thread = None
        if loop is None:
            return
        with contextlib.suppress(Exception):
            asyncio.run_coroutine_threadsafe(self._close_async(), loop).result(timeout=10)
        loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread.is_alive():
            thread.join(timeout=10)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *args):
        self.stop()

    def _read_token(self) -> str:
        if self._token_file is None:
            raise McpAuthError("MCP_TOKEN_UNAVAILABLE")
        try:
            token = self._token_file.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise McpAuthError("MCP_TOKEN_UNAVAILABLE") from exc
        if not token:
            raise McpAuthError("MCP_TOKEN_UNAVAILABLE")
        return token

    async def _ensure(self) -> None:
        if self._session is not None:
            return
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        token = self._read_token()
        stack = contextlib.AsyncExitStack()
        try:
            transport = await asyncio.wait_for(
                stack.enter_async_context(streamablehttp_client(
                    self.url, headers={"Authorization": f"Bearer {token}"},
                )),
                timeout=self.connect_timeout,
            )
            read, write = transport[0], transport[1]
            session = await asyncio.wait_for(
                stack.enter_async_context(ClientSession(read, write)),
                timeout=self.connect_timeout,
            )
            await asyncio.wait_for(session.initialize(), timeout=self.connect_timeout)
        except Exception as exc:
            with contextlib.suppress(Exception):
                await stack.aclose()
            self._failures += 1
            raise McpUnavailable("MCP_CONNECT_FAILED") from exc
        self._session = session
        self._stack = stack

    async def _close_async(self) -> None:
        stack, self._stack = self._stack, None
        self._session = None
        if stack is not None:
            with contextlib.suppress(Exception):
                await stack.aclose()

    async def _call_async(self, name: str, arguments: dict) -> dict:
        await self._ensure()
        try:
            result = await asyncio.wait_for(
                self._session.call_tool(name, arguments), timeout=self.timeout,
            )
        except asyncio.TimeoutError as exc:
            await self._close_async()
            raise McpUnavailable("MCP_TIMEOUT") from exc
        except Exception as exc:
            await self._close_async()
            raise McpUnavailable("MCP_CALL_FAILED") from exc
        return normalize_tool_result(result)

    # -- public API ------------------------------------------------------- #
    def call_tool(self, name: str, arguments: dict | None = None,
                  *, timeout: float | None = None) -> dict:
        if not isinstance(name, str) or not _TOOL_NAME.match(name):
            raise ValueError("MCP_INVALID_TOOL_NAME")
        args = {} if arguments is None else arguments
        if not isinstance(args, dict) or len(json.dumps(args, ensure_ascii=False)) > 200_000:
            raise ValueError("MCP_INVALID_ARGUMENTS")
        self.start()
        loop = self._loop
        if loop is None:
            raise McpUnavailable("MCP_LOOP_UNAVAILABLE")
        future = asyncio.run_coroutine_threadsafe(self._call_async(name, args), loop)
        try:
            return future.result(timeout=timeout or (self.timeout + self.connect_timeout + 5))
        except McpError:
            raise
        except Exception as exc:
            future.cancel()
            raise McpUnavailable("MCP_CALL_FAILED") from exc

    def list_tools(self) -> list[dict]:
        """Names and descriptions only; schemas stay with the server."""
        self.start()
        loop = self._loop
        if loop is None:
            raise McpUnavailable("MCP_LOOP_UNAVAILABLE")

        async def _list():
            await self._ensure()
            result = await asyncio.wait_for(self._session.list_tools(), timeout=self.timeout)
            return [{"name": t.name, "description": (t.description or "")[:300]}
                    for t in result.tools]

        future = asyncio.run_coroutine_threadsafe(_list(), loop)
        try:
            return future.result(timeout=self.timeout + self.connect_timeout + 5)
        except McpError:
            raise
        except Exception as exc:
            future.cancel()
            raise McpUnavailable("MCP_LIST_FAILED") from exc


__all__ = [
    "McpGateway", "McpError", "McpAuthError", "McpUnavailable",
    "normalize_tool_result", "DEFAULT_URL", "DEFAULT_TOKEN_FILE",
]
