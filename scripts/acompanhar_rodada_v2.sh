set -eu
for attempt in $(seq 1 30); do
  pending="$(docker compose exec -T api python manage.py shell -v 0 -c 'from pricing.models import CollectionJob; print(CollectionJob.objects.filter(run_id__in=[218,219,220,221], status__in=["na_fila","reservado","retentar"]).count())')"
  printf '%s,%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$pending" >> outputs/v2/andamento_rodadas.csv
  if [ "$pending" = "0" ]; then
    break
  fi
  sleep 30
done
docker compose exec -T api python manage.py relatorio_resolucao --run 212 --include-run 219 --include-run 220 --include-run 221 > outputs/v2/resolucao_atual.csv
docker compose exec -T api python manage.py shell -v 0 < scripts/reavaliar_perdas_v2.py > outputs/v2/perdas_reprocessadas.jsonl
docker compose exec -T api python manage.py shell -v 0 < scripts/avaliar_gabarito_v2.py > outputs/v2/gabarito_metricas.json
python3 scripts/relatar_perdas_v2.py
python3 scripts/medir_resolucao_v2.py
