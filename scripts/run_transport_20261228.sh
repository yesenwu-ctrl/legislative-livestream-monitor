#!/bin/zsh
set -e
ROOT="/Users/wusen/agent-bridge/worktrees/20261218-plenary"
PY="/Users/wusen/Desktop/立法院直播專案/.venv/bin/python"
OUT="$ROOT/outputs/20261228-交通"
mkdir -p "$OUT" "$ROOT/data"
VIDEO=$(cat /tmp/yt_transport_$(date +%Y%m%d).txt)
cd "$ROOT"
exec env PYTHONPATH="$ROOT" "$PY" -u -m monitor \
  --url "https://www.youtube.com/watch?v=huoEvUMgULU" \
  --screen-video "$VIDEO" \
  --screen-offset 0 \
  --meeting-type budget \
  --budget-config "$ROOT/budget-mode.yaml" \
  --budget-out-dir "$OUT" \
  --committee "交通委員會" \
  --line-meeting "交通委員會 115/12/28 預算審查（數位產業署）" \
  --db "$ROOT/data/20261228-交通.db" \
  --gchat \
  --screen-interval 3 \
  --followup-seconds 120
