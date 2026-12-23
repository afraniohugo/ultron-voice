# PLAN — Missão t_9cd5b439 (Ultron Voice Independência Total)

**Host:** OptimusPrime | **Branch:** feat/integrate-f1-f7-20261123 | **Prioridade:** P0 | **Prazo:** 24h por incremento verificável

## Objetivo
Consolidar e homologar o Ultron Voice como solução própria, independente, local e integrada ao Ultron Brain/Studio/Hermes/OpenCode, substituindo integralmente o VoiceStudio após homologação.

## Estado atual (recuperado)
- Repositório E:\IA LOCAL\GitHub\ultron-voice, branch feat/integrate-f1-f7-20261123, commits F1-F7 presentes.
- Testes: 11 passou, 5 falhou (CHATTERBOX_REFERENCE_CHANGED: qwen3_ptbr_lab.wav corrompido, 8 bytes vs 380204 esperados).
- Modelos: qwen3_tts_06b_customvoice (1.8GB, presente), chatterbox_ptbr (stubs 7 bytes cada — weights não validadas fisicamente).
- Runtimes: .venv projeto (Python 3.14.9), venvs isolados chatterbox/qwen (Python 3.12.10 / 3.11).
- VoiceStudio 0.5.8 instalado e mantido (não desinstalar antes da homologação).

## Incremento 1 — Restaurar linha de base verde (Imediato)
- Regenerar qwen3_ptbr_lab.wav via Qwen3-TTS F3 (offline, CPU/XPU, sem rede).
- Corrigir o hash de referência (REFERENCE_HASH) se o áudio regerado diferir.
- Rodar pytest tests/ → 110/110 verde.

## Incremento 2 — Frentes independentes (em paralelo)
- A (Código): consolidar branches F1-F7, remover arquivos de debug/bench não committados, limpar uv.lock.
- B (Modelo/GPU): validar Qwen3 + Chatterbox reais, aceleração Intel Arc B580 com fallback CPU, model_lock.
- C (Conversação/ASR/Síntese): tempo real, wake word, detecção de silêncio, interrupção de fala, cancelamento de eco.
- D (GUI/Instalador): interface gráfica, instalador Windows.
- E (MCP/API/Integração): MCP server, API local, integração Brain/Studio/Hermes/OpenCode com motor único.
- F (Segurança/Testes/Homologação): qualidade sonora, latência, estabilidade, consumo, recuperação de falhas, rollback.

## Regras obrigatórias
- Open Source First, sem APIs pagas obrigatórias, GameGuard preservado, worktrees em E:\IA LOCAL, headless.
- Não desinstalar VoiceStudio antes da homologação integral.
- Evidências em SurrealDB, HANDOFF.md, GitHub Projects.
- Não repetir testes aprovados sem justificativa.

## Próxima ação exata
Regenerar qwen3_ptbr_lab.wav e rodar pytest tests/ para linha de base verde.
