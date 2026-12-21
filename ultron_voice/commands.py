"""Deterministic Portuguese command grammar for the voice console.

Commands map to the allowlisted actions in ``actions.py`` or to a normal
conversation turn. There is no free-form shell: anything not matched is chat.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

APP_ALIASES = {
    "bloco de notas": "notepad",
    "notepad": "notepad",
    "calculadora": "calculadora",
    "calc": "calculadora",
    "paint": "paint",
    "explorer": "explorer",
    "arquivos": "explorer",
    "gerenciador de arquivos": "explorer",
}

HARNESSES = ("hermes", "opencode", "codex", "agy")


@dataclass(frozen=True)
class Command:
    kind: str
    text: str = ""
    action: str | None = None
    args: dict = field(default_factory=dict)


def _fold(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(c for c in normalized if not unicodedata.combining(c)).casefold().strip()


def _strip_wake(text: str, wake: str = "ultron") -> str:
    match = re.match(rf"^\s*{re.escape(wake)}\s*[,:]?\s+", text, re.IGNORECASE)
    return text[match.end():] if match else text


def _slug(text: str) -> str:
    folded = _fold(text)
    return re.sub(r"[^a-z0-9]+", "-", folded).strip("-")[:48] or "nota"


def parse_command(text: str, *, pending_id: str | None = None,
                  wake_word: str = "ultron") -> Command:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("COMMAND_EMPTY_TEXT")
    original = _strip_wake(text.strip(), wake_word).strip()
    folded = _fold(original).strip(" ?!.,")

    if folded in {"pare", "parar", "silencio", "silencie", "interrompa",
                  "interromper", "chega", "para"}:
        return Command("interrupt", original)
    if pending_id and folded in {"confirme", "confirmo", "pode executar", "execute",
                                 "sim confirme", "sim, confirme"}:
        return Command("confirm", original)
    if pending_id and folded in {"cancele", "cancelar", "descartar", "nao cancele",
                                 "nao, cancele"}:
        return Command("cancel_pending", original)
    if folded in {"nova conversa", "novo chat", "recomece", "recomecar"}:
        return Command("new_session", original)
    if folded in {"sair", "encerrar", "tchau", "fechar"}:
        return Command("quit", original)

    match = re.match(r"^(?:abra|abrir|inicie|iniciar|lance)\s+(.+)$", folded)
    if match:
        target = re.sub(r"^(?:o|a|os|as)\s+", "", match.group(1).strip())
        app = APP_ALIASES.get(target, target.split()[0])
        return Command("action", original, "open_app", {"app": app})

    if folded in {"status", "estado do sistema", "como esta a afrantech",
                  "como esta o sistema", "estado da afrantech"}:
        return Command("action", original, "status", {})
    if folded in {"missoes", "listar missoes", "quais missoes", "lista de missoes",
                  "liste as missoes", "liste missoes", "todas as missoes"}:
        return Command("action", original, "mission_list", {})

    match = re.match(r"^(?:missao|status da missao)\s+([a-z0-9_-]{1,120})$", folded)
    if match:
        return Command("action", original, "mission_status", {"mission_id": match.group(1)})

    match = re.match(r"^(?:leia|ler|mostre)\s+(?:o arquivo\s+)?(.+)$", original,
                     re.IGNORECASE)
    if match:
        return Command("action", original, "file_read", {"path": match.group(1).strip()})

    match = re.match(r"^(?:liste|listar)\s+(.+)$", original, re.IGNORECASE)
    if match:
        return Command("action", original, "file_list", {"path": match.group(1).strip()})

    match = re.match(r"^(?:busque|pesquise|procure)\s+(?:na memoria\s+)?(.+)$",
                     original, re.IGNORECASE)
    if match and ("memoria" in folded or "memória" in original.casefold()):
        query = re.sub(r"(?i)^na mem[oó]ria\s+", "", match.group(1)).strip()
        return Command("action", original, "memory_search", {"query": query})

    match = re.match(r"^(?:memorize|lembre|guarde)\s+(.+)$", original, re.IGNORECASE)
    if match:
        payload = match.group(1).strip()
        if ":" in payload:
            key, content = payload.split(":", 1)
            key, content = key.strip(), content.strip()
        else:
            key, content = "ultron-voice:" + _slug(payload), payload
        if key and content:
            return Command("action", original, "remember",
                           {"key": key, "content": content, "source": "ultron-voice"})

    match = re.match(r"^(?:delegue|delegar|envie)\s+(?:ao|para o)?\s*"
                     r"(hermes|opencode|codex|agy)\s+(.+)$", original, re.IGNORECASE)
    if match:
        return Command("action", original, "dispatch_mission",
                       {"harness": match.group(1).casefold(), "prompt": match.group(2).strip()})

    return Command("chat", original)


__all__ = ["Command", "parse_command", "APP_ALIASES", "HARNESSES"]
