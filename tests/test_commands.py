import pytest

from ultron_voice.commands import parse_command


@pytest.mark.parametrize("text,kind,action,args", [
    ("Ultron, abra o bloco de notas", "action", "open_app", {"app": "notepad"}),
    ("abra a calculadora", "action", "open_app", {"app": "calculadora"}),
    ("status", "action", "status", {}),
    ("como está a AFRANTECH?", "action", "status", {}),
    ("liste as missões", "action", "mission_list", {}),
    ("missão abc-123", "action", "mission_status", {"mission_id": "abc-123"}),
    ("leia o arquivo E:\\IA LOCAL\\workspace\\AGENTS.md", "action", "file_read",
     {"path": "E:\\IA LOCAL\\workspace\\AGENTS.md"}),
    ("liste E:\\IA LOCAL\\workspace", "action", "file_list",
     {"path": "E:\\IA LOCAL\\workspace"}),
    ("busque na memória ultron voice", "action", "memory_search",
     {"query": "ultron voice"}),
    ("memorize deploy: voice 2.0 em homologação", "action", "remember",
     {"key": "deploy", "content": "voice 2.0 em homologação", "source": "ultron-voice"}),
    ("delegue ao Hermes corrigir o teste de voz", "action", "dispatch_mission",
     {"harness": "hermes", "prompt": "corrigir o teste de voz"}),
])
def test_command_mapping(text, kind, action, args):
    command = parse_command(text)
    assert (command.kind, command.action, command.args) == (kind, action, args)


def test_wake_word_is_optional_and_stripped():
    assert parse_command("Ultron: status").action == "status"
    assert parse_command("qual é a capital do Brasil?").kind == "chat"
    assert parse_command("qual é a capital do Brasil?").text == "qual é a capital do Brasil?"


def test_interrupt_and_session_commands():
    assert parse_command("pare").kind == "interrupt"
    assert parse_command("silêncio").kind == "interrupt"
    assert parse_command("nova conversa").kind == "new_session"
    assert parse_command("sair").kind == "quit"


def test_confirmation_requires_a_pending_action():
    assert parse_command("confirme", pending_id="act_1").kind == "confirm"
    assert parse_command("confirme").kind == "chat"
    assert parse_command("cancele", pending_id="act_1").kind == "cancel_pending"
    assert parse_command("cancele").kind == "chat"


def test_unknown_app_is_still_an_action_for_the_allowlist_to_reject():
    command = parse_command("abra o cmd")
    assert command.action == "open_app" and command.args == {"app": "cmd"}


def test_empty_text_is_rejected():
    with pytest.raises(ValueError, match="EMPTY"):
        parse_command("   ")
