#!/bin/sh
# Launcher: run the Python installer from this checkout.
#   ./ugi.sh install --config ugi.toml --dry-run
here="$(cd "$(dirname "$0")" && pwd)"
PYTHONPATH="$here${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m ugi "$@"
