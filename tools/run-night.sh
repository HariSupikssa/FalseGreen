#!/bin/sh
# Start (or resume) the night crew. Safe to kill at any moment and run again with the same run id.
# Usage: tools/run-night.sh <run-id> [source files, comma separated]   (secrets come from ./.env)
set -e
cd "$(dirname "$0")/.."
npm --prefix omega run build
set -a; . ./.env; set +a
export FG_RUN_ID="${1:?usage: run-night.sh <run-id> [sources]}"
export FG_TARGET_REPO="${FG_TARGET_REPO:-$HOME/targets/humanize}"
export FG_TARGET_SOURCES="${2:-${FG_TARGET_SOURCES:-src/humanize/number.py,src/humanize/time.py,src/humanize/filesize.py,src/humanize/lists.py}}"
export FG_ALLOW_IMPORTS="${FG_ALLOW_IMPORTS:-humanize,datetime,freezegun}"
export FG_PYTEST_ADDOPTS="${FG_PYTEST_ADDOPTS:---benchmark-disable}"
export FG_ROOT="$(pwd)" FG_BIN="${FG_BIN:-$HOME/fgvenv/bin/falsegreen}"
export TIRION_BIN="${TIRION_BIN:-$HOME/.local/bin/tirion}"
exec node --dns-result-order=ipv4first omega/dist/main.js night
