#!/usr/bin/env bash
# Run MediProof on your laptop: http://localhost:8080 (field app) and /console
set -euo pipefail
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
pip install -q -r requirements-dev.txt
[ -f .env ] && set -a && source .env && set +a
python -m pytest -q
exec uvicorn app.main:app --reload --port 8080
