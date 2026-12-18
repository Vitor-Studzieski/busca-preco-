# Busca-Preço

Aplicação interna para organizar uma lista comum de produtos, identificar o SKU equivalente em cada supermercado e comparar preços atuais com o Super Pompeia, Loja 02. Projeto iniciado do zero.

Consulte o [guia de operação comercial](docs/operacao-comercial.md) para indicadores, relatórios, automações, entradas e backups.

A [documentação completa em JSON](docs/documentacao-completa.json) descreve a arquitetura, os dados, o fluxo de busca e coleta de preços, cada mercado, a API e os exemplos de payloads.

## Estrutura

- `apps/api`: Django REST Framework, PostgreSQL, autenticação, fila persistida e worker.
- `apps/web`: Next.js, TypeScript e interface de comparação/revisão.
- `packages/api-client`: contratos manuais e tipos gerados da OpenAPI.
- `data/imports/BUSCA_PRECO_369_Produtos_Comuns.txt`: lista de origem com 369 códigos ERP únicos.
- `tests/fixtures`: HTML público observado para contratos dos conectores.
- `infra`, `docker-compose.yml` e `.railway/railway.ts`: execução local e implantação.
- `docs`: diagnóstico, arquitetura, decisões e operação.

## Desenvolvimento local

Requer Python 3.13, Node.js 22 e npm. Instale as dependências:

```sh
cp .env.example .env
uv sync
npm ci
```

Para iniciar a aplicação com PostgreSQL, mercados e os 369 produtos já carregados, execute

```sh
sh infra/model.sh
docker compose up --build -d
```

A interface fica em `http://localhost:13000`; a API e a documentação OpenAPI em `http://localhost:18000/api/docs/`. As portas externas podem ser alteradas por `WEB_PORT` e `API_PORT` no `.env`. O Compose aplica migrações antes de iniciar a API. Crie o primeiro usuário programador com `docker compose exec api python manage.py createsuperuser`.

Sem Docker, disponibilize um PostgreSQL e configure `DATABASE_URL` no ambiente do terminal. O usuário do banco precisa poder criar as extensões `pg_trgm` e `unaccent` nas migrações. Em seguida, aplique as migrações e importe os dados iniciais.

```sh
export DATABASE_URL='postgresql://usuario:senha@localhost:5432/busca_preco'
uv run python apps/api/manage.py migrate
uv run python apps/api/manage.py seed_markets
npm run api:import-list
```

Inicie a API e a interface em terminais separados.

```sh
uv run python apps/api/manage.py runserver 8000
npm run web:dev
```

O PostgreSQL é obrigatório para API, worker, agendador e testes. No desenvolvimento, sem `DATABASE_URL`, a aplicação tenta acessar o PostgreSQL local com as credenciais de exemplo. Em produção, a variável é obrigatória. O Django não carrega `.env` automaticamente fora do Docker Compose.

No Compose, os dados ficam no volume persistente `postgres_data`. A API, o worker e o agendador usam o mesmo banco. O serviço `backup` gera arquivos diários em `~/.local/share/busca-precos/diarios`. Preserve o volume ao atualizar os serviços e evite `docker compose down -v`, que remove os dados. O arquivo `local.sqlite3`, se existir, é legado e permanece intacto.

Para executar os testes com PostgreSQL no Compose, use `docker compose --profile test run --rm --build test`. O pytest cria e remove um banco de testes separado. Fora do Compose, configure `DATABASE_URL` para uma instância com permissão de criar bancos e execute `uv run python -m pytest -q`.

## Lista, IDs e atualização contínua

O importador lê os 369 códigos ERP do TXT e cria produtos mestre. O ERP nunca é tratado como EAN. Cada produto tem um mapeamento independente por mercado, com ID externo, SKU, URL e evidências próprias.

A rotina automática prioriza o GTIN validado e aplica compatibilidade de marca, medida, versão e embalagem. Quando as regras de nome não resolvem, o modelo local compara até cinco candidatos já encontrados e sugere o mais provável, interpretando abreviações do cadastro. A sugestão fica para confirmação humana; o modelo não cria IDs nem preços. As barreiras de marca, medida, embalagem e variantes protegidas continuam ativas. A busca se repete quando faltam evidências ou há empate. Uma busca vazia não marca o item como não vendido.

Cada novo vínculo gera uma coleta direta. Apenas a leitura do detalhe pode substituir o preço oficial. O conector da Pompéia recupera códigos de barras ausentes pelo SKU da Loja 02. Uma variação de pelo menos 40% exige duas leituras consistentes. Em caso de instabilidade, a fila tenta novamente e a matriz respeita o prazo de validade anterior. Indisponibilidade e divergência de identidade retiram o preço da comparação. O painel de administração mostra falhas, última coleta bem-sucedida e cobertura dos vínculos confirmados.

## IA local, navegador e catálogo do Tauste

O comando `sh infra/model.sh` baixa e verifica o modelo Meta Llama 3.2 1B Instruct Q4_K_M (~0,81 GB). O Compose serve o modelo com llama.cpp na rede interna, sem porta publicada. O Llama sugere termos de pesquisa e compara nomes do ERP com candidatos reais retornados pelos conectores. As equivalências semânticas aparecem para confirmação humana; marca, variante, embalagem e medida continuam protegidas pelas regras do sistema. Se a IA falhar, a busca e as regras convencionais continuam. O Chromium com Playwright é instalado na imagem do worker para renderizar respostas dinâmicas do Super Líder. O navegador só recebe páginas já retornadas com sucesso, com acesso limitado aos scripts estáticos do domínio.

O Tauste Marília usa uma fonte local autorizada, conforme o [contrato de catálogo](docs/tauste.md). Sem essa fonte, as tarefas da unidade ficam adiadas e as demais lojas seguem operando.

## Comandos úteis

```sh
npm run api:check
npm run api:lint
npm run api:test
npm run api:schema
npm run api:types
npm run web:lint
npm run web:build
```

Para iniciar o processamento contínuo, use `npm run api:worker`. No Docker Compose, o worker usa cinco threads; o limitador por domínio compartilhado no processo mantém o intervalo mínimo entre pedidos, enquanto mercados diferentes podem ser consultados ao mesmo tempo. `daily-scheduler` agenda a execução às `COLETA_HORARIO_LOCAL` conforme o [runbook](docs/runbook.md). O fluxo automático dispensa os comandos de revisão descritos a seguir. `python apps/api/manage.py bootstrap_mappings --dry-run` mostra quantos vínculos podem ser fechados automaticamente; execute `python apps/api/manage.py bootstrap_mappings` para aplicar os vínculos de nome e medida idênticos, buscar células sem candidatos recentes e enfileirar a coleta direta. `python apps/api/manage.py review_mapping_candidates --list-id 1 --dry-run` prévia a revisão completa por lista; sem `--dry-run`, registra a decisão para cada combinação pendente, confirma somente correspondências únicas de nome e medida e agenda a coleta dos novos vínculos. Use `python apps/api/manage.py export_mapping_review --list-id 1 --output /app/exports/revisao-manual.xlsx` para gerar a fila residual. Depois de baixar e marcar decisões na coluna A, envie o arquivo ao container com `docker compose cp exports/revisao-manual.xlsx api:/app/exports/revisao-manual.xlsx`; valide com `docker compose exec -T api python manage.py import_mapping_review --list-id 1 --input /app/exports/revisao-manual.xlsx --dry-run`, e remova `--dry-run` para aplicar as decisões e enfileirar buscas/coletas. O comando `daily_collection` continua disponível para cron externo.

## Implantação

O arquivo `.railway/railway.ts` descreve PostgreSQL, API, interface, worker e tarefa diária. Faça login e vincule o projeto antes de planejar a infraestrutura:

```sh
npm install
npx --yes @railway/cli@latest login
npx --yes @railway/cli@latest link
npx --yes @railway/cli@latest config plan
```

Depois de revisar o plano, aplique-o com `npx --yes @railway/cli@latest config apply`. No painel Railway, gere um domínio público para `web` e mantenha o serviço `daily-scheduler` em execução contínua para ler a agenda cadastrada.

O projeto não foi conectado nem implantado em uma conta Railway. O cron, o domínio público, a origem CSRF e os backups do banco precisam ser configurados e conferidos no ambiente do proprietário. As buscas de mercado ainda não verificadas ficam desativadas.

## Estado do diagnóstico

Os 369 produtos estão no arquivo de importação e foram importados no banco local. As buscas, fixtures e limitações por mercado estão em [docs/diagnostico.md](docs/diagnostico.md). O sistema nunca cria IDs de supermercado a partir de descrição ou código ERP e não grava preço de candidato antes de confirmar o vínculo.

Para refatorar a cobertura da busca e a coleta dos preços, consulte o [diagnóstico técnico em JSON para refatoração](docs/diagnostico-refatoracao-busca.json), que reúne evidências do banco e dos logs, problemas confirmados, limitações por mercado e critérios de aceite.
