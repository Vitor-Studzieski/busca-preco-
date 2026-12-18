# Diagnóstico dos mercados

Data das consultas: 2026-12-09. A lista `BUSCA_PRECO_369_Produtos_Comuns.txt` contém 369 códigos ERP únicos, descrições e dados de curva. Não contém EAN/GTIN nem IDs dos produtos nos mercados. O ERP permanece identificador interno e não é enviado como EAN.

## Evidência pública observada

| Mercado | Busca e região | Identidade / preço | Situação |
| --- | --- | --- | --- |
| Super Pompeia, Loja 02 | Contexto público validado pela API `/group/v1.04/init`: unidade 897, Pompéia-SP, CEP 17580-000. Busca por descrição validada em `/user/v1.04/findProduct`. Uma amostra de 30 produtos da lista teve 30 respostas HTTP 200 com candidatos; cada consulta também validou o contexto da unidade. | A busca de Toddynho contém o candidato `ACHOCOLATADO TODDYNHO 200ML`: SKU externo `201792`, GTIN `7894321722016`, preço observado 3,25. O mesmo resultado contém Toddynho Levinho como outro produto. | Descoberta habilitada. A amostra confirma funcionamento da busca, não equivalência de todos os candidatos. A revisão do ID por produto continua necessária. |
| Super Líder, Pompéia | Busca verificada na rota `/1/busca?q=...`. A rota antiga `/busca?q=...` respondeu 404. Foram consultados 30 produtos; as 30 respostas foram HTTP 200 e continham links de candidatos. | Fixtures reais registram `modelId=147608`, SKU `00117913`, nome Toddynho 200 ml e preço 2,99. ID de comércio da loja 1: `277596`. | Busca e detalhe validados para a amostra observada. Ainda exige confirmação de cada vínculo; coleta de uma unidade não valida outra. |
| Super Líder, Herculândia | Busca verificada na rota `/2/busca?q=...`. Foram consultados 30 produtos; as 30 respostas foram HTTP 200 e continham links de candidatos. | Fixture real para o mesmo `modelId=147608` e SKU, ID de comércio da loja 2 `296265`, preço 2,99. Contexto da unidade preservado no caminho `/2`. | Busca e detalhe validados para a amostra observada. Cada unidade mantém seu próprio ID e observação. |
| Tauste, Marília | Formulário público aponta para `/marilia/catalogsearch/result/?q=...`. As consultas do ERP foram HTTP 200 sem resultados. Foram feitas 30 consultas e uma nova estratégia gerou 58 requisições HTTP no total, sem candidatos para os termos gerados naquela amostra. Isso não prova que os produtos não sejam vendidos. | Busca pública normalizada separada encontrou Toddynho: ID `56581`, SKU `12114`; fixture de detalhe registra produto 200 ml e preço regular 3,07. | Rota, parser e detalhe validados para o exemplo. IDs ainda aguardam confirmação na interface. |
| Confiança, Marília | Busca pública verificada em `/marilia/search?Ntt=...`; a resposta confirma `ConfiancaEsmeralda` e `DefaultPriceListEsmeralda`. A amostra de 30 descrições teve 27 respostas com candidatos e 3 sem resultado; todas foram HTTP 200. | Toddynho comum: SKU/ID `208981`, página de detalhe confirma preço regular 3,07 e disponibilidade. Toddynho Levinho é outro SKU (`956163`), também 3,07. | Descoberta e leitura por URL habilitadas após validação de busca, preço e unidade Marília. Cada candidato continua sujeito à revisão. |
| Atacadão, Marília | A rota pública de regiões para o CEP `17507-650` retornou a loja `Marília`, seller `atacadaobr630`, canal 1 e região `v2.204F50363558023C62BD34905DEC53C2`. A busca oficial `ProductsQuery` usa seller e região explicitamente. | Toddynho Chocolate 200 ml: SKU externo `23204`; preço unitário R$ 2,99, com preço por quantidade de R$ 2,79 a partir de 3 unidades. A consulta por `sku.id:23204` repetiu a mesma identidade, seller e preços. | Busca e coleta direta habilitadas para o seller Marília. Resultados de seller diferente são descartados. |

As rotas públicas de busca e detalhe do Super Pompéia Loja 02, do Líder nas duas unidades, do Tauste e do Confiança Marília foram verificadas para permitir descoberta de candidatos nesses mercados. Quando as regras textuais rígidas não resolvem, o Meta Llama local pode sugerir um dos candidatos reais já retornados; marca, medida, embalagem e variantes importantes continuam protegidas antes da confirmação humana. A busca não confirma o preço; o worker consulta o ID diretamente antes de gravá-lo. Não houve respostas HTTP 401, 403 ou 429 durante as consultas. O worker pausa a rede por seis horas após 401/403 e por 30 minutos após 429. A pausa cobre todos os mercados que compartilham o mesmo conector.

## Como a lista alimenta IDs por mercado

Cada item da lista cria uma relação independente para cada mercado. O código ERP identifica o produto mestre; o mapeamento de mercado armazena ID externo, SKU, GTIN quando disponível, URL e evidência. A descoberta pública cria candidatos. Uma única correspondência de alta confiança pode ser confirmada pelo worker; alternativas ambíguas continuam para revisão. Um GTIN válido obtido de um vínculo confiável é guardado no produto mestre para ajudar a localizar o mesmo item nos outros mercados. Só um vínculo confirmado pode iniciar consulta por chave direta.

Busca sem resultado não muda o estado para “não vendido”. Essa decisão exige confirmação humana explícita. A tela de comparação só exibe preço de um mapeamento confirmado, sem divergência e com observação dentro da validade de 24 horas.

## Cobertura que falta antes de ativar a coleta diária

- Para cada conector, registrar fixture real de sucesso, vazio, detalhe, mudança de formato e bloqueio; completar a amostra de até 30 itens quando a rota e a região estiverem verificadas.
- Executar `bootstrap_mappings` após a implantação para processar os candidatos já encontrados, buscar combinações ainda sem candidato e iniciar coleta direta dos vínculos confirmados.
- As células ambíguas ou sem resultado continuam sem preço até surgir nova evidência ou alguém revisar o vínculo. “Sem resultado” nunca é convertido automaticamente em “não vendido”.
- A coleta diária atualiza preços de IDs confirmados e tenta redescobrir vínculos pendentes, candidatos ou divergentes; jobs de descoberta já ativos não são duplicados. No Docker local, `daily-scheduler` usa `COLETA_HORARIO_LOCAL=06:00`; em Railway, configure o serviço Cron para `0 9 * * *` (09:00 UTC, 06:00 em São Paulo).

## Volume esperado

- 369 produtos em seis mercados representam até 2.214 combinações por rodada quando todos os vínculos estiverem confirmados.
- Listas repetidas compartilham o mesmo produto mestre e não multiplicam a coleta diária. Três listas totalmente distintas de 369 produtos representam até 6.642 combinações.
- Com intervalo mínimo de 0,35 segundo por host, uma chamada por combinação levaria cerca de 13 minutos para 2.214 combinações em um worker sequencial, antes de latência, páginas adicionais e retentativas. O planejamento diário dá até 90 minutos para concluir, mas a duração real precisa ser medida após liberação dos conectores.
- O sistema consulta somente itens da lista e chaves confirmadas; não espelha catálogo nem percorre categorias inteiras.
