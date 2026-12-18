# Linha de base

Leitura do SQLite local em 17/12/2026. Há 369 produtos e uma lista. Preço vigente considera a janela configurada de 24 horas e CurrentPrice. Os números variam com o tempo.

| Unidade | Vínculos confirmados | Preços vigentes | Cobertura | Candidatos não descartados |
|---|---:|---:|---:|---:|
| Pompéia L02 | 261 | 261 | 70,7% | 21153 |
| Líder Pompéia | 53 | 53 | 14,4% | 5816 |
| Líder Herculândia | 0 | 0 | 0% | 0 |
| Tauste Marília | 0 | 0 | 0% | 0 |
| Confiança Marília | 0 | 0 | 0% | 0 |
| Atacadão Marília | 0 | 0 | 0% | 0 |

Os números ilustrativos do prompt divergem do banco disponível. Confiança e Atacadão estão com verified=false, enquanto o seed declara true. O seed usa update_or_create e só corrige registros quando executado. Não há evidência local suficiente para identificar quando ou por quem o estado foi alterado.

A tela contava células sem preço atual e com candidate_count maior que zero. A contagem representava candidatos recentes reais, inclusive candidatos rejeitados pelas regras de identidade. A distinção omitia ambiguidades e falhas. Havia fluxos independentes e a seleção do Tauste dependia de BUSCA_PLAYWRIGHT.

A suíte inicial executou 47 testes com sucesso em SQLite. A configuração PostgreSQL e os serviços externos ainda exigem validação separada.
