# Relatório final da resolução v2

Fotografia de 17/12/2026 17:00:49, horário de Brasília. A meta é aproximar a cobertura de 369 produtos por mercado onde houver equivalentes verificáveis.

| Mercado | Antes | Auto vigente | Manual | Total | Elegível | Revisão humana | Acesso/fonte | Ausência provável | Ausência confirmada | Outras pendências | Na fila |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| atacadao-marilia | 34 | 37 | 0 | 369 | 369 | 320 | 0 | 12 | 0 | 0 | 0 |
| confianca-marilia | 86 | 86 | 0 | 369 | 369 | 271 | 0 | 12 | 0 | 0 | 0 |
| lider-herculandia | 97 | 100 | 0 | 369 | 369 | 252 | 0 | 12 | 0 | 5 | 0 |
| lider-pompeia | 105 | 106 | 0 | 369 | 369 | 246 | 0 | 12 | 0 | 5 | 0 |
| pompeia-l02 | 274 | 274 | 0 | 369 | 369 | 83 | 0 | 12 | 0 | 0 | 0 |
| tauste-marilia | 57 | 57 | 0 | 369 | 369 | 0 | 312 | 0 | 0 | 0 | 0 |
| Total | 653 | 660 | 0 | 2214 | 2214 | 1172 | 312 | 60 | 0 | 10 | 0 |

Revisão humana reúne candidatos ambíguos ou com identidade pendente. Ausência provável inclui produção própria e exige confirmação. Outras pendências incluem coleta vencida ou revalidação adiada. O denominador elegível desconta apenas ausências confirmadas.

Em relação às 15h16, houve 7 ganhos e 0 perdas. Em relação à fotografia posterior da interface, houve 7 ganhos e 8 perdas. A lista por ERP está em [ganhos e perdas](../outputs/v2/ganhos_perdas.csv).

## Execução e limites

As rodadas 218–221 terminaram. Houve buscas limitadas pela paginação e revalidações adiadas. A ausência de jobs na fila não implica que todos os pares tenham preço. Dois dos dez pares historicamente perdidos voltaram a ter preço vigente. Os demais estão detalhados em [perdas por par](perdas_v2.md).

## Decisões pendentes

- Revisar identidades e candidatos na tela de triagem. A confirmação humana determina o teto real de cobertura.
- Obter fonte autorizada para o Tauste. A proveniência dos 57 preços legados não comprova autorização atual. A solicitação está em [Tauste](tauste.md).
- Confirmar ou rejeitar ausência provável por mercado, especialmente produção própria. Nenhuma ausência foi confirmada nesta fotografia.
- Preencher e validar o gabarito independente antes de medir precisão e recall. O árbitro permanece desativado.

## Árbitro local

- llama (Llama 3.2 1B): 2/10 acertos, 4 erros de execução.
- qwen (Qwen2.5 1.5B): 0/10 acertos, 8 erros de execução.

Os dez exemplos são provisórios. Erros e tempos excedidos contam como não acertos. O benchmark ocorreu sob carga compartilhada e não estima precisão em produção.

Detalhes por fase e resultados de cobertura estão em [medições](medicoes_v2.md). As escolhas técnicas estão em [decisões](decisoes_v2.md).
