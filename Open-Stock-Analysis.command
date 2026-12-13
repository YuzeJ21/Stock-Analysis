#!/bin/bash
set -euo pipefail

launcher_dir="$(cd "$(dirname "$0")" && pwd -P)"
checkout="$launcher_dir"
if [[ ! -f "$checkout/scripts/launch_personal_dashboard.py" ]]; then
  checkout="$launcher_dir/stock-analysis-personal"
fi
if [[ ! -f "$checkout/scripts/launch_personal_dashboard.py" ]]; then
  echo "Stock Analysis checkout is missing at $checkout." >&2
  exit 1
fi

python_bin="$checkout/.venv/bin/python"
if [[ ! -x "$python_bin" ]]; then
  python_bin=/Library/Frameworks/Python.framework/Versions/3.12/bin/python3
fi
if [[ ! -x "$python_bin" ]]; then
  python_bin="$(command -v python3 || true)"
fi
if [[ -z "$python_bin" ]]; then
  echo "Stock Analysis needs Python 3.10 or later. Install Python and the checkout's requirements first." >&2
  exit 1
fi

cd "$checkout"
for argument in "$@"; do
  case "$argument" in
    --foreground|--detached) exec "$python_bin" -B scripts/launch_personal_dashboard.py "$@" ;;
  esac
done
exec "$python_bin" -B scripts/launch_personal_dashboard.py --foreground "$@"
