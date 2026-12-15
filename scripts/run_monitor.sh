#!/usr/bin/env bash
# 執行監測（範例）：./scripts/run_monitor.sh <音檔或YouTube> [其他參數...]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PY:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || PY="$(command -v python3)"
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
cd "$ROOT"
src="$1"; shift || true
case "$src" in
  http*) exec "$PY" -m monitor --url "$src" "$@" ;;
  *)     exec "$PY" -m monitor --file "$src" "$@" ;;
esac
