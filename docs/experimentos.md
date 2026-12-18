# Experimentos de recuperação

## 17 de dezembro de 2026

A referência operacional é o PostgreSQL do Compose. A [autópsia](autopsia.md) compara a interface à rodada 9 do SQLite. A rodada 212 começou no PostgreSQL com 1.543 vínculos pendentes. Os 671 confirmados foram preservados. A coleta de um preço exige vínculo e detalhe validado.

O [gabarito](../data/gabarito/achados_manuais.csv) contém 180 pares selecionados sem preço nos dois bancos. Nenhuma URL foi fornecida na criação. O comando `measure_manual --run ID --arquivo CAMINHO` lê tentativas encerradas e compara os cinco primeiros resultados por host e caminho. A entrada manual fica fora das buscas, aliases e índice. Um endereço alternativo do mesmo produto pode exigir conferência humana. A amostra vazia não produz estimativa de recall.

## Extração

[Resultados por consulta](../outputs/v2/extracao.csv) e [respostas públicas compactadas](../tests/fixtures/v2). Cada arquivo numérico corresponde à posição da consulta em contagens.json, iniciando em zero. Os números contam registros por resposta. Pode haver repetição entre consultas.

| Unidade | Amostra | Referência | Extraídos antes | Extraídos depois |
|---|---|---:|---:|---:|
| Pompéia | 10 respostas findProduct | 692 | 358 | 692 |
| Líder Pompéia | 10 primeiras páginas HTML | 290 | 290 | 290 |
| Líder Herculândia | 10 primeiras páginas HTML | 290 | 290 | 290 |
| Atacadão | 10 primeiras páginas GraphQL | 475 | 475 | 475 |
| Confiança | 10 detalhes públicos | 10 | 10 | 10 |
| Tauste | robots.txt com HTTP 405 | — | — | — |

Na Pompéia, o corte de 50 descartava 118 registros de leite, 49 de café, 129 de biscoito e 38 de macarrão. O novo extrator processou as respostas integralmente. No Líder foram contados links de produto distintos na unidade. No Atacadão nenhum produto da amostra ficou sem seller compatível ou sem oferta unitária válida. A consulta já era regionalizada, portanto não permite quantificar descartes anteriores do servidor. Os testes comparam HTML e respostas públicas.

## Consulta e paginação

A consulta usa GTIN validado, nomes confirmados, marca, substantivo, variante, medidas equivalentes, sinônimos e marca isolada. A fila persiste a consulta, a página e o histórico por célula. O orçamento é aplicado por reserva. Quando esgota, a próxima reserva continua da posição gravada. Uma página repetida fica sinalizada. O sitemap sozinho deixou de ser prova de catálogo completo.

O índice do Confiança continha espaços ao redor das URLs. Após remover os espaços, foi possível carregar 16.894 produtos provisórios de Marília. A busca textual permanece bloqueada. Os detalhes são consultados por URL da unidade.

O ganho de extração não mede recall top 5 nem precisão. Ambos dependem das verificações independentes. A fase de revisão cega é posterior à validação inicial.

## Renderização do Líder

Nas 20 respostas HTML salvas, o Chrome offline com os scripts embutidos mostrou 20 links para Toddynho e 30 para cada uma das outras nove consultas de cada loja. O extrator encontrou a mesma contagem em todas as páginas. Com JavaScript desabilitado, os blocos do Next.js permaneceram ocultos. A [comparação](../outputs/v2/navegador.csv) usa o HTML salvo e não abrange requisições posteriores de hidratação. Na Pompéia e no Atacadão a referência é a resposta da API, sem comparação independente da vitrine renderizada.

## Reavaliação das 484 células da rodada 9

O primeiro ensaio com três estados por atributo encontrou alternativas sem conflito em 96 das 167 rejeições. A revisão das grafias de marcas aumentou esse número para 107. O [CSV por ERP](../outputs/v2/reavaliacao.csv) mostra a classificação simulada usando o índice local disponível. O índice e os nomes de referência também mudaram desde a rodada 9. A simulação preserva os preços e os vínculos.

| Situação anterior | Ambíguos | Rejeitados | Único em revisão | Propostas B | Mudanças |
|---|---:|---:|---:|---:|---:|
| 255 ambíguos | 222 | 7 | 13 | 13 | 33 |
| 167 rejeitados | 79 | 60 | 26 | 2 | 107 |
| 62 em revisão | 28 | 2 | 20 | 12 | 42 |

Em 182 casos a classificação mudou. Omissão unilateral de sabor ou embalagem permanece em revisão. Alternativas sem conflito podem ser ambíguas. Uma proposta B ainda passa pela validação de identidade e coleta direta. As 27 propostas não foram contabilizadas como preços.

## Coleta das 15h

O enriquecimento copiou marcas inferidas de títulos da Pompéia para o cadastro. A coleta das 15h encontrou diferenças entre esses nomes e o campo de marca das lojas. Os 661 preços comparáveis iniciais chegaram a 603, com 60 saídas e duas entradas do Confiança. O problema ficou evidente na água Crystal, registrada pelo Líder como Água Crystal. A auditoria salvou [52 detalhes](../tests/fixtures/v2/marcas/dados.csv) cujo único veto era a marca. A marca VeryGurt da bebida Carolina continua divergente. A regra exige evidência nos nomes para abreviações e verifica a variante sem açúcar nos dois lados. A rodada 214 só pode recuperar um vínculo anterior com nova leitura, mesmo ID, URL e nome, preço válido e aprovação das demais verificações. O teste com a página salva do Líder cobre marca incompatível e recuperação.

## Captura assistida

O comprador pode abrir os três primeiros candidatos, dispensá-los em conjunto ou registrar o preço visto com URL e data. A API vincula a autoria à sessão. Preços manuais ficam separados do preço comparável. O Confiança confirmou as dez URLs de teste com a lista de Marília e rejeitou os IDs divergentes. No Atacadão, a busca pelo texto do endereço exige a mesma página e oferta unitária do vendedor local. A busca por URL pode falhar se o produto estiver fora da primeira página dessa consulta. As fotos dependem do endereço retornado por cada fonte.

Nenhum desses testes fornece o recall dos achados humanos, a precisão independente ou a taxa de falsos negativos.

Na rodada 214, dos 52 vínculos verificados, 34 recuperaram preço comparável, dois tinham preço listado sem estoque e 16 ficaram em revisão. Os [11 detalhes do Confiança](../tests/fixtures/v2/marcas/confianca.csv) tinham veto de marca e de identidade. Em nove deles, o catálogo trouxe COCA COLA e o cadastro trazia cocacola. Um registro de Sprite trouxe COCA COLA e permaneceu fora da revalidação. A comparação de marca e linha exige que ambos os termos apareçam no ERP e no título para os pares Garoto e Baton, Nestlé e Prestígio, Conti e Taubaiana.

A rodada 215 terminou com 16 coletas diretas válidas em 16 vínculos reavaliados. As rodadas 214 e 215 recuperaram, juntas, 50 preços comparáveis. A fotografia das 15h16 tinha 653 preços. Dez dos 661 originais ficaram fora da comparação e dois novos entraram. A lista abaixo identifica todas as perdas relativas à fotografia inicial do PostgreSQL.

| Mercado | ERP | Item | Evidência para revisão |
|---|---|---|---|
| Líder Pompéia e Herculândia | 203059 | Coca 1 L | A marca da loja especifica Original, ausente no ERP |
| Líder Pompéia e Herculândia | 200989 | Coca 2 L | A marca da loja especifica Original, ausente no ERP |
| Líder Pompéia e Herculândia | 201721 | Coca 600 ml | A marca da loja especifica Original, ausente no ERP |
| Líder Pompéia e Herculândia | 193474 | Coca PET 200 ml | A marca da loja especifica Original, ausente no ERP |
| Líder Pompéia | 58230 | Bebida láctea Carolina morango 510 g | O título traz Carolina e a marca informa VeryGurt |
| Confiança Marília | 14884 | Sprite PET 200 ml | O título traz Sprite e a marca informa COCA COLA |

A palavra Original no campo de marca é uma informação adicional de variante. Os oito casos de Coca exigem revisão. O motivo persistido pela coleta anterior foi marca diferente. O [detalhamento](../outputs/v2/perdas_atuais.csv) contém também os produtos com preço listado e sem estoque e os vínculos com histórico anterior. A rodada de busca segue aberta.
