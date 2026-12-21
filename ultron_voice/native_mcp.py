"""Native lab MCP entry point, not started by the legacy bridge."""
from __future__ import annotations
import asyncio,json
from mcp.server.fastmcp import FastMCP
from . import native_service
from .gameguard import game_active

server=FastMCP("ultron-voice-native-lab")

@server.tool()
async def native_voice_health() -> str:
    """Read native readiness without loading a model."""
    d=await asyncio.to_thread(native_service.native_list)
    return json.dumps({"scope":"laboratory_only","production_enabled":False,"verified":d["verified"],"game_active":await asyncio.to_thread(game_active)},ensure_ascii=False)

@server.tool()
async def native_list_voices() -> str:
    """List local profiles and validated sample receipts."""
    return json.dumps(await asyncio.to_thread(native_service.native_list),ensure_ascii=False)

@server.tool()
async def native_generate_speech(text: str, profile_id: str, confirm_lab: bool=False) -> str:
    """Generate local draft only, never publish or use VoiceStudio."""
    return json.dumps(await asyncio.to_thread(native_service.native_synthesize,text,profile_id,confirm_lab=confirm_lab),ensure_ascii=False)

def main():
    asyncio.run(server.run_stdio_async())

if __name__=="__main__":
    main()
