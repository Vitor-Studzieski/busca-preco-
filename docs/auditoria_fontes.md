# Auditoria independente de preços

A auditoria consultou novamente os conectores das filiais para cada valor registrado na matriz anterior. A resposta foi comparada pelo identificador, nome normalizado e valor decimal. A identidade estrita foi avaliada separadamente pelo comparador de nomes. A consulta de preço não comprova disponibilidade em estoque nem valida por si só a equivalência ao ERP.

| Mercado | Exato com identidade estrita e preço conferido | Exato com nome a revisar | Similar com preço conferido | Sem acesso ou falha |
|---|---:|---:|---:|---:|
| Super Pompéia | 273 | 5 | 0 | 0 |
| Líder Pompéia | 106 | 0 | 71 | 1 |
| Líder Herculândia | 101 | 0 | 71 | 0 |
| Confiança | 73 | 14 | 92 | 0 |
| Tauste | 0 | 0 | 0 | 57 |
| Atacadão | 33 | 7 | 104 | 0 |
| Total | 586 | 26 | 338 | 58 |

Foram reconsultados 1.008 valores registrados. O Tauste não disponibilizou o feed autorizado e um detalhe do Líder Pompéia mudou de formato. Os demais 1.206 pares ficaram fora da consulta de preços por não terem valor registrado.

A classificação de similares continua sendo uma sugestão. Os 26 nomes exatos que não passaram na identidade estrita precisam de revisão. A checagem de identidade por nome é uma heurística e pode exigir confirmação humana.

Os resultados por item estão em [auditoria das fontes](../outputs/auditoria_fontes_completa.csv). A auditoria não modifica preços ou vínculos.
