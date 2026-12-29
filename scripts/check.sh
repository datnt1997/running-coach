#!/usr/bin/env bash
# Everything CI runs, locally: the Python tests and the frontend checks.
# --quick leaves out the Python tests; .githooks/pre-push uses it, and CI runs them on the pull request.
set -euo pipefail
cd "$(dirname "$0")/.."

[ "${1:-}" = "--quick" ] || scripts/test.sh -q
python_bin=python3
[ -x .venv/bin/python ] && python_bin=.venv/bin/python
"$python_bin" scripts/check_glossary.py
(cd frontend && npm run -s check:i18n && npm run -s check:vdot && npm run -s check:availability && npm run -s check:readiness && npm run -s check:strides && npm run -s check:planweeks && npm run -s check:garmin && npm run -s check:upload && npm run -s check:weekprogress)
