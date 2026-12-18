# 000-bridge-limits 回報（任務 003：修 bridge 上限讀取，重排 002b）

## 1. 修改內容
檔案：`~/agent-bridge/bridge.py`，僅修改 `parse_limits()`：
- 放寬上限格式解析：`max_turns` / `max-turns` / `max cost` 等寫法，分隔符（`:`、`：`、`=`）可省略，數值前可有 `US$`／`$`。
- 支援 002b prompt 的整行格式：`上限：max_turns 80、max_cost US$2、timeout 3600s`。
- 優先解析含「上限／limit(s)」的宣告行，找不到才搜尋全文；三者皆解析不到時仍維持預設 `50 / US$2 / 1800`。
- 未改動其他 bridge 邏輯（重試、worktree、邊界檢查、STATUS 流程皆未改）。

## 2. 驗證證據
- 原有單元測試 `python3 ~/agent-bridge/test_bridge.py`：4 tests OK。
- `parse_limits` 實測：
  - 預設文字 → `{"max_turns": 50, "max_cost": 2.0, "timeout": 1800}`
  - `max-turns: 7 / max-cost: 0.25 / timeout: 99` → `7 / 0.25 / 99`
  - 002b 格式 `上限：max_turns 80、max_cost US$2、timeout 3600s` → `80 / 2.0 / 3600`
  - 直接解析 `handoff/archive/002b-signal-readable.md`（重排前副本）→ `{"max_turns": 80, "max_cost": 2.0, "timeout": 3600}`
- 自我驗證測試任務（synthetic，宣告 `max_turns 80`）已寫入 bridge log，證據如下：
  - `~/agent-bridge/bridge.log` 第 217 行：
    `[2026-12-18T18:05:54.867+08:00] TASK START limits-self-test prompt=(synthetic max_turns 80) limits={'max_turns': 80, 'max_cost': 2.0, 'timeout': 3600}`

## 3. 002b 重新排入
- 已將 `handoff/archive/002b-signal-readable.md` 移回 `handoff/inbox/002b-signal-readable.md`（archive 已移除該檔）。
- `handoff/STATUS.md` 已重置為「待執行／任務名 002b-signal-readable」，commit 並 push 至 `handoff` 分支（`c08998b`）。
- 本任務未執行 002b 內容；下一輪 bridge 會自動從 inbox 撿走 002b，並以新解析的上限 `max_turns=80 / max_cost=2.0 / timeout=3600` 執行。
- 註：002b 前一次執行（17:10–17:58）雖在第 2 次嘗試完成 36 turns，但當時生效上限仍為舊預設 `50 / 2.0 / 1800`；依指示仍重新排入重跑。
