#!/bin/sh
set -eu
umask 077
while true; do
  target="/backups/busca-$(date -u +%F).dump"
  if [ ! -s "$target" ]; then
    pg_dump -Fc -f "$target.part"
    pg_restore -l "$target.part" >/dev/null
    mv "$target.part" "$target"
    echo "Backup verificado: $target"
    find /backups -type f -name 'busca-????-??-??.dump' -mtime +30 -delete
  fi
  marker="/backups/verified-$(date -u +%G-%V)"
  if [ ! -f "$marker" ]; then
    (
      unset PGPASSWORD
      dir=$(mktemp -d)
      chown postgres "$dir"
      export PGHOST="$dir" PGDATABASE=postgres PGUSER=postgres
      trap 'gosu postgres pg_ctl -D "$dir/check" -m fast stop >/dev/null 2>&1 || true; rm -rf "$dir"' EXIT
      gosu postgres initdb -A trust -D "$dir/check" >/dev/null
      gosu postgres pg_ctl -D "$dir/check" -o "-c listen_addresses= -k $dir" -w start >/dev/null
      pg_restore --exit-on-error --no-owner --no-acl -d postgres "$target"
      psql -v ON_ERROR_STOP=1 -Atc 'SELECT count(*) FROM pricing_masterproduct' > "$marker.tmp"
      mv "$marker.tmp" "$marker"
      echo "Restauração semanal verificada em instância isolada"
    )
  fi
  sleep 1800
done
