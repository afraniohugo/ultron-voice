"""Ultron Voice 2.0 console: continuous turns, commands and operational actions.

The headless ``VoiceApp`` owns wiring and is testable with fakes. The Tk
window is a thin view: workers never touch widgets, they only push events.
Microphone capture happens one bounded turn at a time, with explicit consent.
"""
from __future__ import annotations

import os
import queue
import tempfile
import threading
import traceback
from pathlib import Path
from types import SimpleNamespace

from .actions import ActionAudit, ActionDispatcher, McpToolBackend
from .brain import FallbackThink, McpThink, RouterThink
from .console import VoiceConsole
from .gameguard import game_active
from .live_audio import audio_devices
from .live_playback import play_wav
from .mcp_gateway import McpGateway
from .memory import ConversationStore
from .pipeline import VoicePipeline
from .router_client import RouterClient
from .sapi import SapiTTS, installed_voices
from .settings import VoiceSettings, load_settings
from .stream_capture import capture_and_transcribe


class VoiceApp:
    """Headless wiring for the console; every hardware edge is injectable."""

    def __init__(self, *, settings: VoiceSettings, store=None, gateway=None, router=None,
                 emit=None, capture=None, synth=None, playback=None) -> None:
        self.settings = settings
        self.emit = emit or (lambda event: None)
        self.store = store or ConversationStore()
        self.gateway = gateway or McpGateway()
        self.router = router or RouterClient(
            model=settings.router_model or None,
            preferred_models=("afrantech/gemini-public",),
        )
        self._capture = capture or self._default_capture
        self._synth = synth or self._default_synth
        self._playback = playback or self._default_playback
        self.muted = threading.Event()
        self._loop_thread: threading.Thread | None = None
        self._session_cancel: threading.Event | None = None
        self.think = FallbackThink(
            RouterThink(self.router, allow_public=settings.allow_public_router),
            McpThink(self.gateway),
            on_event=self.emit,
        )
        self.actions = ActionDispatcher(McpToolBackend(self.gateway), audit=ActionAudit())
        self.session_id = self._ensure_session()
        self._rebuild()

    # -- wiring ----------------------------------------------------------- #
    def _ensure_session(self) -> str:
        if self.settings.session_id:
            try:
                if self.store.session_exists(self.settings.session_id):
                    return self.settings.session_id
            except Exception:
                pass
        sid = self.store.new_session("Ultron Voice")
        self.settings.session_id = sid
        self._save_settings()
        return sid

    def _save_settings(self) -> None:
        try:
            self.settings.save()
        except (OSError, ValueError):
            pass

    def _rebuild(self) -> None:
        model = self.settings.router_model or None
        self.pipeline = VoicePipeline(
            think=self.think, speak=self._speak, play=self._play,
            store=self.store, session_id=self.session_id,
            on_event=self.emit, model=model,
        )
        self.console = VoiceConsole(pipeline=self.pipeline, actions=self.actions,
                                    on_event=self.emit)

    def _default_capture(self, cancel, on_level, on_partial):
        if not self.settings.input_device:
            raise RuntimeError("AUDIO_EXPLICIT_DEVICE_REQUIRED")
        return capture_and_transcribe(
            self.settings.input_device, consent=True, cancel=cancel,
            on_level=on_level, on_partial=on_partial,
        )

    def _default_synth(self, text, cancel) -> bytes:
        if not self.settings.voice:
            raise RuntimeError("SAPI_VOICE_REQUIRED")
        if game_active():
            raise RuntimeError("GAMEGUARD_ACTIVE")
        with tempfile.TemporaryDirectory(prefix="ultron_voice_tts_") as folder:
            out = Path(folder) / "reply.wav"
            SapiTTS().synthesize(text, out, SimpleNamespace(model=self.settings.voice))
            return out.read_bytes()

    def _default_playback(self, wav, cancel) -> dict:
        if self.muted.is_set():
            return {"state": "MUTED"}
        if not self.settings.output_device:
            raise RuntimeError("AUDIO_EXPLICIT_DEVICE_REQUIRED")
        return play_wav(wav, self.settings.output_device, consent=True, cancel=cancel)

    # -- edges used by the pipeline --------------------------------------- #
    def _speak(self, text, cancel):
        return self._synth(text, cancel)

    def _play(self, wav, cancel):
        if self.muted.is_set():
            return {"state": "MUTED"}
        return self._playback(wav, cancel)

    def _listen(self, cancel):
        return self._capture(
            cancel,
            lambda frame: self.emit({"kind": "level", **frame}),
            lambda text: self.emit({"kind": "partial", "text": text}),
        )

    # -- public controls -------------------------------------------------- #
    def handle_text(self, text: str):
        outcome = self.console.handle_text(text)
        if outcome.kind == "new_session":
            self.new_session()
        return outcome

    def new_session(self) -> str:
        self.stop()
        if self._loop_thread is not None:
            self._loop_thread.join(timeout=5)
        self.session_id = self.store.new_session("Ultron Voice")
        self.settings.session_id = self.session_id
        self._save_settings()
        self._rebuild()
        self.emit({"kind": "session", "session_id": self.session_id})
        return self.session_id

    def start_once(self) -> bool:
        return self._start_loop(max_turns=1)

    def start_continuous(self) -> bool:
        return self._start_loop(max_turns=None)

    def _start_loop(self, *, max_turns: int | None) -> bool:
        if self._loop_thread is not None and self._loop_thread.is_alive():
            return False
        cancel = threading.Event()
        self._session_cancel = cancel

        def work():
            try:
                self.console.run_continuous(self._listen, cancel=cancel, max_turns=max_turns)
            except Exception as exc:
                self.emit({"kind": "error", "code": str(exc)[:200]})
            finally:
                self.emit({"kind": "loop_stopped"})

        self._loop_thread = threading.Thread(target=work, name="ultron-voice-loop", daemon=True)
        self._loop_thread.start()
        return True

    def stop(self) -> None:
        if self._session_cancel is not None:
            self._session_cancel.set()
        self.pipeline.interrupt()

    @property
    def running(self) -> bool:
        return self._loop_thread is not None and self._loop_thread.is_alive()

    def refresh_devices(self) -> dict:
        data = audio_devices()
        self.emit({"kind": "devices", **data})
        return data

    def refresh_voices(self) -> list[dict]:
        voices = installed_voices()
        self.emit({"kind": "voices", "voices": voices})
        return voices

    def router_status(self) -> dict:
        try:
            caps = self.router.capabilities()
            data = {"ok": True, "models": list(caps.models), "public_only": caps.public_only,
                    "private_peer": caps.private_peer, "local_adapter": caps.local_adapter,
                    "max_chars": caps.max_chars}
        except Exception as exc:
            data = {"ok": False, "code": str(exc)[:120]}
        self.emit({"kind": "connectivity", "router": data})
        return data

    def gateway_status(self) -> dict:
        try:
            tools = self.gateway.list_tools()
            data = {"ok": True, "tools": len(tools)}
        except Exception as exc:
            data = {"ok": False, "code": str(exc)[:120]}
        self.emit({"kind": "connectivity", "ultron": data})
        return data

    def history(self, session_id: str | None = None) -> list[dict]:
        return self.store.messages(session_id or self.session_id)

    def sessions(self) -> list[dict]:
        return self.store.sessions()

    def close(self) -> None:
        self.stop()
        if self._loop_thread is not None:
            self._loop_thread.join(timeout=5)
        self._save_settings()
        try:
            self.gateway.stop()
        except Exception:
            pass
        try:
            self.store.close()
        except Exception:
            pass


# -- Tk view --------------------------------------------------------------- #

def _main() -> None:
    import tkinter as tk
    from tkinter import ttk

    settings = load_settings()
    events: queue.Queue = queue.Queue()
    app = VoiceApp(settings=settings, emit=lambda event: events.put(event))
    root = tk.Tk()
    root.title("Ultron Voice 2.0")
    root.geometry("1040x720")
    root.minsize(880, 620)

    state_var = tk.StringVar(value="Pronto")
    model_var = tk.StringVar(value=settings.router_model or "modelo: automático")
    latency_var = tk.StringVar(value="latência: —")
    conn_var = tk.StringVar(value="conexões: não verificadas")
    partial_var = tk.StringVar(value="")
    mic_var = tk.StringVar(value=settings.input_device)
    out_var = tk.StringVar(value=settings.output_device)
    voice_var = tk.StringVar(value=settings.voice)
    session_var = tk.StringVar()

    outer = ttk.Frame(root, padding=12)
    outer.pack(fill="both", expand=True)
    header = ttk.Frame(outer)
    header.pack(fill="x")
    ttk.Label(header, text="Ultron Voice 2.0", font=("Segoe UI", 18, "bold")).pack(side="left")
    ttk.Label(header, textvariable=state_var, foreground="#0a6").pack(side="right")

    body = ttk.Frame(outer)
    body.pack(fill="both", expand=True, pady=8)
    left = ttk.Frame(body)
    left.pack(side="left", fill="both", expand=True)
    right = ttk.Frame(body, width=300)
    right.pack(side="right", fill="y", padx=(10, 0))

    transcript = tk.Text(left, height=18, wrap="word", font=("Segoe UI", 11))
    transcript.pack(fill="both", expand=True)
    transcript.tag_configure("user", foreground="#0b5", font=("Segoe UI", 11, "bold"))
    transcript.tag_configure("assistant", foreground="#115")
    transcript.tag_configure("system", foreground="#777")
    transcript.configure(state="disabled")

    partial = ttk.Label(left, textvariable=partial_var, foreground="#666")
    partial.pack(fill="x", pady=(4, 0))

    meter = tk.Canvas(left, height=18, background="#111", highlightthickness=0)
    meter.pack(fill="x", pady=6)
    meter_bar = meter.create_rectangle(0, 0, 0, 18, fill="#2c7", outline="")

    entry_row = ttk.Frame(left)
    entry_row.pack(fill="x")
    entry = ttk.Entry(entry_row)
    entry.pack(side="left", fill="x", expand=True)
    send = ttk.Button(entry_row, text="Enviar")
    send.pack(side="left", padx=(6, 0))

    controls = ttk.Frame(left)
    controls.pack(fill="x", pady=8)
    talk = ttk.Button(controls, text="🎙 Falar agora")
    talk.pack(side="left")
    continuous = ttk.Checkbutton(controls, text="Conversa contínua")
    continuous.pack(side="left", padx=8)
    stop = ttk.Button(controls, text="⏹ Interromper")
    stop.pack(side="left")
    mute = ttk.Checkbutton(controls, text="Mudo")
    mute.pack(side="left", padx=8)

    # right column
    ttk.Label(right, text="Microfone").pack(anchor="w")
    mic_combo = ttk.Combobox(right, textvariable=mic_var, state="readonly")
    mic_combo.pack(fill="x", pady=(0, 6))
    ttk.Label(right, text="Saída de áudio").pack(anchor="w")
    out_combo = ttk.Combobox(right, textvariable=out_var, state="readonly")
    out_combo.pack(fill="x", pady=(0, 6))
    ttk.Label(right, text="Perfil vocal (SAPI)").pack(anchor="w")
    voice_combo = ttk.Combobox(right, textvariable=voice_var, state="readonly")
    voice_combo.pack(fill="x", pady=(0, 6))
    refresh = ttk.Button(right, text="Atualizar dispositivos e vozes")
    refresh.pack(fill="x", pady=(0, 10))
    ttk.Label(right, text="Sessões").pack(anchor="w")
    session_combo = ttk.Combobox(right, textvariable=session_var, state="readonly")
    session_combo.pack(fill="x", pady=(0, 6))
    new_session = ttk.Button(right, text="Nova conversa")
    new_session.pack(fill="x", pady=(0, 10))
    check = ttk.Button(right, text="Verificar conexões")
    check.pack(fill="x", pady=(0, 10))
    ttk.Label(right, textvariable=model_var, wraplength=280).pack(anchor="w")
    ttk.Label(right, textvariable=latency_var, wraplength=280).pack(anchor="w", pady=4)
    ttk.Label(right, textvariable=conn_var, wraplength=280, foreground="#555").pack(anchor="w")

    status = ttk.Label(outer, text="Turnos com consentimento explícito. AEC/full-duplex não homologados. "
                                  "Barge-in por botão; nenhuma ação sem recibo.",
                       foreground="#555", wraplength=980)
    status.pack(fill="x")

    def log(role: str, text: str) -> None:
        transcript.configure(state="normal")
        transcript.insert("end", f"{role}: ", role)
        transcript.insert("end", text.strip() + "\n\n")
        transcript.see("end")
        transcript.configure(state="disabled")

    busy = {"value": False}

    def run_worker(fn) -> None:
        if busy["value"]:
            return
        busy["value"] = True
        state_var.set("Executando…")

        def work():
            try:
                fn()
            except Exception as exc:
                events.put({"kind": "error", "code": str(exc)[:200]})
            finally:
                busy["value"] = False
                events.put({"kind": "idle"})

        threading.Thread(target=work, daemon=True).start()

    def save_choices() -> None:
        settings.input_device = mic_var.get()
        settings.output_device = out_var.get()
        settings.voice = voice_var.get()
        settings.continuous = bool(continuous_var.get())
        app.settings = settings
        settings.save()

    continuous_var = tk.BooleanVar(value=False)

    def toggle_continuous() -> None:
        if continuous_var.get():
            app.start_continuous()
            state_var.set("Ouvindo…")
        else:
            app.stop()
            state_var.set("Parado")

    continuous.configure(variable=continuous_var, command=toggle_continuous)

    def push_to_talk() -> None:
        save_choices()
        if app.start_once():
            state_var.set("Ouvindo um turno…")

    def stop_all() -> None:
        app.stop()
        state_var.set("Interrompido")

    def toggle_mute() -> None:
        if mute_var.get():
            app.muted.set()
            app.stop()
        else:
            app.muted.clear()

    mute_var = tk.BooleanVar(value=False)
    mute.configure(variable=mute_var, command=toggle_mute)
    talk.configure(command=push_to_talk)
    stop.configure(command=stop_all)

    def send_text() -> None:
        text = entry.get().strip()
        if not text:
            return
        entry.delete(0, "end")
        log("você", text)

        def work():
            outcome = app.handle_text(text)
            if outcome.kind == "chat" and outcome.result:
                log("ultron", outcome.result.get("text", ""))
                metrics = outcome.result.get("metrics") or {}
                latency_var.set(f"latência: {metrics.get('total_ms', '—')} ms")
        run_worker(work)

    send.configure(command=send_text)
    entry.bind("<Return>", lambda _event: send_text())

    def refresh_all() -> None:
        run_worker(lambda: (app.refresh_devices(), app.refresh_voices()))

    refresh.configure(command=refresh_all)
    check.configure(command=lambda: run_worker(lambda: (app.router_status(), app.gateway_status())))

    def new_session_click() -> None:
        app.new_session()
        transcript.configure(state="normal")
        transcript.delete("1.0", "end")
        transcript.configure(state="disabled")

    new_session.configure(command=new_session_click)

    def load_history(_event=None) -> None:
        label = session_var.get()
        if not label:
            return
        sid = label.split(" ", 1)[0]
        transcript.configure(state="normal")
        transcript.delete("1.0", "end")
        transcript.configure(state="disabled")
        for message in app.history(sid):
            if message["role"] in ("user", "assistant"):
                log("você" if message["role"] == "user" else "ultron", message["content"])

    session_combo.bind("<<ComboboxSelected>>", load_history)

    def refresh_sessions() -> None:
        items = [f"{s['id']} {s['title'] or ''}".strip() for s in app.sessions()]
        session_combo["values"] = items
        if items and not session_var.get():
            session_var.set(items[0])

    refresh_sessions()

    def poll() -> None:
        while True:
            try:
                event = events.get_nowait()
            except queue.Empty:
                break
            kind = event.get("kind")
            if kind == "level":
                width = int(min(1.0, event.get("rms", 0) / 6000.0) * max(1, meter.winfo_width()))
                meter.coords(meter_bar, 0, 0, width, 18)
                meter.itemconfigure(meter_bar, fill="#e33" if event.get("speech") else "#2c7")
            elif kind == "listening":
                meter.coords(meter_bar, 0, 0, 0, 18)
            elif kind == "partial":
                partial_var.set("ouvindo: " + event.get("text", ""))
            elif kind == "transcript":
                meter.coords(meter_bar, 0, 0, 0, 18)
                log("você", event.get("text", ""))
                partial_var.set("")
            elif kind == "chat_done":
                log("ultron", event.get("text", ""))
                metrics = event.get("metrics") or {}
                latency_var.set(f"latência: {metrics.get('total_ms', '—')} ms")
                route = event.get("route") or event.get("model")
                if route:
                    model_var.set(f"rota: {route}" + (f" · {event['model']}" if event.get("model") else ""))
            elif kind == "action_done":
                result = event.get("result") or {}
                log("ultron", f"[{result.get('action')}] {result.get('evidence', '')[:500]}")
                if result.get("duration_ms") is not None:
                    latency_var.set(f"ação: {result['duration_ms']} ms")
            elif kind == "confirmation_required":
                log("sistema", "Ação pendente de confirmação. Diga ou digite: confirme")
            elif kind == "action_error":
                log("sistema", f"Ação não executada: {event.get('code')}")
            elif kind == "session":
                refresh_sessions()
            elif kind == "devices":
                mic_combo["values"] = event.get("input_devices", [])
                out_combo["values"] = [d["name"] for d in event.get("output_devices", [])]
            elif kind == "voices":
                voice_combo["values"] = [v["name"] for v in event.get("voices", [])]
            elif kind == "connectivity":
                parts = []
                for name, data in event.items():
                    if name == "kind":
                        continue
                    parts.append(f"{name}: " + ("ok" if data.get("ok") else str(data.get("code"))))
                conn_var.set("conexões: " + "; ".join(parts))
            elif kind == "error":
                log("sistema", "Erro: " + str(event.get("code")))
                state_var.set("Erro")
            elif kind == "loop_stopped":
                state_var.set("Pronto")
                continuous_var.set(False)
            elif kind == "brain_fallback":
                log("sistema", f"AI Router indisponível ({event.get('reason')}); usando Ultron Brain.")
            elif kind == "idle":
                state_var.set("Pronto")
        root.after(100, poll)

    def on_close() -> None:
        try:
            save_choices()
        except Exception:
            pass
        app.close()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(100, poll)
    root.after(200, refresh_all)
    log("sistema", "Ultron Voice 2.0 pronto. Selecione microfone e saída; nada é aberto automaticamente.")
    root.mainloop()


def main() -> None:
    """Launch the console; a pythonw crash is recorded instead of vanishing."""
    try:
        _main()
    except Exception:
        crash = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "UltronVoice" / "console-crash.log"
        try:
            crash.parent.mkdir(parents=True, exist_ok=True)
            crash.write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        raise


if __name__ == "__main__":
    main()
