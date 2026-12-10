# Produção local na VM em 10 de dezembro de 2026

Produção e staging usam o perfil `vm-loopback`. A mudança partiu da versão `2c0b05a`. A VM continua tendo seu custo de hospedagem. O percurso de jogo abaixo roda sem cobrança por chamada a um serviço de IA.

| Operação | Serviço na VM | Porta local |
| --- | --- | --- |
| Narrar, analisar a cena e escrever o prompt de imagem | llama.cpp com Qwen4 35B A3B IQ4_XS | 1234 |
| Comparar e recuperar memórias | Qwen3-Embedding-0.6B em CPU, 1024 dimensões | 8091 |
| Ilustrar | ComfyUI com FLUX.2 Klein | 8188 |
| Falar | Servidor de voz com OmniVoice | 8001 |

As colocações de execução para LLM e ComfyUI ficam em `local`. A busca automática de LoRA e a troca automática de provedor após falha de visão estão desativadas. A consulta de fontes externas para personagens continua disponível quando solicitada.

## Mudança e recuperação

A preparação criou uma cópia consistente do SQLite e conferiu a integridade do banco. Recalculou 22 vetores de uma campanha, que usavam dois modelos externos. Os textos e seus vínculos com a história ficaram idênticos. A transação na produção comparou o estado ao backup, aplicou as chaves de configuração alteradas e gravou apenas os vetores recalculados. O retorno de saúde do modelo e a integridade do banco foram confirmados depois da mudança.

Os arquivos da operação ficam no diretório privado `aidungeon-backups/autonomia-20261210-hCaHw6jZ` da conta operadora na VM. O script `migrate.py rollback`, executado pelo Python do backend com o diretório backend no `PYTHONPATH`, compara os valores antes de reverter a configuração. Ele preserva as novas memórias e os vetores que tenham sido editados desde a migração. Reverter volta a ativar o provedor anterior. Os backups contêm dados privados e devem permanecer na VM.

## Ensaio com a rota externa bloqueada

Uma instância do jogo usou banco exclusivo, a mesma configuração de inferência e um namespace Linux sem rota externa. Quatro pontes locais encaminharam as chamadas aos serviços da tabela. Uma tentativa de abrir conexão fora da VM falhou. A história de teste usou o mundo original Sertão das Sete Luas.

| Marco medido em uma execução | Tempo acumulado |
| --- | ---: |
| Campanha criada | 0,6 s |
| Resposta do NPC, com o turno preservado | 8,7 s |
| Ação narrada e história reaberta com três registros | 39,2 s |
| Narração WAV recebida | 40,7 s |
| Ilustração PNG de 1024 × 768 validada | 61,2 s |

A checagem auxiliar do turno e a geração de sugestões alcançaram seus limites de espera nessa execução. Esses tempos descrevem uma sequência individual. Concorrência entre jogadores, qualidade de sotaque e latência de cauda precisam de medições próprias.
