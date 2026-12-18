Metas não atingidas

## PostgreSQL da interface em 17/12/2026 às 15h16 de Brasília

Cada unidade tem 369 produtos. Antes e agora contam preços automáticos vigentes e disponíveis. O máximo informado pelo comprador é uma referência histórica. A coluna de candidatos conta pares com algum nome no top 5 da rodada 212, inclusive opções vetadas. A contagem de confirmados inclui vínculos anteriores. Ganhos e perdas comparam os mesmos códigos ERP nos dois retratos.

| Mercado | Máximo | Antes | Candidatos | Confirmados | Com preço agora | Ganhos | Perdas | Fila |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| pompeia-l02 | 274 | 274 | 86 | 274 | 274 | 0 | 0 | 9 |
| lider-pompeia | 114 | 110 | 53 | 109 | 105 | 0 | 5 | 202 |
| lider-herculandia | 107 | 101 | 54 | 102 | 97 | 0 | 4 | 208 |
| confianca-marilia | 85 | 85 | 284 | 86 | 86 | 2 | 1 | 0 |
| tauste-marilia | 57 | 57 | 0 | 57 | 57 | 0 | 0 | 0 |
| atacadao-marilia | 36 | 34 | 109 | 34 | 34 | 0 | 0 | 226 |
| Total | 673 | 661 | 586 | 662 | 653 | 2 | 10 | 645 |

A rodada 212 abrange os 1.543 pares inicialmente sem vínculo confirmado. Os 671 anteriores também aparecem na tabela. O agendamento das 15h reavaliou vínculos em paralelo. A versão do comparador mudou durante a execução. Esta fotografia operacional não isola o efeito de uma regra.

## Autópsia nos mesmos 180 pares

| Causa | Rodada 9 no SQLite | Situação atual no PostgreSQL |
|---|---:|---:|
| connector_unverified | 30 | 0 |
| fonte_indisponivel | 30 | 0 |
| multiplos_candidatos | 26 | 54 |
| paginas_pendentes | 76 | 69 |
| revisar_candidato | 4 | 6 |
| tauste_feed_missing | 0 | 30 |
| unavailable_price_captured | 0 | 1 |
| vetos | 14 | 20 |

Os bancos têm históricos diferentes. Pendências não equivalem a buscas sem resultado. A [lista de produtos sem preço](../outputs/v2/sem_preco_v2.csv) inclui as consultas registradas, candidatos, motivo e próxima ação. Lista vazia de termos também ocorre na leitura do sitemap do Confiança. O [histórico de perdas](../outputs/v2/perdas_atuais.csv) inclui observações anteriores à linha de base. O máximo histórico do Atacadão veio sem os códigos ERP, o que impede identificar com certeza quais dois itens explicam a diferença inicial.

## Validação independente

Recall top 5 sem medição em cada uma das seis unidades, com 0 pares completos no [gabarito](../data/gabarito/achados_manuais.csv). Faltam URL e termo de 20 a 30 achados por unidade. Precisão automática sem medição, com zero casos independentes revisados. A revisão precisa incluir positivos e negativos. A amostra cega de 30 pendências por mercado aguarda o fechamento da fila e a conferência humana. O limite de 10% permanece sem medição.

## Evidências e acesso

O Tauste respondeu HTTP 405 ao robots.txt dos dois hosts. A pausa registrada vai até 18h53 de Brasília em 17/12. Acesso público depende de permissão e nova verificação. Sem feed autorizado, a alternativa é registrar manualmente preço, autor, URL e data. O Confiança proíbe /search, /*/search e /*Nrpp=. A coleta utiliza o sitemap e detalhes de Marília.

Veja [autópsia e hipóteses](autopsia.md), [experimentos](experimentos.md), [reavaliação dos 484 casos](../outputs/v2/reavaliacao.csv), [marcas nos detalhes](../tests/fixtures/v2/marcas/dados.csv) e [rodada em andamento](../outputs/v2/rodada_212.csv).
