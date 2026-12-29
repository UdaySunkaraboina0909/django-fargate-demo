#!/bin/sh
# Runs before the web server. Migrations are applied here when RUN_MIGRATIONS=1.
# With more than one task starting at once, run migrations as a one-off task
# instead (see README, "Migrations") and leave RUN_MIGRATIONS unset.
set -e
if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
  python manage.py migrate --noinput
fi
exec "$@"
