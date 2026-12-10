#!/usr/bin/env bash
# Apply every migration in app/db/migrations not yet listed in schema_migrations,
# in filename order, one transaction per file (the file and its record commit
# together or not at all). Idempotent: a second run applies nothing.
# DATABASE_URL comes from the environment, or from .env at the repo root.
# MIGRATIONS_DIR overrides the directory (tests). PGOPTIONS passes through to psql,
# which is how 009 gets its owner: see scripts/migrate_owner.sh.
#
# Limits: each file runs inside the runner's own transaction (psql -1), so a file must
# not contain BEGIN/COMMIT/START TRANSACTION statements or CREATE INDEX CONCURRENTLY
# (the runner refuses such a file before applying anything). Concurrent runs are
# serialized by a session advisory lock held by a background psql for the whole run.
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

# Session advisory lock: a psql kept open on a fifo holds it until this script exits.
lockdir=$(mktemp -d)
lockpid=
cleanup() {
  exec 9>&- 2>/dev/null || true
  if [ -n "$lockpid" ]; then kill "$lockpid" 2>/dev/null || true; fi
  rm -rf "$lockdir"
}
trap cleanup EXIT
mkfifo "$lockdir/in"
psql "$DATABASE_URL" -X -q -A -t -v ON_ERROR_STOP=1 <"$lockdir/in" >"$lockdir/out" 2>"$lockdir/err" &
lockpid=$!
exec 9>"$lockdir/in"
printf '%s\n' 'SELECT pg_advisory_lock(727001);' '\echo locked' >&9
until grep -q '^locked$' "$lockdir/out" 2>/dev/null; do
  if ! kill -0 "$lockpid" 2>/dev/null; then
    cat "$lockdir/err" >&2
    echo "could not take the migration lock" >&2
    exit 1
  fi
  sleep 0.1
done

shopt -s nullglob
files=("$dir"/*.sql)

# Refuse files the per-file transaction cannot honor, before applying anything.
for f in ${files[@]+"${files[@]}"}; do
  if grep -qiE '^[[:space:]]*(begin|commit|start[[:space:]]+transaction)[[:space:]]*;|concurrently' "$f"; then
    echo "migration $(basename "$f") has its own BEGIN/COMMIT or CONCURRENTLY; the runner wraps each file in one transaction, so remove it" >&2
    exit 1
  fi
done

q -c "CREATE TABLE IF NOT EXISTS schema_migrations (
        filename   text PRIMARY KEY,
        applied_at timestamptz NOT NULL DEFAULT now())" >/dev/null

if [ "$(q -c "SELECT count(*) FROM schema_migrations")" = 0 ]; then
  others=$(q -c "SELECT count(*) FROM information_schema.tables
                 WHERE table_schema = current_schema() AND table_name <> 'schema_migrations'")
  if [ "$others" != 0 ]; then
    {
      cat <<MSG
Refusing to migrate: schema_migrations is empty but this database already has $others table(s),
so it predates the migration record. Seed it once with exactly the files it already has (check
the real schema first; a wrong seed skips a migration that was never applied). The command
below seeds every file now in the migrations directory '$dir'; delete the lines for files
the database lacks:

MSG
      echo "psql \"\$DATABASE_URL\" <<'SQL'"
      for f in ${files[@]+"${files[@]}"}; do
        n=$(basename "$f")
        echo "INSERT INTO schema_migrations (filename) VALUES ('${n//\'/\'\'}');"
      done
      echo "SQL"
      echo
      echo "Then re-run scripts/migrate.sh."
    } >&2
    exit 1
  fi
fi

applied=0
for f in ${files[@]+"${files[@]}"}; do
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
