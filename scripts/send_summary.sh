#!/usr/bin/env bash
# 產生第 2 階段會議摘要（本機 md/pdf），之後可再接 Google Drive
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PY:-$ROOT/.venv/bin/python}"
DB="${1:?用法: send_summary.sh <db> <session> <meeting> <video-url> <date> <out-dir>}"
SESSION="${2:-1}"; MEETING="${3:?meeting}"; VIDEO="${4:-}"; DATE="${5:-}"; OUT="${6:-$ROOT/outputs/summary}"
cd "$ROOT"
exec "$PY" -m monitor.summary_doc --db "$DB" --session "$SESSION" \
  --meeting "$MEETING" --video-url "$VIDEO" --date "$DATE" --out-dir "$OUT"
