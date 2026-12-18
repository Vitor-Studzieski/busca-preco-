#!/bin/sh
set -eu

if [ "${RUN_MIGRATIONS:-false}" = "true" ]; then
  python manage.py migrate --noinput
fi

if [ "${RUN_SEED_DATA:-false}" = "true" ]; then
  python manage.py seed_markets
  python manage.py import_product_list
fi

if [ "$#" -eq 1 ] && [ "$1" = "serve" ]; then
  exec gunicorn project.wsgi:application \
    --bind "0.0.0.0:${PORT:-8000}" \
    --workers "${WEB_CONCURRENCY:-3}" \
    --access-logfile - \
    --error-logfile -
fi

exec "$@"
