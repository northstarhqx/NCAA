#!/usr/bin/env bash
# One-command local run: build today's board and open it.
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -m venv .venv 2>/dev/null || true
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q -r requirements.txt

python scripts/selftest.py
python -m engine.run --sims "${SIMS:-8000}" "$@"

echo
echo "Board rebuilt. Open one of:"
echo "  web/preview.html   (single file, works offline)"
echo "  web/index.html     (needs web/data.js next to it)"
command -v xdg-open >/dev/null && xdg-open web/preview.html 2>/dev/null || true
command -v open >/dev/null && open web/preview.html 2>/dev/null || true
