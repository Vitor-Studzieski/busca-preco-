# Medições da resolução v2

Fotografia operacional em 17/12/2026 17:00:49, horário de Brasília. A fila pode continuar mudando.
Fonte atual: PostgreSQL da interface. Base das 15h16 reconstruída pelos pares ausentes em sem_preco_v2.csv.
Preços automáticos exigem observação vigente, disponível e identidade validada. Preços manuais são contados separadamente.
Elegível desconta apenas ausência confirmada. Produção própria provável permanece visível até confirmação.

| Mercado | Antes | Auto agora | Manual | Total | Elegível | Ganhos | Perdas | GTIN confirmado |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| atacadao-marilia | 34 | 37 | 0 | 369 | 369 | 3 | 0 | 0 |
| confianca-marilia | 86 | 86 | 0 | 369 | 369 | 0 | 0 | 0 |
| lider-herculandia | 97 | 100 | 0 | 369 | 369 | 3 | 0 | 0 |
| lider-pompeia | 105 | 106 | 0 | 369 | 369 | 1 | 0 | 0 |
| pompeia-l02 | 274 | 274 | 0 | 369 | 369 | 0 | 0 | 6 |
| tauste-marilia | 57 | 57 | 0 | 369 | 369 | 0 | 0 | 0 |
| Total | 653 | 660 | 0 | 2214 | 2214 | 7 | 0 | 6 |

## Pendências por mercado

| Mercado | Fila/reservado/retentativa | Ambíguo | Revisão | Ausência provável | Ausência confirmada | Acesso/fonte | Outros |
|---|---:|---:|---:|---:|---:|---:|---:|
| atacadao-marilia | 0 | 170 | 150 | 12 | 0 | 0 | 0 |
| confianca-marilia | 0 | 150 | 121 | 12 | 0 | 0 | 0 |
| lider-herculandia | 0 | 176 | 76 | 12 | 0 | 0 | 5 |
| lider-pompeia | 0 | 178 | 68 | 12 | 0 | 0 | 5 |
| pompeia-l02 | 0 | 58 | 25 | 12 | 0 | 0 | 0 |
| tauste-marilia | 0 | 0 | 0 | 0 | 0 | 312 | 0 |

## Regressões históricas

Na fotografia anterior da interface havia 661 preços. A base das 15h16 tinha 10 perdas e 2 ganhos. Dos pares perdidos, 2 têm preço vigente agora.
O arquivo [ganhos e perdas](../outputs/v2/ganhos_perdas.csv) identifica cada ERP. A reavaliação dos dez pares anteriores está em [perdas por par](perdas_v2.md).

## Árbitro e validação humana

- llama: 2/10 acertos, 4 erros de execução.
- qwen: 0/10 acertos, 8 erros de execução.
Os erros de execução contam como não acertos. O limite de resposta foi de 20 segundos. Os dez rótulos são provisórios. A precisão automática em amostra cega e o recall top 5 em achados independentes estão sem medição até validação humana.

## Fases

| Fase | Implementação | Aceite medido |
|---|---|---|
| 0 | Base e estados da fila | 2.214 pares na fotografia |
| 1 | Limite por host e prioridade | Rodadas 218–221 encerradas, com pendências de resolução registradas |
| 2 | GTIN e cache de detalhe | Contagem por mercado acima; falso positivo sem medição humana |
| 3 | Especificações e equivalências | Testes automatizados; sementes aguardam validação humana |
| 4 | Política e árbitro restrito | Comparação acima; árbitro desativado em produção |
| 5 | Revisão em lote e importação | Gabarito independente depende de achados humanos |
| 6 | Categorias, níveis e preço manual | Filtro implementado; elegibilidade usa exclusões confirmadas |
| 7 | Versões e ganhos/perdas | Dez pares históricos reavaliados; resultado por ERP no CSV |

Rodadas encerradas podem conter buscas limitadas ou revalidações adiadas. A fila vazia não garante preço para todos os pares. O limite de paginação e a falta de fonte autorizada continuam registrados nas evidências operacionais.
