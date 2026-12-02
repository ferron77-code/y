#!/usr/bin/env bash
# Scheduled refresh: re-checks every stored supplier in every enabled query set
# and adds a few newly found ones. Point cron / launchd at this file.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/logs
source .venv/bin/activate
python -m supplier_intel refresh --all >> "data/logs/refresh-$(date +%Y-%m).log" 2>&1
