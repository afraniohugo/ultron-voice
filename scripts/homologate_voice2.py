"""Repeatable real-evidence homologation for Ultron Voice 2.0.

Runs only local, bounded checks: AI Router discovery (no retry storm), Ultron
Next MCP read-only status, real Vosk ASR on a fixture, real SAPI synthesis to a
WAV (never played aloud), pipeline fixed reply with fake playback, and memory
persistence across a close/reopen. Writes a JSON receipt.

It never captures the microphone, opens an audio output, dispatches a mission,
or changes GameGuard/quota state.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from ultron_voice.actions import ActionDispatcher, ConfirmationRequired, McpToolBackend
from ultron_voice.live_audio import audio_devices  # noqa: F401  (documented, not called)
from ultron_voice.memory import ConversationStore
from ultron_voice.mcp_gateway import McpGateway
from ultron_voice.pipeline import VoicePipeline
from ultron_voice.router_client import RouterClient, RouterError
from ultron_voice.sapi import SapiTTS, installed_voices

GUARD_ROOT = Path(r"E:\IA LOCAL\services\dual_gpu_router")
FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "gttts_pt.wav"
SHARED_DB = Path(r"E:\IA LOCAL\workspace\runtime\ultron_voice\memory.sqlite3")


def timed(fn):
    started = time.perf_counter()
    value = fn()
    return value, round((time.perf_counter() - started) * 1000, 1)


def guard_snapshot() -> dict:
    """Live guard state. Heartbeats change by design, so compare the policy fields."""
    snapshot = {}
    for name in ("game_guard_state.json", "mode.json"):
        path = GUARD_ROOT / name
        if not path.is_file():
            snapshot[name] = {"present": False}
            continue
        raw = path.read_bytes()
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except ValueError:
            data = {}
        snapshot[name] = {
            "present": True,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "game_detected": data.get("game_detected"),
            "mode": data.get("mode"),
            "desired_mode": data.get("desired_mode"),
        }
    return snapshot


def guard_preserved(before: dict, after: dict) -> bool:
    state_before = before.get("game_guard_state.json", {})
    state_after = after.get("game_guard_state.json", {})
    mode_before = before.get("mode.json", {})
    mode_after = after.get("mode.json", {})
    keys = ("game_detected", "mode", "desired_mode")
    same = all(state_before.get(k) == state_after.get(k) for k in keys)
    return (same and mode_before.get("mode") == mode_after.get("mode") == "normal"
            and state_after.get("game_detected") is False)


def check_router(receipt: dict) -> None:
    client = RouterClient(max_retries=0)
    try:
        caps = client.capabilities()
        data = {
            "ready": caps.ready, "version": caps.version, "models": list(caps.models),
            "public_only": caps.public_only, "streaming": caps.streaming,
            "tool_calling": caps.tool_calling, "max_chars": caps.max_chars,
            "local_adapter": caps.local_adapter, "private_peer": caps.private_peer,
            "guard_blocked": caps.guard_blocked,
        }
        try:
            completion = client.complete(
                [{"role": "user", "content": "Responda apenas: OK"}],
                public_safe=True, afra_task="draft_public", max_tokens=10,
            )
            data["public_canary"] = {"ok": True, "text": completion.text[:80],
                                     "model": completion.model, "latency_ms": completion.latency_ms}
        except RouterError as exc:
            data["public_canary"] = {"ok": False, "code": exc.code, "status": exc.status,
                                     "retried": False}
        receipt["router"] = data
    finally:
        client.close()


def check_mcp(receipt: dict) -> None:
    gateway = McpGateway()
    try:
        tools, list_ms = timed(gateway.list_tools)
        dispatcher = ActionDispatcher(McpToolBackend(gateway))
        status, status_ms = timed(lambda: dispatcher.execute("status"))
        gate = {"blocked": False}
        try:
            dispatcher.execute("dispatch_mission",
                               {"prompt": "canário de homologação (não executar)",
                                "harness": "hermes"})
            gate = {"blocked": False, "note": "unexpectedly executed"}
        except ConfirmationRequired as exc:
            gate = {"blocked": True, "code": exc.code,
                    "cancelled": dispatcher.cancel_pending(exc.pending_id)}
        receipt["ultron_next"] = {
            "tools": len(tools), "list_ms": list_ms,
            "status_action_ms": status_ms,
            "status_evidence_head": status["evidence"][:300],
            "mutation_gate": gate,
        }
    finally:
        gateway.stop()


def check_asr(receipt: dict) -> None:
    from backend.engine.asr.vosk_engine import VoskEngine

    engine = VoskEngine()
    first, first_ms = timed(lambda: engine.transcribe(str(FIXTURE), language="pt"))
    warm, warm_ms = timed(lambda: engine.transcribe(str(FIXTURE), language="pt"))
    receipt["asr"] = {"engine": "vosk-small-pt", "fixture": FIXTURE.name,
                      "text": warm, "first_ms": first_ms, "warm_ms": warm_ms,
                      "repeat_consistent": first == warm}


def check_tts(receipt: dict) -> str | None:
    voices = installed_voices()
    portuguese = [v for v in voices if v["culture"].startswith("pt")]
    receipt["sapi_voices"] = voices
    if not portuguese:
        receipt["tts"] = {"ok": False, "code": "NO_PT_VOICE"}
        return None
    voice = portuguese[0]["name"]
    folder = Path(tempfile.mkdtemp(prefix="uv_homolog_"))
    out = folder / "reply.wav"
    _, synth_ms = timed(lambda: SapiTTS().synthesize(
        "Homologação de voz do Ultron concluída.", out, SimpleNamespace(model=voice)))
    import wave
    with wave.open(str(out), "rb") as handle:
        frames, rate = handle.getnframes(), handle.getframerate()
    receipt["tts"] = {"ok": frames > 0, "engine": "Windows_SAPI_CPU", "voice": voice,
                      "rate": rate, "frames": frames,
                      "duration_s": round(frames / rate, 3), "synth_ms": synth_ms,
                      "played_aloud": False}
    return str(out)


def check_pipeline_and_memory(receipt: dict, sapi_wav: str | None) -> None:
    store = ConversationStore(SHARED_DB)
    session_id = store.new_session("voice-2.0-homologacao")
    played: list[int] = []

    def speak(_text, _cancel):
        return Path(sapi_wav).read_bytes() if sapi_wav else b"RIFF-fake"

    pipeline = VoicePipeline(
        think=lambda messages, cancel: iter(()),
        speak=speak,
        play=lambda wav, cancel: played.append(len(wav)) or {"state": "PLAYED"},
        store=store, session_id=session_id,
    )
    turn, say_ms = timed(lambda: pipeline.say("Homologação de voz concluída."))
    store.append(session_id, "user", "marcador de persistência")
    store.close()

    reopened = ConversationStore(SHARED_DB)
    try:
        history = reopened.messages(session_id)
    finally:
        reopened.close()
    receipt["pipeline"] = {
        "fixed_reply_ms": say_ms, "sentences_played": turn.spoken,
        "playback_wavs": len(played), "playback_bytes": sum(played),
        "interrupted": turn.interrupted,
    }
    receipt["memory"] = {
        "db": str(SHARED_DB), "session_id": session_id,
        "persisted_roles": [item["role"] for item in history],
        "persisted_after_reopen": len(history) >= 2,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=r"E:\IA LOCAL\workspace\evidence\ultron_voice_2_0_20261209\HOMOLOGATION.json")
    args = parser.parse_args()
    before = guard_snapshot()
    receipt: dict = {
        "schema": "afrantech.ultron_voice.homologation.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": "OptimusPrime",
        "physical_microphone": "NOT_EXERCISED_OWNER_PRESENCE_REQUIRED",
        "audible_playback": "NOT_EXERCISED_OWNER_PRESENCE_REQUIRED",
    }
    check_router(receipt)
    check_mcp(receipt)
    check_asr(receipt)
    sapi_wav = check_tts(receipt)
    check_pipeline_and_memory(receipt, sapi_wav)
    after = guard_snapshot()
    preserved = guard_preserved(before, after)
    receipt["gameguard"] = {"before": before, "after": after,
                            "preserved": preserved,
                            "note": "heartbeat hashes change by design; policy fields compared"}
    receipt["summary"] = {
        "router_ready": receipt["router"]["ready"],
        "router_private_route": not receipt["router"]["public_only"],
        "ultron_next_tools": receipt["ultron_next"]["tools"],
        "asr_real_text": bool(receipt["asr"]["text"]),
        "tts_real_wav": bool(receipt.get("tts", {}).get("ok")),
        "memory_persisted": receipt["memory"]["persisted_after_reopen"],
        "gameguard_preserved": preserved,
        "llm_reply_route": ("available" if receipt["router"]["public_canary"].get("ok")
                            else "blocked: " + str(receipt["router"]["public_canary"].get("code"))),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(receipt["summary"], ensure_ascii=False, indent=2))
    print("receipt:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
