#!/usr/bin/env bash
# 備份：程式 + 文件 + 金名單 + 小體積資料（不含音檔與輸出圖檔）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${1:-$HOME/Backups/lvproj}"
STAMP="$(date +%Y%m%d-%H%M)"
mkdir -p "$DEST"
tar -czf "$DEST/lvproj-$STAMP.tar.gz" \
  -C "$ROOT" monitor tests docs scripts \
  README.md requirements.txt keywords.yaml legislators.yaml .env.example 2>/dev/null || true
# 資料庫另存（可選，含逐字稿內容）
tar -czf "$DEST/lvproj-data-$STAMP.tar.gz" -C "$ROOT" data/db data/transcripts 2>/dev/null || true
# 只保留最近 10 份
ls -1t "$DEST"/lvproj-*.tar.gz 2>/dev/null | tail -n +11 | xargs -r rm -f
echo "備份完成：$DEST/lvproj-$STAMP.tar.gz"
