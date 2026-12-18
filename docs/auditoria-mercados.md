# Auditoria de correspondências

A auditoria consulta cada produto em cada unidade e valida o detalhe quando encontra um único candidato compatível. O relatório é somente leitura e não altera vínculos nem preços no banco.

A comparação exige nome e variantes compatíveis, medidas e quantidades iguais, embalagem explicitamente descrita e concordância de GTIN quando cadastrado. Diferenças de apresentação ou dados ambíguos exigem revisão. Uma busca sem correspondência não comprova que o mercado não vende o produto.

## Executar

Com as migrações do banco atualizadas, execute na raiz do projeto.

```sh
.venv/bin/python apps/api/manage.py audit_market_matches --list-id 1 --output exports/nova_auditoria
```

Use `--retailer SLUG` para limitar a uma unidade. Use `--resume` para continuar e `--resume --retry-failed` para repetir falhas e candidatos reconhecidos pelas regras atuais. O JSONL guarda o progresso e o CSV contém o relatório por produto e unidade.

O Tauste depende de um catálogo autorizado e atualizado em `TAUSTE_FEED`. Sem esse arquivo, os itens ficam com fonte indisponível. A consulta respeita o intervalo por domínio e interrompe a rede correspondente quando há bloqueio de acesso.
