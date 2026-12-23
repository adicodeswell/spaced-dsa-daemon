#!/usr/bin/env bash
set -e
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required. Install Python 3.10+ and re-run ./install.sh"
  exit 1
fi
exec python3 "$SCRIPT_DIR/install.py"
