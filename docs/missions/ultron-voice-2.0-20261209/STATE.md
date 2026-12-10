# STATE — Ultron Voice 2.0 (09/12/2026)

## Objetivo
Concluir o Ultron Voice como assistente pessoal de voz em pt-BR, conversacional e
operacional, reaproveitando AI Router, Ultron Next, Hermes, Studio e Workspace.

## Branch / PR
- Worktree: `E:\IA LOCAL\worktrees\ultron-voice-2.0-20261209`
- Branch: `work/ultron-voice-2.0-20261209` (publicada em `origin`)
- Commits: `d050ce0` (núcleo 2.0), `92cc2c0` (endurecimento pós-revisão), `93aeee4` (estado), `aa18e0e`, `6fd3b58` (console)
- HEAD final desta sessão: `6fd3b58`
- PR draft: https://github.com/afraniohugo/ultron-voice/pull/14

## Concluído e verificado
- VAD de streaming, captura com endpointing e ASR Vosk concorrente (sem gravar áudio).
- Pipeline com streaming por sentença, cancelamento por geração, barge-in por botão e métricas.
- Cliente do AI Router existente (catálogo, retry com orçamento, circuit breaker, escopo público explícito, stream com retry só antes do 1º chunk).
- Gateway MCP persistente do Ultron Next (134 ferramentas) com reconexão.
- Ações com allowlist, confirmação de uso único, auditoria por hash de argumentos e recibo obrigatório.
- Memória SQLite WAL compartilhada em `E:\IA LOCAL\workspace\runtime\ultron_voice\memory.sqlite3`.
- Console Tk 2.0: conversa contínua, push-to-talk, medidor, parcial em tempo real, dispositivos, perfil vocal, histórico, latência, modelo, interromper/mudo.
- Resiliência: logs JSONL com rotação, health checks limitados, watchdog com backoff/circuito, recuperação de lease órfão de áudio.
- Suíte: **292 PASS, 1 skip**; integração MCP real executada com `ULTRON_MCP_INTEGRATION=1` (5/5).
- Homologação real: STT “cinco mais sete igual doze” (1,62 s morno), TTS SAPI Maria (2,0 s), `ultron_status` em 59 ms, gate de mutação bloqueado, memória persistida, GameGuard preservado.
- Atalho de desktop: `C:\Users\Afranio\Desktop\Ultron Voice.lnk`.

## Bloqueios reais (externos)
1. Rota privada de LLM indisponível: AI Router só expõe `afrantech/gemini-public` (público, `streaming=false`), chamada pública retornou **429 `quota_admission_denied`**; `ultron_brain_status` retorna `enabled=false`, `approved_models=[]`; LLM local sob `LOCAL_LLM_HOLD`.
2. Revisão independente por IA bloqueada por cota do OpenCode Go (subagente revisor não iniciou).
3. Validação física de microfone/saída pendente de presença do proprietário; AEC/full-duplex não homologados.
4. Acesso mobile autenticado não implementado neste incremento.

## Próxima ação exata
Quando a cota do OpenCode Go voltar: rodar o revisor independente no PR #14 e, se PASS, concluir o merge. Quando o proprietário liberar uma rota privada no AI Router, homologar a resposta conversacional real com o mesmo pipeline.
