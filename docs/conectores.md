# Guia dos conectores

Cada mercado deve implementar busca direcionada e leitura por chave com a interface comum em pricing.connectors.base. A lista permitida define os hosts HTTPS; redirecionamentos são revalidados. A conexão não usa proxies do ambiente.

Antes de ativar um conector:

1. Verifique o fluxo público atual no site e confirme a unidade/região.
2. Faça uma consulta manual de produto conhecido e uma de EAN quando houver GTIN válido.
3. Registre as respostas reais em tests/fixtures/<mercado>/.
4. Implemente parser para preço regular, promoção, clube, disponibilidade e unidade.
5. Teste resposta vazia, formato alterado e HTTP 401/403/429.
6. Confirme que uma resposta divergente suspende o preço e abre revisão.

Não crie seletores nem payloads por suposição. Sem uma fixture real, o conector fica desativado. Sem mapeamento confirmado, nenhuma coleta de preço é executada.

## Atacadão, Marília

O conector usa a busca GraphQL pública `ProductsQuery`. A configuração regional precisa fixar o seller `atacadaobr630`, o canal `1`, o CEP `17507-650` e a região retornada pela rota pública `/api/checkout/pub/regions`. O parser só aceita ofertas cujo `seller.identifier` corresponde ao seller configurado e cuja quantidade mínima é uma unidade. Ofertas por caixa ou quantidade ficam registradas à parte.

A coleta direta repete a consulta com `sku.id:<SKU>` e verifica o ID, SKU, seller e preço unitário antes de gravar a observação. Fixtures reais de busca e consulta direta ficam em `tests/fixtures/atacadao-marilia/`.

