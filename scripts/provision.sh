#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Prefer the repository virtualenv when it exists and has dependencies.
if [[ -x "$SCRIPT_DIR/.venv/bin/python" ]] && "$SCRIPT_DIR/.venv/bin/python" -c "import dotenv" >/dev/null 2>&1; then
    PYTHON="$SCRIPT_DIR/.venv/bin/python"
elif python3 -c "import dotenv" >/dev/null 2>&1; then
    PYTHON="python3"
elif [[ -x "$SCRIPT_DIR/.venv/bin/python" ]]; then
    PYTHON="$SCRIPT_DIR/.venv/bin/python"
else
    PYTHON="python3"
fi

# Warn if optional dependencies are missing (offline commands still work).
if ! "$PYTHON" -c "import dotenv" >/dev/null 2>&1; then
    echo "Warning: Python dependencies not installed; some commands may fail." >&2
    echo "Install them with: cd $SCRIPT_DIR && python3 -m pip install -r seed-requirements.txt" >&2
fi

# Make the scripts directory importable without changing the caller's cwd.
export PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}"

exec "$PYTHON" -m provision "$@"
