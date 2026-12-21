#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if command -v python3 >/dev/null 2>&1; then
  PY_BIN="python3"
elif command -v python >/dev/null 2>&1; then
  PY_BIN="python"
else
  echo "ERROR: Python 3.9+ not found. Please install Python 3.9 or newer." >&2
  exit 2
fi

"$PY_BIN" -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" || {
  echo "ERROR: Python 3.9+ is required." >&2
  exit 2
}

if [ ! -d ".venv" ]; then
  "$PY_BIN" -m venv .venv
fi

".venv/bin/python" -m pip install --upgrade pip >/dev/null
".venv/bin/python" -m pip install -r requirements.txt
".venv/bin/python" scripts/check_env.py

echo "Setup complete. Run: .venv/bin/python scripts/check_env.py"
