import os
from types import SimpleNamespace

import pytest

from ultron_voice.mcp_gateway import (
    McpAuthError,
    McpGateway,
    normalize_tool_result,
)


def test_normalize_bounds_text_and_keeps_structured():
    item = SimpleNamespace(text="a" * 50)
    result = SimpleNamespace(content=[item], structuredContent={"call_id": "call_1"}, isError=False)
    out = normalize_tool_result(result, max_text=10)
    assert out["text"] == "a" * 10 and out["truncated"] is True
    assert out["structured"] == {"call_id": "call_1"} and out["is_error"] is False


def test_normalize_error_flag():
    out = normalize_tool_result(SimpleNamespace(content=[], isError=True))
    assert out["is_error"] is True and out["text"] == ""


def test_gateway_rejects_non_local_url_and_bad_tool_names():
    with pytest.raises(ValueError, match="LOCAL_URL"):
        McpGateway(url="https://example.com/mcp")
    gateway = McpGateway(token_file=None)
    with pytest.raises(ValueError, match="INVALID_TOOL_NAME"):
        gateway.call_tool("bad tool", {})


def test_missing_token_is_auth_error_not_a_crash(tmp_path):
    gateway = McpGateway(token_file=tmp_path / "absent.token", connect_timeout=2, timeout=2)
    try:
        with pytest.raises(McpAuthError, match="TOKEN_UNAVAILABLE"):
            gateway.call_tool("ultron_status", {})
    finally:
        gateway.stop()


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get("ULTRON_MCP_INTEGRATION") != "1",
                    reason="requires the running authorized Ultron Next MCP")
def test_real_ultron_next_handshake_and_read_only_status():
    gateway = McpGateway()
    try:
        tools = gateway.list_tools()
        assert any(t["name"] == "ultron_status" for t in tools)
        out = gateway.call_tool("ultron_status", {})
        assert out["is_error"] is False and out["text"]
    finally:
        gateway.stop()
