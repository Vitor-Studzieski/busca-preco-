# Arquitetura

## Serviços

- **web:** Next.js, domínio público e proxy /api/* para API interna.
- **api:** Django REST Framework, sessão autenticada, modelos e OpenAPI.
- **worker:** um processo contínuo que reserva jobs no PostgreSQL, busca candidatos ou coleta preço por chave confirmada. Mantenha uma réplica enquanto o intervalo entre requisições for coordenado em memória.
- **agendador:** tarefa curta diária às 09:00 UTC (06:00 em São Paulo), que agenda coleta direta dos vínculos confirmados e descoberta para os pendentes sem duplicar jobs ativos.
- **postgres:** dados, fila, histórico, auditoria e estado de rede; habilitar pg_trgm e unaccent.

## Caminho dos dados

1. A lista TXT é importada para produtos mestre identificados por código ERP.
2. A descoberta direcionada cria candidatos por produto e mercado.
3. Regras determinísticas podem confirmar correspondências estritas; o modelo local sugere candidatos para revisão do comprador, que também pode confirmar, marcar Não vendido ou deixar pendente.
4. O worker só agenda coleta para mapeamentos confirmados.
5. O coletor valida a identidade retornada. Divergência suspende o mapeamento e remove o preço atual da comparação.
6. A comparação usa o preço regular válido do Super Pompeia Loja 02 como referência e mostra promoção/clube como informação adicional.

## Concorrência e falhas

Jobs usam lock skip_locked e lease com expiração. Retentativas usam backoff limitado. Respostas 401, 403 e 429 pausam a rede. Erros ficam visíveis como erro de coleta, nunca como diferença de preço.

## Configuração local

SQLite pode ser usado para navegar a interface e executar testes de domínio. PostgreSQL é necessário para fila concorrente, trigramas, busca sem acento e verificação final de integração.

## Implantação Railway

`.railway/railway.ts` é o arquivo de Infrastructure as Code da infraestrutura nova. O serviço `daily-scheduler` executa `python manage.py daily_collection`; no painel, configure Cron Schedule `0 9 * * *`. A API aplica migrações no pre-deploy. Configure domínio público do `web`, confira as origens CSRF/hosts e habilite backup do Postgres antes de uso de produção. Não aumente réplicas do worker sem mover o intervalo mínimo por host para coordenação persistente.

