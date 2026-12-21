import asyncio,json
from ultron_voice import native_mcp as m

def test_native_mcp_tool_schema():
    tools=asyncio.run(m.server.list_tools())
    assert {t.name for t in tools}=={"native_voice_health","native_list_voices","native_generate_speech"}

def test_list_and_route_without_voice_studio(monkeypatch):
    monkeypatch.setattr(m.native_service,"native_list",lambda:{"verified":10})
    monkeypatch.setattr(m.native_service,"native_synthesize",lambda text,profile_id,confirm_lab:{"profile_id":profile_id,"production_enabled":False,"confirm_lab":confirm_lab})
    assert json.loads(asyncio.run(m.native_list_voices()))["verified"]==10
    d=json.loads(asyncio.run(m.native_generate_speech("teste","qwen3-serena",True)))
    assert d["profile_id"]=="qwen3-serena" and d["confirm_lab"] and not d["production_enabled"]
