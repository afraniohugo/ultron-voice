# Ultron Voice 2.0 — incremento conversacional e operacional (09/12/2026)

## O que foi entregue

Núcleo real de conversa por voz em português brasileiro, sobre a infraestrutura
existente (sem novo router, gateway, modelo ou serviço permanente):

| Componente | Arquivo | Função |
| --- | --- | --- |
| VAD de streaming | `ultron_voice/vad.py` | Detecção de atividade vocal adaptativa com hangover e duração mínima |
| Captura com endpointing | `ultron_voice/stream_capture.py` | Turno limitado do microfone explícito, ASR Vosk concorrente, parcial em tempo real, sem gravar áudio bruto |
| Pipeline conversacional | `ultron_voice/pipeline.py` | Deltas → sentenças → TTS/reprodução em worker; interrupção por geração; métricas |
| Memória persistente | `ultron_voice/memory.py` | SQLite WAL compartilhado em `E:\IA LOCAL\workspace\runtime\ultron_voice\memory.sqlite3` |
| Cliente do AI Router | `ultron_voice/router_client.py` | Catálogo autoritativo, streaming, retry/backoff, circuit breaker, escopo público explícito |
| Adaptadores de inteligência | `ultron_voice/brain.py` | AI Router primário; Ultron Brain como fallback autorizado; rota pública nunca recebe conversa privada por padrão |
| Ações operacionais | `ultron_voice/actions.py` | Allowlist, confirmação para mutações, auditoria por hash, recibo obrigatório |
| Comandos pt-BR | `ultron_voice/commands.py` | Gramática determinística para status, missões, memória, arquivos, apps, delegação |
| Console | `ultron_voice/console.py` + `voice_console.py` | Janela com conversa contínua, push-to-talk, medidor, histórico, dispositivos, voz, latência e modelo |
| Resiliência | `ultron_voice/runtime.py` | Logs JSONL com rotação/segredo redigido, health checks limitados, watchdog com backoff/circuito e recuperação de lease órfão |

O lease órfão de áudio agora grava dono (PID) e só arquiva metadados quando o
processo dono está morto **e** o lock está livre. O lease órfão do arbitrador de
GPU que causou `AUDIO_ENGINE_FAILED` na fábrica de conteúdo foi verificado no
recibo `E:\IA LOCAL\workspace\evidence\content_factory_20261209\gpu_lease_proof_20261209.json`
(`verdict=owner_dead`, `action=recovered`, `lock_free=true`).

## Como abrir

- Atalho na área de trabalho: **Ultron Voice** (lançador oculto).
- Ou: `python -m ultron_voice.voice_console` no ambiente do projeto.

Microfone e saída nunca são abertos automaticamente: selecione ambos. Cada
captura exige consentimento explícito do turno. AEC e full-duplex **não** estão
homologados; o barge-in é por botão/atalho de interrupção.

## Comandos de voz

- “status”, “como está a AFRANTECH”
- “liste as missões”, “missão <id>”
- “leia o arquivo <caminho>”, “liste <caminho>”
- “busque na memória <termo>”
- “memorize <chave>: <conteúdo>” (pede confirmação)
- “delegue ao Hermes <missão>” (pede confirmação)
- “abra o bloco de notas”, “abra a calculadora”
- “pare”, “silêncio”, “nova conversa”, “confirme”, “cancele”

## Homologação real (09/12/2026)

Recibo completo: `E:\IA LOCAL\workspace\evidence\ultron_voice_2_0_20261209\HOMOLOGATION.json`

| Prova | Resultado |
| --- | --- |
| Suíte completa | **292 PASS, 1 skip** (integração MCP roda com `ULTRON_MCP_INTEGRATION=1` e passou) |
| ASR real Vosk pt-BR no fixture | “cinco mais sete igual doze”; 5,76 s carga fria; **1,62 s morno** para 1,48 s de áudio |
| TTS real SAPI pt-BR | `Microsoft Maria Desktop`, WAV 16 kHz válido, 2,6 s de áudio, **2,0 s** de síntese |
| Ultron Next MCP | 134 ferramentas; `ultron_status` real em 59 ms |
| Ação mutante sem confirmação | **bloqueada** (`ACTION_CONFIRMATION_REQUIRED`), pendência cancelada |
| Memória após fechar/reabrir | **persistida** (mesma sessão e turnos) |
| GameGuard | **preservado** (`game_detected=false`, `mode=normal` antes/depois) |

## Bloqueio externo honesto

A resposta inteligente por LLM **não** pôde ser homologada agora:

- AI Router `:18891` está `ready`, porém só expõe `afrantech/gemini-public`
  (rota pública), com `private_peer=unavailable`, `local_adapter=disabled` e
  `streaming=false`; a chamada pública real retornou **429
  `quota_admission_denied`**.
- `ultron_brain_status` informa `enabled=false`, `approved_models=[]`,
  `approved_routes=[]`.
- O LLM local permanece sob `LOCAL_LLM_HOLD` do proprietário.

O aplicativo detecta isso, informa o motivo e continua executando comandos e
ações autorizadas. Nenhuma cota foi comprada e nenhum hold foi contornado.

## Revisão

Revisão manual do diff concluída com correções: retry de stream somente antes do
primeiro chunk, sem fallback após saída parcial ou durante GameGuard, fechamento
seguro de handle no Windows, verificação real de existência de sessão,
semântica de push-to-talk por tentativa, preservação de erros MCP e auditoria
que não mascara ação já executada. A revisão independente por subagente de IA
ficou **bloqueada pela cota do OpenCode Go** (limite externo esgotado) e deve ser
repetida quando a cota voltar.

## Pendências que exigem o proprietário

1. Liberar uma rota privada aprovada no AI Router (ou reativar o Brain) para a
   resposta conversacional.
2. Validar microfone e saída física presenciais (a mesa de som não é necessária
   à narração dos vídeos).
3. Aprovação auditiva dos perfis neurais Qwen3 permanece com o titular.
4. Acesso mobile autenticado não foi implementado neste incremento.
