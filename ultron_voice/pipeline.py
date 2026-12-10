"""Generation-safe streaming conversation pipeline.

Text deltas from a thinking backend are split into sentences; a playback
worker synthesizes and plays them in order. Interrupting bumps a generation,
cancels the active audio turn and discards every late token or sentence, so an
interrupted answer is never resumed or spoken after the fact.

All device access, GameGuard checks and playback bounds stay in the existing
live_audio/live_playback adapters. This module is pure orchestration.
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Iterator

from .memory import ConversationStore

DEFAULT_SYSTEM_PROMPT = (
    "Você é o Ultron Voice, assistente pessoal de voz da AFRANTECH. "
    "Responda em português brasileiro, de forma curta e natural para fala. "
    "Nunca afirme que executou uma ação sem evidência real de ferramenta. "
    "Se uma ação exigir confirmação ou permissão, diga exatamente o que falta."
)


class PipelineError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class TurnMetrics:
    stt_ms: float = 0.0
    llm_first_token_ms: float = 0.0
    llm_total_ms: float = 0.0
    tts_ms: float = 0.0
    playback_ms: float = 0.0
    total_ms: float = 0.0
    sentences: int = 0

    def as_dict(self) -> dict:
        return {
            "stt_ms": round(self.stt_ms, 1),
            "llm_first_token_ms": round(self.llm_first_token_ms, 1),
            "llm_total_ms": round(self.llm_total_ms, 1),
            "tts_ms": round(self.tts_ms, 1),
            "playback_ms": round(self.playback_ms, 1),
            "total_ms": round(self.total_ms, 1),
            "sentences": self.sentences,
        }


@dataclass
class TurnResult:
    text: str
    spoken: int
    interrupted: bool
    truncated: bool
    metrics: TurnMetrics
    generation: int
    model: str | None = None


Think = Callable[[list[dict], threading.Event], Iterable[str]]
Speak = Callable[[str, threading.Event], bytes]
Play = Callable[[bytes, threading.Event], dict]
Listen = Callable[[threading.Event], dict]


def split_sentences(buffer: str, max_chars: int = 180) -> tuple[list[str], str]:
    """Split complete sentences; a long remainder is cut at a word boundary."""
    if max_chars < 20:
        raise ValueError("PIPELINE_INVALID_SENTENCE_LIMIT")
    sentences: list[str] = []
    start = 0
    for index, char in enumerate(buffer):
        if char in ".!?…\n" and (index + 1 == len(buffer) or buffer[index + 1].isspace()):
            sentence = buffer[start:index + 1].strip()
            if sentence:
                sentences.append(sentence)
            start = index + 1
    rest = buffer[start:]
    while len(rest) > max_chars:
        cut = rest.rfind(" ", 0, max_chars)
        if cut <= 0:
            cut = max_chars
        piece = rest[:cut].strip()
        if piece:
            sentences.append(piece)
        rest = rest[cut:]
    return sentences, rest


class VoicePipeline:
    def __init__(
        self,
        *,
        think: Think,
        speak: Speak,
        play: Play,
        store: ConversationStore,
        session_id: str,
        on_event: Callable[[dict], None] | None = None,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        history_limit: int = 16,
        history_max_chars: int = 6000,
        sentence_max_chars: int = 180,
        max_reply_chars: int = 2000,
        clock: Callable[[], float] = time.monotonic,
        model: str | None = None,
    ) -> None:
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("PIPELINE_INVALID_SESSION")
        if not 1 <= history_limit <= 100 or not 100 <= max_reply_chars <= 100_000:
            raise ValueError("PIPELINE_INVALID_LIMITS")
        self.think = think
        self.speak = speak
        self.play = play
        self.store = store
        self.session_id = session_id
        self.on_event = on_event
        self.system_prompt = system_prompt
        self.history_limit = history_limit
        self.history_max_chars = history_max_chars
        self.sentence_max_chars = sentence_max_chars
        self.max_reply_chars = max_reply_chars
        self._clock = clock
        self.model = model
        self._lock = threading.RLock()
        self._generation = 0
        self._cancel: threading.Event | None = None
        self._state = "idle"
        self._last_metrics: TurnMetrics | None = None

    # -- control ---------------------------------------------------------- #
    def interrupt(self) -> bool:
        """Cancel the active turn and make every in-flight result stale."""
        with self._lock:
            self._generation += 1
            cancel = self._cancel
            if cancel is not None:
                cancel.set()
            return True

    def status(self) -> dict:
        with self._lock:
            return {
                "state": self._state,
                "generation": self._generation,
                "session_id": self.session_id,
                "model": self.model,
                "metrics": self._last_metrics.as_dict() if self._last_metrics else None,
            }

    def _emit(self, kind: str, **data) -> None:
        if self.on_event is not None:
            try:
                self.on_event({"kind": kind, **data})
            except Exception:
                pass  # a UI callback never breaks a spoken turn

    # -- one conversation turn -------------------------------------------- #
    def respond(self, user_text: str, *, cancel: threading.Event | None = None) -> TurnResult:
        if not isinstance(user_text, str) or not user_text.strip() or len(user_text) > 4000:
            raise ValueError("PIPELINE_INVALID_USER_TEXT")
        cancel = cancel or threading.Event()
        with self._lock:
            self._generation += 1
            generation = self._generation
            self._cancel = cancel
            self._state = "thinking"
        started = self._clock()
        metrics = TurnMetrics()
        text_parts: list[str] = []
        spoken: list[str] = []
        worker_errors: list[BaseException] = []
        outbox: queue.Queue = queue.Queue(maxsize=4)
        try:
            self.store.append(self.session_id, "user", user_text.strip())
            history = self.store.history(
                self.session_id, limit=self.history_limit,
                max_chars=self.history_max_chars, roles=("user", "assistant"),
            )
            messages = [{"role": "system", "content": self.system_prompt}, *history]
            clean_user = user_text.strip()
            if not (history and history[-1].get("role") == "user"
                    and history[-1].get("content") == clean_user):
                messages.append({"role": "user", "content": clean_user})
            worker = threading.Thread(
                target=self._playback_worker,
                args=(outbox, cancel, generation, metrics, spoken, worker_errors),
                name="ultron-voice-playback", daemon=True,
            )
            worker.start()
            llm_started = self._clock()
            first_token: float | None = None
            buffer = ""
            truncated = False
            total = 0
            failure: BaseException | None = None
            try:
                for delta in self.think(messages, cancel):
                    if cancel.is_set() or generation != self._generation:
                        break
                    if not isinstance(delta, str):
                        raise PipelineError("PIPELINE_INVALID_DELTA")
                    if first_token is None:
                        first_token = self._clock()
                        metrics.llm_first_token_ms = (first_token - llm_started) * 1000
                    remaining = self.max_reply_chars - total
                    if remaining <= 0:
                        truncated = True
                        break
                    if len(delta) > remaining:
                        delta = delta[:remaining]
                        truncated = True
                    text_parts.append(delta)
                    total += len(delta)
                    buffer += delta
                    sentences, buffer = split_sentences(buffer, self.sentence_max_chars)
                    for sentence in sentences:
                        self._offer(outbox, sentence, cancel)
                    if truncated:
                        break
            except BaseException as exc:
                failure = exc
                cancel.set()
            finally:
                metrics.llm_total_ms = (self._clock() - llm_started) * 1000
                if buffer.strip() and not (cancel.is_set() or generation != self._generation):
                    self._offer(outbox, buffer.strip(), cancel)
                self._offer(outbox, None, cancel)
            worker.join(timeout=max(30.0, len(text_parts) * 0.1))
            if worker.is_alive():
                cancel.set()
                worker.join(timeout=10)
                raise PipelineError("PIPELINE_PLAYBACK_STUCK")
            if failure is not None:
                raise failure
            if worker_errors:
                raise PipelineError("PIPELINE_AUDIO_FAILED") from worker_errors[0]
            interrupted = cancel.is_set() or generation != self._generation
            text = "".join(text_parts).strip()
            if text:
                self.store.append(
                    self.session_id, "assistant", text, model=self.model,
                    latency_ms=(self._clock() - started) * 1000,
                    meta={"interrupted": interrupted, "sentences_played": len(spoken),
                          "truncated": truncated},
                )
            metrics.sentences = len(spoken)
            metrics.total_ms = (self._clock() - started) * 1000
            self._last_metrics = metrics
            self._emit("turn_done", text=text, interrupted=interrupted,
                       metrics=metrics.as_dict())
            return TurnResult(text=text, spoken=len(spoken), interrupted=interrupted,
                              truncated=truncated, metrics=metrics,
                              generation=generation, model=self.model)
        finally:
            with self._lock:
                if self._generation == generation:
                    self._cancel = None
                    self._state = "idle"

    def _offer(self, outbox: queue.Queue, item, cancel: threading.Event) -> None:
        while True:
            try:
                outbox.put(item, timeout=0.1)
                return
            except queue.Full:
                if not cancel.is_set():
                    continue
                if item is None:
                    # Always deliver the sentinel: drop one stale sentence.
                    try:
                        outbox.get_nowait()
                    except queue.Empty:
                        pass
                    continue
                return

    def _playback_worker(self, outbox: queue.Queue, cancel: threading.Event,
                         generation: int, metrics: TurnMetrics,
                         spoken: list[str], errors: list[BaseException]) -> None:
        try:
            while True:
                sentence = outbox.get()
                if sentence is None:
                    return
                if cancel.is_set() or generation != self._generation:
                    continue
                started = self._clock()
                wav = self.speak(sentence, cancel)
                metrics.tts_ms += (self._clock() - started) * 1000
                if cancel.is_set() or generation != self._generation:
                    continue
                started = self._clock()
                self.play(wav, cancel)
                metrics.playback_ms += (self._clock() - started) * 1000
                if cancel.is_set() or generation != self._generation:
                    continue
                spoken.append(sentence)
                self._emit("sentence_played", sentence=sentence)
        except BaseException as exc:  # propagate to the turn owner
            errors.append(exc)
            cancel.set()

    # -- fixed spoken reply (commands, errors, confirmations) -------------- #
    def say(self, text: str, *, cancel: threading.Event | None = None) -> TurnResult:
        """Speak a fixed short text without invoking the thinking backend."""
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise ValueError("PIPELINE_INVALID_REPLY_TEXT")
        cancel = cancel or threading.Event()
        with self._lock:
            self._generation += 1
            generation = self._generation
            self._cancel = cancel
            self._state = "speaking"
        metrics = TurnMetrics()
        started = self._clock()
        spoken = 0
        try:
            sentences, rest = split_sentences(text, self.sentence_max_chars)
            if rest.strip():
                sentences.append(rest.strip())
            for sentence in sentences:
                if cancel.is_set() or generation != self._generation:
                    break
                began = self._clock()
                wav = self.speak(sentence, cancel)
                metrics.tts_ms += (self._clock() - began) * 1000
                if cancel.is_set() or generation != self._generation:
                    break
                began = self._clock()
                self.play(wav, cancel)
                metrics.playback_ms += (self._clock() - began) * 1000
                if cancel.is_set() or generation != self._generation:
                    break
                spoken += 1
            interrupted = cancel.is_set() or generation != self._generation
            metrics.sentences = spoken
            metrics.total_ms = (self._clock() - started) * 1000
            self._last_metrics = metrics
            self.store.append(self.session_id, "assistant", text.strip(),
                              model="ultron-command",
                              meta={"fixed_reply": True, "interrupted": interrupted})
            return TurnResult(text=text.strip(), spoken=spoken, interrupted=interrupted,
                              truncated=False, metrics=metrics, generation=generation,
                              model="ultron-command")
        finally:
            with self._lock:
                if self._generation == generation:
                    self._cancel = None
                    self._state = "idle"

    # -- continuous session ------------------------------------------------ #
    def converse(self, listen: Listen, *, cancel: threading.Event | None = None,
                 max_turns: int | None = None) -> int:
        cancel = cancel or threading.Event()
        turns = 0
        while not cancel.is_set() and (max_turns is None or turns < max_turns):
            with self._lock:
                self._state = "listening"
            captured = listen(cancel)
            if cancel.is_set():
                break
            if not isinstance(captured, dict):
                raise PipelineError("PIPELINE_INVALID_CAPTURE")
            transcript = (captured.get("transcript") or "").strip()
            if not transcript:
                continue
            self.respond(transcript, cancel=cancel)
            turns += 1
        return turns


__all__ = [
    "VoicePipeline", "TurnMetrics", "TurnResult", "PipelineError",
    "split_sentences", "DEFAULT_SYSTEM_PROMPT",
]
