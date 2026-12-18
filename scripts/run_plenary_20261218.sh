#!/bin/zsh
# 2026-12-18 院會總質詢正式測試（只推 Google Chat、不設過濾、階段提示、摘錄 GLM-5.3）
set -e
ROOT="/Users/wusen/agent-bridge/worktrees/20261218-plenary"
PY="/Users/wusen/Desktop/立法院直播專案/.venv/bin/python"
OUT="$ROOT/outputs/plenary-20261218"
mkdir -p "$OUT" "$ROOT/data"
if [ -f /tmp/yt_video_m3u8.txt ]; then VIDEO=$(cat /tmp/yt_video_m3u8.txt); else VIDEO=""; fi
cd "$ROOT"
exec env PYTHONPATH="$ROOT" "$PY" -m monitor \
  --url "https://www.youtube.com/watch?v=6Ybha3lFq2E" \
  --screen-video "$VIDEO" \
  --meeting-type plenary \
  --line-meeting "院會 115/12/18 施政報告繼續質詢" \
  --committee "院會" \
  --db "$ROOT/data/plenary-20261218.db" \
  --plenary-out-dir "$OUT" \
  --meeting-type plenary \
  --initial-stage recess \
  --no-filter \
  --gchat \
  --screen-interval 3 \
  --followup-seconds 0 \
  --plenary-heartbeat 60
