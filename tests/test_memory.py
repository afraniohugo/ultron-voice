import sqlite3

import pytest

from ultron_voice.memory import ConversationStore, MemoryError


def test_turns_persist_across_reopen(tmp_path):
    db = tmp_path / "memory.sqlite3"
    with ConversationStore(db) as store:
        sid = store.new_session("teste")
        store.append(sid, "user", "olá")
        store.append(sid, "assistant", "oi", model="afrantech/gemini-public", latency_ms=12.5)
    with ConversationStore(db) as store:
        history = store.history(sid)
        assert [m["content"] for m in history] == ["olá", "oi"]
        assert history[1]["model"] == "afrantech/gemini-public"
        assert store.sessions()[0]["turns"] == 2


def test_context_is_trimmed_from_the_oldest(tmp_path):
    with ConversationStore(tmp_path / "m.db") as store:
        sid = store.new_session()
        for i in range(5):
            store.append(sid, "user", f"mensagem-{i}-" + "x" * 20)
        history = store.history(sid, limit=10, max_chars=80)
        assert "mensagem-4" in history[-1]["content"]
        assert all(len(m["content"]) <= 80 for m in history)


def test_unknown_session_and_invalid_inputs_are_rejected(tmp_path):
    with ConversationStore(tmp_path / "m.db") as store:
        with pytest.raises(MemoryError, match="UNKNOWN_SESSION"):
            store.append("a" * 32, "user", "oi")
        sid = store.new_session()
        with pytest.raises(ValueError, match="INVALID_ROLE"):
            store.append(sid, "root", "oi")
        with pytest.raises(ValueError, match="INVALID_CONTENT"):
            store.append(sid, "user", "   ")
        with pytest.raises(ValueError, match="INVALID_SESSION"):
            store.history("../etc")
        with pytest.raises(MemoryError, match="SESSION_EXISTS"):
            store.new_session(session_id=sid)


def test_delete_cascades_messages(tmp_path):
    db = tmp_path / "m.db"
    with ConversationStore(db) as store:
        sid = store.new_session()
        store.append(sid, "user", "oi")
        assert store.delete_session(sid) is True
        assert store.history(sid) == []
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0


def test_roles_filter_and_meta_roundtrip(tmp_path):
    with ConversationStore(tmp_path / "m.db") as store:
        sid = store.new_session(meta={"canal": "voz"})
        store.append(sid, "user", "pedido", meta={"fonte": "microfone"})
        store.append(sid, "tool", "resultado", meta={"tool": "ultron_status"})
        only_user = store.history(sid, roles=("user",))
        assert len(only_user) == 1 and only_user[0]["meta"] == {"fonte": "microfone"}


def test_memory_session_exists(tmp_path):
    with ConversationStore(tmp_path / "m.db") as store:
        sid = store.new_session()
        assert store.session_exists(sid) is True
        assert store.session_exists("a" * 32) is False

    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(MemoryError, match="STORAGE_UNAVAILABLE"):
        ConversationStore(blocker / "sub" / "m.db")
