set -eu
mkdir -p outputs/coleta_223
while :; do
  pending=$(docker compose exec -T api python manage.py shell -v 0 -c 'from pricing.models import CatalogSyncRun; print(CatalogSyncRun.objects.filter(pk__in=[2,3,4,5,6,7], status__in=["na_fila","executando","dividida"]).count())')
  if [ "$pending" = "0" ]; then
    break
  fi
  sleep 60
done
docker compose exec -T api python manage.py process_market_sequentially --list-id 1 --cached-only --concurrency 4 > outputs/coleta_223/reavaliacao.log 2>&1
docker compose exec -T api python manage.py relatorio_resolucao --run 223 > outputs/coleta_223/matriz_final.csv
date -u > outputs/coleta_223/concluido_em.txt
