#!/usr/bin/env bash
# Run scripts/migrate.sh with the owner for migration 009 (Runner ownership) taken from
# the first entry of ALLOWED_EMAILS, so the backfill owner cannot drift from the allowlist.
# 009 is applied only if schema_migrations does not list it yet; every other pending
# migration is applied too, in order. DATABASE_URL and ALLOWED_EMAILS come from the
# environment, or from .env at the repo root.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

: "${DATABASE_URL:?set DATABASE_URL (environment or .env)}"
: "${ALLOWED_EMAILS:?set ALLOWED_EMAILS (the first entry becomes the owner of existing data)}"

owner=$(printf '%s' "${ALLOWED_EMAILS%%,*}" | tr '[:upper:]' '[:lower:]' | xargs)
[ -n "$owner" ] || { echo "ALLOWED_EMAILS has no first entry" >&2; exit 1; }
echo "Migrating; existing data will be owned by: $owner" >&2

PGOPTIONS="-c app.owner_email=$owner" exec scripts/migrate.sh
