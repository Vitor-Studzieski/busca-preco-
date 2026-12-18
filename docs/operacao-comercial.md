# Operação comercial do Busca-Preço

## Comparação

A lista ativa usa os mercados habilitados. O preço regular do Pompeia menos o do concorrente determina a diferença em reais. O percentual divide essa diferença pelo preço concorrente e multiplica por 100. Diferença positiva indica que o Pompeia está mais caro. Empates são neutros. Uma linha precisa de preço válido na referência e em pelo menos um concorrente, com unidade de venda conhecida e compatível. Un, und, unid e unidade são equivalentes. Preços de clube, ofertas, dados de busca e leituras de encartes aparecem separados.

O índice é a média simples das relações entre o preço próprio e o menor concorrente por produto, multiplicada por 100. A base varia conforme a cobertura. O gráfico usa a última leitura válida de cada dia local. O indicador atual usa a validade configurada e pode incluir preços da véspera. O ranking considera a cesta em comum com cada concorrente. O histórico usa a última leitura diária e os arquivos históricos incluem todas as observações de sucesso.

Em Comparar preços, escolha os concorrentes visíveis e os filtros. Favoritos e filtros são salvos por usuário, navegador e lista. Clique no produto ou no preço para abrir o histórico. A tela Relatórios exporta todas as lojas para os produtos filtrados. A impressão do resumo usa as lojas visíveis. Para PDF, use Salvar como PDF na janela de impressão. O fechamento automático das 19h salva o Excel de cada lista ativa. Os 31 arquivos mais recentes aparecem em Relatórios.

## Coleta e entradas complementares

Usuários administrativos podem alterar horários em Central de coletas. A rotina verifica a agenda a cada 30 segundos e recupera o último horário após reinício. Uma alteração retroativa pode enfileirar o último horário ainda não processado. Testar coleta gera uma coleta real de um produto já vinculado.

O cadastro complementar pode ser enviado pela Central ou disponibilizado em `data/feeds/cadastro.csv`. O agendador lê a versão mais recente na inicialização e quando a data de modificação muda. Publicar por renomeação atômica. O arquivo UTF-8 usa ponto e vírgula, códigos ERP existentes e este cabeçalho.

```
erp;ean;marca;categoria;departamento;comprador;fornecedor;prioridade;sinonimos;imagem
```

Campos vazios preservam os valores. Os EANs são aditivos, com verificação de dígito e unicidade. Prioridade de 0 a 3. Até três sinônimos separados por | ampliam as pesquisas sem dispensar os critérios de validação. Informe URL HTTPS de imagem autorizada. Um erro invalida o arquivo todo.

O serviço ofertas observa `data/ofertas/` a cada cinco minutos sem acesso à internet. Use o padrão `slug__AAAA-MM-DD__AAAA-MM-DD__referencia.ext`, com início e fim inclusivos, por exemplo `tauste-marilia__2026-12-15__2026-12-16__encarte01.pdf`. Use referência sem informação pessoal. Os formatos são PDF de até 12 páginas processadas, imagem PNG/JPG, texto UTF-8 ou XML fiscal de documento autorizado. Máximo de 16 MB por entrada. O leitor procura uma descrição e um preço por linha. No XML usa xProd e vUnCom. O valor unitário do XML pode não incluir descontos. Não use documentos pessoais. O resultado é indicativo e aparece em Promoções. A coleta oficial da unidade Tauste depende da fonte documentada em [Tauste](tauste.md).

## Alertas e continuidade

Alertas locais funcionam com o painel aberto e permissão do navegador. Para integrar um serviço externo, há um webhook HTTPS opcional. Vem desligado. Somente após autorização para o destinatário, configurar ALERTA_ATIVO=1 e ALERTA_WEBHOOK_URL no ambiente do agendador. O envio é agregado por produto, a partir das 08h, uma vez por dia, com retentativa horária em caso de falha. O receptor deve deduplicar pela chave Idempotency-Key. Nenhum canal externo é configurado por padrão.

O serviço backup salva um pg_dump diário em `~/.local/share/busca-precos/diarios` e mantém cerca de 30 dias. Uma restauração semanal em PostgreSQL temporário via socket privado confere o banco. Os arquivos continuam na mesma máquina. Não substituem cópia externa. A implantação ativa depende de Docker e do computador ligados. Para execução independente é necessário hospedar o Compose em servidor persistente, proteger os segredos e configurar cópia remota.
