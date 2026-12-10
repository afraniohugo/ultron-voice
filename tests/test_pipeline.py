import threading

import pytest

from ultron_voice.memory import ConversationStore
from ultron_voice.pipeline import PipelineError, VoicePipeline, split_sentences


def _think(chunks, captured=None, gate=None):
    def think(messages, cancel):
        if captured is not None:
            captured.append(messages)
        for index, chunk in enumerate(chunks):
            if gate is not None and index == 1:
                gate.wait(5)
            if cancel.is_set():
                return
            yield chunk
    return think


class Recorder:
    def __init__(self):
        self.spoken = []
        self.played = []
        self.lock = threading.Lock()

    def speak(self, text, cancel):
        with self.lock:
            self.spoken.append(text)
        return b"WAV:" + text.encode()

    def play(self, wav, cancel):
        with self.lock:
            self.played.append(wav)
        return {"state": "PLAYED"}


def _pipeline(tmp_path, think, recorder, **kwargs):
    store = ConversationStore(tmp_path / "memory.sqlite3")
    sid = kwargs.pop("session_id", None) or store.new_session("teste")
    return VoicePipeline(think=think, speak=recorder.speak, play=recorder.play,
                         store=store, session_id=sid, **kwargs), store, sid


def test_split_sentences_keeps_decimal_and_splits_long_text():
    sentences, rest = split_sentences("Preço 3.5 reais. Pronto! resta")
    assert sentences == ["Preço 3.5 reais.", "Pronto!"]
    assert rest == " resta"
    long = "palavra " * 30
    sentences, rest = split_sentences(long, max_chars=40)
    assert sentences and all(len(s) <= 40 for s in sentences)
    assert len(rest) <= 40


def test_full_turn_streams_sentences_and_persists(tmp_path):
    recorder = Recorder()
    pipeline, store, sid = _pipeline(
        tmp_path, _think(["Olá! ", "Como vai? ", "Tudo bem."]), recorder)
    result = pipeline.respond("oi")
    assert result.interrupted is False and result.spoken == 3
    assert recorder.spoken == ["Olá!", "Como vai?", "Tudo bem."]
    assert [m["role"] for m in store.messages(sid)] == ["user", "assistant"]
    assert store.messages(sid)[1]["meta"]["sentences_played"] == 3
    assert result.metrics.sentences == 3 and result.metrics.total_ms >= 0


def test_context_continues_between_turns(tmp_path):
    captured = []
    recorder = Recorder()
    pipeline, _, _ = _pipeline(tmp_path, _think(["Certo."], captured), recorder)
    pipeline.respond("primeira")
    pipeline.respond("segunda")
    second = captured[1]
    assert second[0]["role"] == "system"
    assert [m["content"] for m in second[1:]] == ["primeira", "Certo.", "segunda"]


def test_interrupt_during_playback_stops_and_discards_late_tokens(tmp_path):
    recorder = Recorder()
    started = threading.Event()
    release = threading.Event()

    def blocking_play(wav, cancel):
        started.set()
        cancel.wait(5)
        return {"state": "CANCELLED"}

    gate = threading.Event()
    pipeline, store, sid = _pipeline(
        tmp_path, _think(["Primeira. ", "Segunda."], gate=gate), recorder)
    pipeline.play = blocking_play
    box = {}
    thread = threading.Thread(target=lambda: box.setdefault("r", pipeline.respond("fale")))
    thread.start()
    assert started.wait(5)
    pipeline.interrupt()
    gate.set()
    thread.join(10)
    assert not thread.is_alive()
    result = box["r"]
    assert result.interrupted is True and result.spoken == 0
    assert recorder.spoken == ["Primeira."]
    saved = store.messages(sid)[-1]
    assert saved["role"] == "assistant" and saved["meta"]["interrupted"] is True


def test_audio_failure_is_reported(tmp_path):
    recorder = Recorder()
    pipeline, _, _ = _pipeline(tmp_path, _think(["Olá!"]), recorder)
    pipeline.speak = lambda text, cancel: (_ for _ in ()).throw(RuntimeError("no audio"))
    with pytest.raises(PipelineError, match="AUDIO_FAILED"):
        pipeline.respond("oi")


def test_think_failure_propagates_and_releases_generation(tmp_path):
    def think(messages, cancel):
        yield "Parcial. "
        raise RuntimeError("provider down")

    pipeline, _, _ = _pipeline(tmp_path, think, Recorder())
    with pytest.raises(RuntimeError, match="provider down"):
        pipeline.respond("oi")
    assert pipeline.status()["state"] == "idle"
    assert pipeline.status()["metrics"] is None


def test_truncation_respects_max_reply(tmp_path):
    recorder = Recorder()
    pipeline, store, _ = _pipeline(tmp_path, _think(["x" * 60, "y" * 60]), recorder,
                                  max_reply_chars=100)
    try:
        result = pipeline.respond("oi")
        assert result.truncated is True and len(result.text) <= 101
    finally:
        store.close()


def test_converse_runs_bounded_turns(tmp_path):
    recorder = Recorder()
    pipeline, _, _ = _pipeline(tmp_path, _think(["Ok."]), recorder)
    turns = iter([{"transcript": "um"}, {"transcript": ""}, {"transcript": "dois"}])
    count = pipeline.converse(lambda cancel: next(turns, {"transcript": ""}), max_turns=2)
    assert count == 2 and recorder.spoken == ["Ok.", "Ok."]
