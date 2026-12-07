#!/usr/bin/env sh
# One command: pull a receipt bundle from the public endpoint and run rb-verify on it here.
#   scripts/verify_public.sh [--url <mcp url>] [--incident <id>] [--out <folder>]
# Needs Python 3.12+ with `pip install mcp`, and rb-verify (`pip install ./verify`). See verify_public.py.
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
python="${PYTHON:-python3}"
if [ -x "$here/../.venv/bin/python" ]; then python="$here/../.venv/bin/python"; fi
exec "$python" "$here/verify_public.py" "$@"
