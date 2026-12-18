# Autópsia da rodada 9 e da interface

A interface do Compose na porta 13000 encaminha para api:8000 e PostgreSQL busca_preco. A API em execução tinha 23 modelos e não tinha pricing_cellstate. O SQLite local usado na rodada 9 tinha 30 modelos. Os IDs de rodada são locais a cada banco. O PostgreSQL é a referência operacional. Nenhum preço foi copiado entre bancos.

A [amostra](../outputs/v2/autopsia.csv) tem 30 pares por mercado, sorteados com semente 913 na interseção sem preço dos dois bancos. Inclui chave da célula, tentativa, consultas, métricas, cinco candidatos, último job e contagem de candidatos na interface. A causa é a etapa observada no SQLite. Sem a URL humana ainda não há como demonstrar onde um item específico do site foi perdido.

| Mercado | connector_unverified | fonte_indisponivel | multiplos_candidatos | paginas_pendentes | revisar_candidato | vetos |
|---|---:|---:|---:|---:|---:|---:|
| atacadao-marilia | 0 | 0 | 15 | 2 | 3 | 10 |
| confianca-marilia | 30 | 0 | 0 | 0 | 0 | 0 |
| lider-herculandia | 0 | 0 | 4 | 23 | 1 | 2 |
| lider-pompeia | 0 | 0 | 4 | 26 | 0 | 0 |
| pompeia-l02 | 0 | 0 | 3 | 25 | 0 | 2 |
| tauste-marilia | 0 | 30 | 0 | 0 | 0 | 0 |

## Exemplos verificáveis

- **connector_unverified** — confianca-marilia ERP 168120 (célula 929), confianca-marilia ERP 20226 (célula 1301), confianca-marilia ERP 970 (célula 473)
- **fonte_indisponivel** — tauste-marilia ERP 20227 (célula 1312), tauste-marilia ERP 1470 (célula 1216), tauste-marilia ERP 18170 (célula 2146)
- **multiplos_candidatos** — atacadao-marilia ERP 2369 (célula 378), atacadao-marilia ERP 17123 (célula 78), atacadao-marilia ERP 598 (célula 1116)
- **paginas_pendentes** — atacadao-marilia ERP 1748 (célula 1434), atacadao-marilia ERP 1470 (célula 1218), lider-herculandia ERP 232043 (célula 1551)
- **revisar_candidato** — atacadao-marilia ERP 23334 (célula 66), atacadao-marilia ERP 15284 (célula 180), atacadao-marilia ERP 1474 (célula 1212)
- **vetos** — atacadao-marilia ERP 202109 (célula 1596), atacadao-marilia ERP 18490 (célula 1998), atacadao-marilia ERP 20226 (célula 1302)

## Hipóteses

1. H1 confirmada em parte. Há 624 marcações de páginas pendentes. Em 86 da Pompéia, atingir o limite local de 50 foi tratado como evidência de próxima página mesmo sem cursor. Nos Líder foram 247 e 259, no Atacadão 32. O comando reiniciava no começo.
2. H2 confirmada quanto à falta de prova. O código inferia completude com qualquer quantidade positiva de URLs. A rodada de 1.000 URLs não provou exaustividade.
3. H3 confirmada quanto à geração. A sincronização usava apenas descrições normalizadas e a busca complementar chegou a enviar medidas isoladas. O impacto no recall depende da revisão.
4. H4 confirmada quanto à queda de cobertura entre etapas. O catálogo de Herculândia tinha 6.073 itens para 25 preços e o Atacadão 5.029 para 10. Esses totais não identificam quantos itens da lista existiam.
5. H5 confirmada no código. A diferença entre conjuntos de tokens gerava veto mesmo com omissão unilateral. Falsos negativos individuais aguardam confirmação.
6. H6 sem duplicação de ID externo entre elegíveis nas 255 ambiguidades. Equivalência entre IDs distintos exige confirmação.
7. H7 confirmada no SQLite. O feed estava ausente. No PostgreSQL existiam 57 preços vigentes. As duas consultas a robots.txt do Tauste receberam HTTP 405 em 17/12 às 15h53 UTC, com pausa de seis horas. Nenhuma navegação adicional foi tentada.
8. H8 confirmada. O [robots.txt](../tests/fixtures/v2/www.confianca.com.br.txt) proíbe /search, /*/search e /*Nrpp= para *. A busca de Marília está incluída. Sitemap e /marilia/p/ ficam permitidos pelas regras publicadas. A verificação antiga exigia uma busca proibida.
9. H9 confirmada. A [extração PostgreSQL](../outputs/v2/interface_antes.csv) contém 671 vínculos e 661 preços comparáveis. O SQLite tinha 364 preços. A contagem de candidatos PostgreSQL inclui qualquer registro não dispensado, sem garantia de pertinência ou vigência.
10. H10 confirmada. Os 314 positivos históricos também alimentaram o índice. Não há negativos independentes. O recall antigo não mede a recuperação de achados manuais no top 5.

## Verificação posterior

O índice do Confiança continha espaços nas entradas de sitemap. A comparação literal do endereço descartava o mapa correto. Depois de normalizar os espaços, foram indexadas 16.894 URLs de produto de Marília no PostgreSQL. Dez detalhes consultados confirmaram o contexto da unidade. As [respostas](../tests/fixtures/v2/confianca-marilia) estão preservadas. Os testes de extração estão em [experimentos](experimentos.md).
