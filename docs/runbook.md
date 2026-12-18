# Runbook operacional

## Catálogo e cobertura

Execute as migrações antes de iniciar API e worker. Para indexar os vínculos existentes sem alterar observações, execute `python manage.py migrate_catalog`. Para extrair medidas e GTINs da referência, execute `python manage.py enrich_products`.

Use `python manage.py verify_connectors --mercado <slug>` para verificar a fonte de uma unidade. A tela de administração também oferece essa ação. O teste exige uma resposta válida da praça. Uma consulta vazia ou bloqueada mantém o conector em validação.

Use `python manage.py sync_catalog --mercado <slug>` para agendar a sincronização. O worker salva o cursor após cada página. Para executar no terminal, acrescente `--execute`. Consulte CatalogSyncRun para verificar o estado e a razão de encerramento. Uma varredura por termos registra cobertura parcial.

Use `python manage.py collect_gold_cases --seed` para registrar os vínculos existentes no benchmark. Para acrescentar um exemplo, informe `--erp <código> --mercado <slug> --url <URL> --rotulo igual`. Execute `python manage.py benchmark_catalog` para medir a recuperação e a precisão. Inclua exemplos negativos revisados para avaliar falsos positivos.

Execute `python manage.py report_coverage` para exportar a cobertura local e as causas em `outputs/cobertura`. O relatório não dispara novas coletas.

O Tauste exige `TAUSTE_MODE=feed` e `TAUSTE_FEED` apontando para um arquivo autorizado vigente. No Railway, API e worker possuem volumes independentes em `/feeds`. Publique a mesma edição nos dois volumes e verifique a saúde de ambos.

## Atualizar preços

Compradores usam o botão Atualizar preços na tela da lista. Ele cria uma execução limitada àquela lista e mostra progresso sem prender a navegação. A coleta diária busca preços diretamente pelos IDs confirmados e também atualiza mapeamentos pendentes, candidatos e divergentes. Cada produto só é vinculado automaticamente quando uma correspondência única atende ao critério de alta confiança; buscas já ativas são ignoradas para evitar duplicação. A revisão e a atualização manuais são opcionais.

Para exportar uma matriz com preços observados e sugestões para revisão, use `python manage.py export_price_matrix --list-id <id> --output <arquivo.xlsx>`. A aba “Preços observados” só preenche uma sugestão quando o nome normalizado é idêntico e único; a aba “Sugestões” mostra até cinco alternativas por produto e mercado, priorizando nome exato e ausência de divergência de marca, tamanho ou embalagem.

No Docker Compose, o serviço `daily-scheduler` permanece ativo e lê `COLETA_HORARIO_LOCAL` (horário de São Paulo). Ao iniciar, recupera o último horário previsto com chave única por data e minuto. Um horário isolado mantém a coleta completa diária. A configuração padrão usa os ciclos abaixo.

| Horário | Ação |
|---|---|
| 05h | Preços e descoberta completa |
| 08h | Preços sem leitura nas últimas três horas e buscas com falha ou adiadas nas últimas quatro horas |
| 11h, 15h e 18h | Preços confirmados |
| 23h | Descoberta de vínculos pendentes e divergentes |

Novos vínculos disparam a leitura direta em qualquer ciclo. Em Railway, execute o agendador permanentemente. O worker permanente processa os jobs. A rotina redescobre vínculos pendentes e divergentes e tenta a coleta direta dos confirmados.

## Rede bloqueada

HTTP 401, 403, 405 ou 429 pausa a rede e registra hora, URL, status e execução. Não tente contornar bloqueios com proxy, identidade aleatória, CAPTCHA ou sessão de consumidor. Revise a política e o site antes de reabilitar.

## Mudança no site

Um parser que não confirmar nome, medida, SKU ou preço marca Formato mudou ou Divergente, preserva observações históricas e não substitui o preço atual. Capture uma nova fixture pública e atualize o teste de contrato antes de reativar.

## Backup

Configure backup gerenciado periódico do PostgreSQL. O responsável pela operação deve validar a periodicidade e fazer um teste de restauração antes da produção. Registre data, banco restaurado e resultado neste documento.

## Railway

1. Instale as dependências Node e autentique/vincule com `npx --yes @railway/cli@latest login` e `npx --yes @railway/cli@latest link`.
2. Execute `npx --yes @railway/cli@latest config plan` e confira todos os recursos antes de aplicar.
3. Aplique com `npx --yes @railway/cli@latest config apply`; o comando de migração roda no pre-deploy da API.
4. Gere domínio público para `web`, valide a origem CSRF e faça login de ponta a ponta.
5. No `daily-scheduler`, mantenha o comando `python manage.py daily_scheduler` ativo sem agendamento Cron.
6. Habilite backup PostgreSQL e valide restauração antes de cadastrar dados operacionais.

Infrastructure as Code não foi aplicada a uma conta Railway neste projeto local.

## Implantação e custo

O custo depende de tráfego, horas de worker, armazenamento e plano Railway vigente. A estimativa deve ser revisada no painel antes de implantação; mantenha o agendador curto e o worker no menor tamanho que cumpra a janela de coleta.


## Retomar sincronização por partes

Para uma rodada por termos interrompida, execute `python manage.py sync_catalog_parallel --run-id ID --workers 5`. O comando retoma partes incompletas e respeita a cadência compartilhada por host. Consulte `CatalogSyncRun` para o motivo de parada.

Para retomar uma rodada de descoberta em andamento, execute `python manage.py process_market_sequentially --list-id ID --resume-run RODADA --concurrency 5`. A variável `CATALOG_SEARCH_PAGE_BUDGET` controla a paginação complementar. Células com páginas pendentes permanecem parciais.

Exporte as causas por produto com `python manage.py report_coverage`.

## Busca dirigida v2

Use o serviço da interface para consultar as rodadas operacionais com `docker compose exec -T api python manage.py shell`. A execução direta no host sem DATABASE_URL usa outro banco. Confira o banco antes de comparar totais. O comando `measure_manual` precisa do CSV montado em modo somente leitura. A execução de medição não escreve no banco.

O valor de CATALOG_SEARCH_PAGE_BUDGET agora limita o trabalho de cada reserva. O campo search_page_budget na configuração da unidade pode personalizar esse valor. O worker retoma o cursor da mesma célula ao liberar a reserva. Não é preciso criar outra rodada para continuar páginas pendentes.

## Conferência da rodada 212

A exportação da rodada de 17/12 usa o PostgreSQL da interface. A partir da raiz do projeto, a sequência abaixo atualiza a fotografia e o relatório. O CSV de auditoria das perdas é um retrato separado. O relatório usa a hora de gravação local da exportação.

```sh
docker compose exec -T api python manage.py shell -v 0 < scripts/exportar_rodada_212.py > outputs/v2/rodada_212.tmp &&
mv outputs/v2/rodada_212.tmp outputs/v2/rodada_212.csv &&
.venv/bin/python scripts/relatorio_v2.py
```

Após o fechamento da rodada e a conferência do gabarito, `scripts/amostra_cega.py` sorteia 30 pares sem preço por loja, exclui os códigos já usados naquela loja e grava uma planilha CSV sem os resultados do sistema. O comando interrompe a geração com páginas pendentes e preserva qualquer amostra existente. A conferência precisa comparar as URLs humanas com os candidatos salvos. Preço vazio com candidato correto em revisão não representa falha de recuperação.
