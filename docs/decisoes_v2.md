# Decisões da resolução v2

## Referência operacional

A referência é o PostgreSQL usado pela interface local na porta 13000. O arquivo solicitado relatorio-final_1.md não estava no diretório docs. Foi consultado relatorio-final.md junto de relatorio-v2.md, autopsia.md e sem_preco_v2.csv.

A fotografia das 15h16 registra 653 preços vigentes em 2.214 pares. A fotografia anterior da interface contém 661. Entre elas houve 2 ganhos e 10 perdas, identificados por ERP em ganhos_perdas.csv. Os 645 registros chamados páginas pendentes representam fila na fotografia original. Paginação real exige cursor ou indicação de continuação da fonte.

## Fases 0 e 1

Os estados operacionais distinguem fila, reserva, retentativa e paginação. O painel mostra quantidade e idade dos jobs. A prioridade considera GTIN e pendências por mercado. O worker usa até oito threads e o limitador compartilhado no PostgreSQL mantém o intervalo mínimo por host.

A rodada 212 começou antes desta revisão. Seus jobs pendentes passaram pelas rodadas 216 e 217. As rodadas 218 e 219 processaram novas verificações. As rodadas 220 e 221 trataram falhas de formato e divergências de marca. A versão final limita consultas dirigidas a seis termos, limita a paginação por consulta e verifica primeiro candidatos relevantes já indexados. O histórico e os motivos da transferência permanecem registrados na rodada original. O comando continuar_rodada_v2 exige que os workers estejam parados durante a transferência.

## Fases 2 e 3

GTINs válidos de vínculos confirmados podem ser propagados com origem pelo comando propagar_gtin_v2. Conflitos de propriedade são preservados para revisão. O índice consulta GTIN antes do nome. Detalhes dos candidatos relevantes são armazenados com data e reutilizados por 24 horas.

ProductSpec e CandidateSpec registram atributos, origem e vereditos. Os dicionários de equivalências e prefixos ficam em apps/api/pricing/data. A versão da rodada inclui seus hashes. Omissões de embalagem simples e tradicional podem ser compatíveis quando os demais atributos e a identidade concordam. Medida, quantidade, variante, sabor, marca conhecida e GTIN divergente exigem veto ou revisão.

## Fase 4

O árbitro local recebe especificações e vereditos e solicita JSON restrito com temperatura zero. A resposta serve como sugestão. A confirmação exige aprovação independente das regras. O árbitro permanece desativado na produção local enquanto a precisão não tiver validação humana suficiente.

O benchmark usa os dez exemplos provisórios do prompt, com limite de 20 segundos por resposta. Erros e tempos excedidos contam como não acertos. O ambiente compartilhado estava processando a fila durante a medição. Os arquivos locais identificam Llama 3.2 1B Instruct e Qwen2.5 1.5B Instruct. Os resultados e tempos individuais estão em outputs/v2/llm_benchmark.json. A comparação não estabelece precisão em produção. A medição usa uma única sugestão por exemplo e conta ausência como rejeição.

## Fase 5

A revisão permite escolher candidatos individualmente ou selecionar primeiros candidatos por marca ou família na página. A prévia do lote exige confirmação explícita. As teclas A, R, O, S e P aceitam, rejeitam, mostram opções, solicitam confirmação de ausência e avançam. As decisões humanas registram rótulos e aliases aprovados.

O comando import_gabarito valida os achados e separa treino e teste por produto. A validação independente depende de dados humanos. A avaliação separada consulta o catálogo bruto com a descrição ERP, sem aliases, vínculos históricos ou GTINs derivados desses vínculos. Os rótulos de teste são usados apenas para avaliar o resultado. A amostra cega pode ser exportada por avaliar_gabarito_v2.py e preenchida pelo revisor.

## Fase 6

A comparação oferece níveis exato, mesma marca em outra embalagem e categoria. O nível padrão é exato. Preços de níveis diferentes não geram diferença como se fossem idênticos. FLV e produtos por kg exigem unidade explícita. Produção própria fica como ausência provável até decisão humana.

Os 57 preços vigentes do Tauste apontam para a rodada 211 e têm origem automática no registro legado. Os 57 possuem URL armazenada e nenhum possui hash de resposta. A exportação tauste_proveniencia.csv registra data, URL e rodada. Essa evidência não comprova autorização de acesso. O Tauste permanece sem feed autorizado. O sistema conserva preços vigentes que já existiam e não tenta contornar o HTTP 405. A origem automática dos registros antigos no banco não comprova autorização atual nem identifica um feed vigente. A solicitação de autorização está preparada em tauste.md. A tela e o CSV permitem registrar preço manual com autor, data e URL ou foto.

O Confiança usa o sitemap e detalhes públicos permitidos. Buscas proibidas e parâmetros Nrpp ficam fora desse fluxo. Os conectores validam domínios e pausam diante de bloqueios.

## Fase 7

Vínculos confirmados e preços atuais são preservados diante de mudança de regra. Divergências são registradas para revalidação. Evidência de mudança real do item ou indisponibilidade pode retirar um preço da comparação, com registro da causa. O relatório por ERP distingue ganhos e perdas.

A fotografia atual e as pendências estão em medicoes_v2.md. Não há gabarito humano independente completo disponível para medir recall, precisão automática ou taxa de falsos positivos.
