# Catálogo autorizado do Tauste Marília

Em 17/12/2026 os dois hosts responderam HTTP 405 ao pedido de robots.txt. Essa resposta impediu verificar as regras atuais. O conector ativo utiliza um catálogo fornecido com autorização. Não existe uma ligação ativa com a loja enquanto a fonte não estiver disponível.

O fornecedor ou integrador deve publicar um arquivo JSON UTF-8 em `data/feeds/tauste-marilia.json`, substituído por renomeação atômica a cada atualização. O worker monta essa pasta somente para leitura. O formato abaixo é ilustrativo, com dados fictícios. Não é um arquivo de produção.

```json
{
  "store": "tauste-marilia",
  "observed_at": "2025-01-01T12:00:00-03:00",
  "products": [{
    "id": "123",
    "sku": "789",
    "name": "Produto de exemplo 1L",
    "unit": "unidade",
    "regular_price": "4.59",
    "available": true
  }]
}
```

O identificador e o SKU são textos e devem corresponder aos IDs da loja. O campo opcional `gtin` aceita código de barras válido. Informe o preço regular em reais, sem aplicar descontos de clube, e use `kg` ou `unidade`. O instante da observação exige fuso. Não são aceitas datas futuras, arquivos com 16 MiB excedidos, IDs duplicados ou observações vencidas (24 horas por padrão).

Os ciclos de coleta leem o último arquivo e preservam a data original. A busca por novos produtos ocorre nos ciclos de descoberta. Uma variação de pelo menos 40% exige confirmação em uma edição posterior do catálogo. Uma ausência não apaga o vínculo. O preço deixa de ser comparável quando expira. Nenhuma aprovação manual é necessária para os vínculos válidos.

O canal da unidade é [Fale conosco do Tauste Marília](https://tauste.com.br/marilia/contact/). Este formato é um contrato de entrada do Busca-Preço. A disponibilidade e o formato oficial do fornecedor ainda precisam ser confirmados.

## Acesso público e alternativa manual

A opção pública exige verificação prévia dos termos, TAUSTE_MODE=public e TAUSTE_PUBLIC_AUTHORIZED=1. A configuração ativa permanece em feed. O cliente público consulta as regras de acesso e respeita as pausas por host. O navegador só recebe páginas obtidas com sucesso. A opção pública não foi validada online após o HTTP 405. A captura assistida na revisão registra origem manual, autor, data, endereço e preço sem consultar o site.

## Pedido de autorização para a unidade Marília

Olá, equipe do Tauste. Estamos desenvolvendo uma ferramenta de comparação de preços para compradores em Marília. Gostaríamos de saber se vocês disponibilizam um catálogo autorizado com identificação do produto, código de barras, descrição, embalagem, preço regular, disponibilidade, URL e horário de atualização. Caso permitam consulta automatizada, poderiam informar os endereços autorizados, a frequência máxima e os termos de uso? Agradecemos a orientação.
