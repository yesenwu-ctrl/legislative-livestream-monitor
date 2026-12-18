# 任務 003：修 bridge 上限讀取，然後重跑 002b

模型：Pi 用 opencode-go/glm-5.3。
前情：002b 因 max-turns 51>50 失敗（重試仍失敗）。任務 prompt 寫 max_turns 80，但 bridge.py 實際用預設 50 截斷，文字上限未生效。

## 只做這件事
1. 修改 ~/agent-bridge/bridge.py：從任務 prompt 解析上限（max_turns / max_cost / timeout），解析不到才用預設 50/US$2/1800。任務寫 80 就用 80。
2. 自我驗證：用一個寫 max_turns 80 的測試任務確認 log 顯示 limits max_turns=80。
3. 把 002b 任務檔從 archive 移回 inbox（或依 bridge 機制重新排入），STATUS 重置待執行，讓下一輪自動撿走重跑 002b。不要在本任務內直接執行 002b 內容。
4. outbox 回報：修改內容、驗證 log 證據、002b 是否已重新排入。

## 邊界
只改 bridge.py 上限解析，不改其他邏輯；不 push main；內部判斷不進公開 repo。
