# Ultron Voice — reconciliação operacional de 03/12/2026

O MCP do Hermes passa a usar a referência integrada `226bff7e8ff84703e6ae96dd8b1a6b2ccc929ba5`, com 15 ferramentas no servidor único existente. A árvore de desenvolvimento antiga permanece preservada.

A comparação confirmou que a árvore antiga ainda omite correções já incorporadas: fallback XPU→CPU, ASR offline, amostrador GameGuard compartilhado, entrada CLI e registro das ferramentas nativas no MCP. Os módulos locais adicionais de benchmark e perfis foram preservados no host e não foram promovidos sem QA. Nenhum perfil de voz foi habilitado para produção.

## Validação reaproveitada e nova

- Reaproveitados: suíte 173/173 do commit integrado, fallback real XPU→CPU e conversação por WAV. Não houve nova carga neural nem chamada ao AI Router.
- MCP stdio real: 15 ferramentas; `native_voice_health` verificou 10 perfis, `production_enabled=false`; `check_health` confirmou os serviços Studio e VoiceStudio.
- Interface nativa real: seleção de WAV, reconhecimento local e resultado não vazio; sem microfone, reprodução ou captura contínua. A avaliação da interface cobre o módulo ASR, não uma bancada completa de edição de vozes.
- A limpeza anterior do pytest falhou em `pytest-current` no Temp global após os 173 testes passarem. `scripts/run-tests.py` usa uma pasta temporária própria e registra resultado e log. Doze testes focados passaram sem erro de limpeza. ACLs globais foram preservadas.
- O instalador homologado mantém seu SHA256 original e não foi reconstruído. O conteúdo de aplicação permanece no commit integrado; este incremento altera apenas suporte de testes e documentação.

## Uso do runner

```powershell
python scripts/run-tests.py tests/test_worker_fallback.py -q
```

Passe somente os testes que precisem de validação. A suíte anterior deve ser reaproveitada quando seus componentes e evidências continuarem válidos. Os logs locais ficam ignorados pelo Git.

## Limites atuais

Aprovação auditiva PT-BR, clonagem para produção, microfone, reprodução, eco físico e conversação contínua permanecem pendentes. O controle de turnos e o AEC offline não comprovam conversação física em tempo real. Os dados biométricos e as amostras não fazem parte deste repositório nem desta alteração.

A política de cotas W158, GameGuard, Resource Governor e a exclusão da GTX 1070 Ti permanecem preservados. Não foi criado serviço, agente ou agendamento adicional.
