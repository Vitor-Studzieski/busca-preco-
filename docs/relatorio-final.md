# Relatório final da execução

Execução local em 17/12/2026, com 369 produtos e seis unidades. A rodada 9 terminou como parcial. A cobertura considera preços vigentes e vínculos validados, com janela de 24 horas.

## Cobertura

| Unidade | Antes | Depois | Variação |
|---|---:|---:|---:|
| Pompéia L02 | 261 · 70,7% | 261 · 70,7% | +0 |
| Líder Pompéia | 53 · 14,4% | 68 · 18,4% | +15 |
| Líder Herculândia | 0 · 0,0% | 25 · 6,8% | +25 |
| Tauste Marília | 0 · 0,0% | 0 · 0,0% | +0 |
| Confiança Marília | 0 · 0,0% | 0 · 0,0% | +0 |
| Atacadão Marília | 0 · 0,0% | 10 · 2,7% | +10 |

Total de 364 preços vigentes em 2.214 células, contra 314 na linha de base.

## Estados da rodada

| Estado | Células |
|---|---:|
| Preço atual coletado | 364 |
| Candidato aguardando confirmação | 62 |
| Mais de um candidato ambíguo | 255 |
| Nenhum resultado nas consultas executadas | 0 |
| Candidatos rejeitados com motivos | 167 |
| Produto indisponível com evidência de detalhe | 0 |
| Fora de sortimento confirmado | 0 |
| Falha de rede ou limite de acesso | 0 |
| Conector não verificado ou desabilitado | 369 |
| Fonte ausente ou vencida | 369 |
| Identidade divergente na coleta | 4 |
| Rodada parcial ou interrompida | 624 |

As 624 células parciais registraram páginas complementares pendentes. Os limites são configuráveis por `CATALOG_SEARCH_PAGE_BUDGET`. Aumentar o orçamento e executar nova rodada amplia a paginação. As 4 divergências tiveram o preço retirado da comparação.

A lista por ERP, mercado e causa está em [sem_preco.csv](../outputs/cobertura/sem_preco.csv). O conjunto completo está em [celulas.csv](../outputs/cobertura/celulas.csv).

## Sincronização

| Unidade | Resultado | Itens únicos na rodada de catálogo |
|---|---|---:|
| Pompéia L02 | Parcial, cobertura limitada aos termos | 4.033 |
| Líder Pompéia | Completa para o sitemap da unidade | 1.000 |
| Líder Herculândia | Parcial, varredura dos termos concluída | 6.073 |
| Atacadão Marília | Parcial, varredura dos termos concluída | 5.029 |
| Confiança Marília | Bloqueio por robots.txt | 0 |
| Tauste Marília | Feed autorizado ausente | 0 |

A rodada de coleta ocorreu durante a indexação complementar. Os números representam o resultado dessa execução e podem mudar em uma nova rodada. A varredura por termos não demonstra cobertura integral dos catálogos.

## Benchmark e validação

O benchmark histórico contém 314 pares positivos e nenhum negativo rotulado. Recall de candidatos de 97,77%, precisão automática observada de 100% em 204 decisões simuladas e taxa de revisão de 32,80%. O índice contém vínculos históricos usados no gabarito. Esses resultados não demonstram precisão acima de 99% em casos independentes.

Passaram 59 testes Django em SQLite e PostgreSQL 17, 26 testes pytest, lint, verificação Django, migrações, geração OpenAPI e tipos, lint e build web. O teste PostgreSQL usou um contêiner temporário removido ao término.

## Decisões humanas e riscos

- Fornecer e manter o feed autorizado do Tauste nos volumes de API e worker.
- Obter uma fonte autorizada para Confiança. A política pública de acesso impediu a indexação.
- Revisar candidatos ambíguos e pendências de paginação. Validar as divergências de identidade antes de confirmar novos vínculos.
- Acrescentar exemplos negativos revisados ao gabarito e avaliar um conjunto independente.
- Revisar os 115 cadastros sem medida extraída. Foram identificados 189 GTINs validados no banco local.
- Validar o ambiente e os volumes antes de qualquer implantação no Railway. Nenhuma implantação foi realizada.
