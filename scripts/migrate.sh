#!/usr/bin/env bash
# Apply every migration in app/db/migrations not yet listed in schema_migrations,
# in filename order, one transaction per file (the file and its record commit
# together or not at all). Idempotent: a second run applies nothing.
# DATABASE_URL comes from the environment, or from .env at the repo root.
# MIGRATIONS_DIR overrides the directory (tests). PGOPTIONS passes through to psql,
# which is how 009 gets its owner: see scripts/migrate_owner.sh.
#
# A database that predates schema_migrations must be seeded once (see the message
# below); the runner refuses to guess which files it already has.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -z "${DATABASE_URL:-}" ] && [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi
: "${DATABASE_URL:?set DATABASE_URL (environment or .env)}"

dir=${MIGRATIONS_DIR:-app/db/migrations}
q() { psql "$DATABASE_URL" -X -q -A -t -v ON_ERROR_STOP=1 "$@"; }

q -c "CREATE TABLE IF NOT EXISTS schema_migrations (
        filename   text PRIMARY KEY,
        applied_at timestamptz NOT NULL DEFAULT now())" >/dev/null

if [ "$(q -c "SELECT count(*) FROM schema_migrations")" = 0 ]; then
  others=$(q -c "SELECT count(*) FROM information_schema.tables
                 WHERE table_schema = current_schema() AND table_name <> 'schema_migrations'")
  if [ "$others" != 0 ]; then
    cat >&2 <<MSG
Refusing to migrate: schema_migrations is empty but this database already has $others table(s),
so it predates the migration record. Seed it once with the files it already has (check the
real schema first; a wrong seed skips a migration that was never applied). For a database
that is up to date through 020:

  (cd $dir && for f in *.sql; do [ "\$f" \< 021 ] && echo "INSERT INTO schema_migrations (filename) VALUES ('\$f');"; done) | psql "\$DATABASE_URL"

(the \< 021 keeps files 001 to 020; drop or change it for a different cut-off). Then re-run
scripts/migrate.sh.
MSG
    exit 1
  fi
fi

applied=0
for f in "$dir"/*.sql; do
  name=$(basename "$f")
  esc=${name//\'/\'\'}
  if [ "$(q -c "SELECT count(*) FROM schema_migrations WHERE filename = '$esc'")" != 0 ]; then
    continue
  fi
  echo "applying $name" >&2
  if ! psql "$DATABASE_URL" -X -q -1 -v ON_ERROR_STOP=1 -f "$f" \
       -c "INSERT INTO schema_migrations (filename) VALUES ('$esc')" >/dev/null; then
    echo "migration $name failed; nothing from it was kept" >&2
    exit 1
  fi
  applied=$((applied + 1))
done
echo "migrations up to date ($applied applied)" >&2
