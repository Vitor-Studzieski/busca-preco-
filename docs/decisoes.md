# Decisões técnicas

## 2026-12-17 — Catálogo e vínculo

O catálogo é indexado por unidade e identificador externo. A busca local precede consultas complementares. O PostgreSQL usa pg_trgm e o SQLite usa RapidFuzz. O GTIN é validado pelo dígito verificador e nunca deriva do ERP. O histórico de observações permanece nas tabelas existentes.

Os estados são registrados por rodada e produto-mercado. Preços de busca ficam como evidência. A coleta direta valida a identidade antes de atualizar o preço vigente. A revisão registra rótulos e aliases.

## 2026-12-17 — Tauste e acesso público

Foi escolhido exclusivamente o feed autorizado para Compose e Railway. A configuração inválida interrompe a inicialização. No Railway há volumes separados para API e worker, que devem receber a mesma edição do arquivo. A ausência de feed impede a validação. Nenhum arquivo de produção foi inventado.

O seed atualiza a configuração regional e invalida a verificação quando ela muda. A verificação de saúde libera o conector após uma consulta válida. O cliente respeita robots.txt, allowlist, DNS público e pausas por HTTP. A cadência por host é coordenada no banco.

O mapa do Líder é provisório até a leitura do detalhe na unidade. Quando não há mapa de produtos da unidade, a varredura por termos registra cobertura parcial. A varredura da Pompéia e do Atacadão também registra cobertura limitada aos termos consultados.

## 2026-12-09 — Monorepo novo

- **Decisão:** iniciar o Busca-Preço em um repositório limpo, sem reaproveitar código do sistema legado.
- **Alternativas:** copiar módulos do sistema anterior ou migrar por partes.
- **Motivo:** o responsável pediu explicitamente que este projeto fosse criado do zero. A lista de 369 itens e o prompt são os insumos funcionais.

## 2026-12-09 — Stack

- **Decisão:** Python 3.13, Django 5.2, Django REST Framework e drf-spectacular para API; Next.js App Router, TypeScript estrito e Tailwind para interface.
- **Alternativas:** manter páginas Django ou usar um backend JavaScript.
- **Motivo:** corresponde aos requisitos e separa API, interface e worker no monorepo.

## 2026-12-09 — Sem Redis na primeira versão

- **Decisão:** fila persistida no PostgreSQL, com lease e SELECT FOR UPDATE SKIP LOCKED.
- **Alternativas:** adicionar Redis e um sistema de filas externo.
- **Motivo:** o volume inicial cabe numa fila simples, recuperável e observável no banco já necessário ao sistema.

## 2026-12-09 — Correspondência conservadora

- **Decisão:** nomes semelhantes apenas ordenam candidatos. Preço só aparece para mapeamento confirmado, sem divergência, com unidade de venda compatível e observação dentro da validade.
- **Alternativas:** confirmar automaticamente por score de nome.
- **Motivo:** uma comparação errada tem custo maior que uma célula vazia.

## 2026-12-09 — Descoberta direcionada

- **Decisão:** procurar somente os produtos da lista e coletar por URL, SKU ou ID confirmado.
- **Alternativas:** espelhar categorias inteiras.
- **Motivo:** reduzir requisições e risco de bloqueio. Reavaliar somente com cobertura medida após a fase de diagnóstico.

## 2026-12-09 — Um mapeamento por mercado e unidade

- **Decisão:** cada código ERP possui um vínculo independente para cada unidade de supermercado; IDs, SKUs, URLs e contexto regional não são compartilhados entre lojas.
- **Alternativas:** reutilizar o mesmo código/ID entre concorrentes ou considerar catálogo semelhante como equivalência.
- **Motivo:** IDs são locais ao mercado e uma equivalência errada contaminaria a comparação. O comprador confirma cada sugestão.

## 2026-12-09 — Atacadão Marília regionalizado

- **Decisão:** consultar a busca pública GraphQL com seller `atacadaobr630`, canal 1 e região do CEP `17507-650`; ignorar ofertas de qualquer outro seller.
- **Alternativas:** usar a sessão padrão do site ou o primeiro seller retornado.
- **Motivo:** a sessão anônima aponta para CEP de outra praça. A rota pública de regiões e a consulta de Toddynho confirmaram seller, SKU e preço da loja Marília.

## 2026-12-09 — Implantação Railway atual

- **Decisão:** descrever serviços em `.railway/railway.ts`, com PostgreSQL, API, interface, worker e comando curto diário.
- **Alternativas:** adicionar `railway.json` e configurar tudo como Config as Code.
- **Motivo:** a documentação atual da Railway marca `railway.json`/`railway.toml` como legado e recomenda Infrastructure as Code TypeScript. O agendamento diário é configurado no campo Cron Schedule do painel porque o DSL atual não documenta esse campo. Consulte também `docs/runbook.md`.


## 2026-12-17 — Paginação e consultas complementares

A sincronização por termos preserva o cursor por página. A operação pode dividir uma varredura em partes com `sync_catalog_parallel`, mantendo o limitador por host e os resultados de cada parte. Falhas transitórias recebem retentativas espaçadas. A cobertura obtida por termos permanece parcial em relação ao catálogo inteiro.

A busca complementar limita páginas por termo pela configuração `CATALOG_SEARCH_PAGE_BUDGET`, com padrão 2. Quando ainda há páginas, a tentativa registra a pendência e a célula fica parcial até nova execução. Termos já percorridos na sincronização são reaproveitados.

## 2026-12-17 — Busca dirigida v2

O PostgreSQL do Compose passou a ser a referência para a medição operacional. A rodada 9 local serve apenas para diagnóstico. A nova fila mantém o cursor por célula entre reservas. A Pompéia recebe a resposta completa de findProduct sem cortar a lista em 50. O Confiança usa sitemap e detalhe da unidade, respeitando a proibição de pesquisa textual. O Tauste recebeu HTTP 405 ao consultar robots.txt. O acesso automático ao site permanece suspenso e o feed autorizado continua disponível como alternativa.
