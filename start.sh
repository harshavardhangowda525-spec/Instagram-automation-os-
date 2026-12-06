#!/usr/bin/env bash
# Infinity Content OS - one-command start on macOS / Linux:  ./start.sh
set -e
cd "$(dirname "$0")"
command -v python3 >/dev/null || { echo "Python 3.10+ is required."; exit 1; }
command -v ffmpeg >/dev/null || { echo "FFmpeg is required (macOS: brew install ffmpeg · Ubuntu: sudo apt install ffmpeg)."; exit 1; }
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
python -m pip install --disable-pip-version-check -q -r backend/requirements.txt
[ -f .env ] || cp .env.example .env
python scripts/hardware_report.py
( sleep 2; (command -v open >/dev/null && open http://127.0.0.1:8420) || (command -v xdg-open >/dev/null && xdg-open http://127.0.0.1:8420) || true ) &
exec python -m backend.app
