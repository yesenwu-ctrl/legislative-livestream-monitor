# 015 修 bridge 五條驗收報告

## 修改本體與備份
- 修改檔案：`~/agent-bridge/bridge.py`
- 改前備份：`~/agent-bridge/bridge.py.bak-20261219-150924`（已存在；本輪重跑未再改動 bridge.py）
- 差異檔：`bridge-changes.diff`
- 單元測試：`python3 ~/agent-bridge/test_bridge.py` → 4 tests OK（`unit-tests.log`）
- 重啟：目前執行本任務的 bridge 程序（pid 75145）未中斷，避免影響正在執行的任務；bridge.py 已寫入磁碟，下一個 launchd tick 啟動的新程序即載入新版。

## 五條驗收（假任務、隔離沙盒、fake pi，無 LLM 成本）
- 執行指令：`python3 /Users/wusen/agent-bridge/worktrees/015-bridge-repair/handoff/outbox/015-bridge-repair/run_acceptance.py`
- 執行時間：2026-12-19T15:50:38.690+08:00 ～ 2026-12-19T15:50:52.964+08:00
- 總結：`ALL_PASSED=True`

| 驗收項目 | 結果 | 開始（UTC+8 毫秒） | 結束（UTC+8 毫秒） | 耗時 ms |
|---|---|---|---|---|
| 1a_approved_merge 核准的合併 main 不標失敗 | PASS | 2026-12-19T15:50:38.690+08:00 | 2026-12-19T15:50:40.751+08:00 | 2060.22 |
| 1b_unauthorized_main 未核准改 main 仍標違規 | PASS | 2026-12-19T15:50:40.751+08:00 | 2026-12-19T15:50:42.143+08:00 | 1391.874 |
| 2_failure_archive_no_rerun 失敗任務自動歸檔不重跑 | PASS | 2026-12-19T15:50:42.143+08:00 | 2026-12-19T15:50:44.577+08:00 | 2433.931 |
| 3_queue_order 佇列照檔名前綴序執行不插隊 | PASS | 2026-12-19T15:50:44.578+08:00 | 2026-12-19T15:50:48.334+08:00 | 3756.131 |
| 4_process_cleanup 任務結束自動關閉拉起的模型程序 | PASS | 2026-12-19T15:50:48.334+08:00 | 2026-12-19T15:50:50.508+08:00 | 2173.917 |
| 5_default_max_turns_80 上限沒寫/寫錯用預設 max_turns=80 跑完 | PASS | 2026-12-19T15:50:50.509+08:00 | 2026-12-19T15:50:52.964+08:00 | 2455.265 |

### 逐條證據摘要
1. **1a 核准合併 main 不標失敗**：任務檔含「邊界：使用者已核准合併進 main。」且 fake pi 實際 push 新 commit 到 main；輸出 `merge_approved=True`、`010-approved-merge 已核准合併 main：46ed3265a1→fd93c07c93（不標失敗）`，STATUS=`待評分`、`失敗原因=—`、prompt 已歸檔。
   **1b 未核准改 main 仍標違規**：任務檔含「未經使用者核准合併 main；不得改 main。」但 fake pi 偷改 main；輸出 `TASK FAILED 011-unauthorized-main: boundary violation：origin/main 被改動 ffb48cee7d→d1b4bf0651`，STATUS=`失敗`、prompt 已歸檔。
2. **失敗任務自動歸檔，不重跑**：`010-fail-task` fake pi exit 3，第一次即 `TASK FAILED ... Pi 非零退出（exit 3）`、`failed prompt archived: handoff/archive/010-fail-task.md`；僅 attempt1、無 attempt2；後續 tick 同任務呼叫次數維持 1，下一筆 `011-next-task` 正常執行一次。
3. **佇列照檔名前綴序執行**：一次排入 `003-queue-c`、`001-queue-a`、`002-queue-b`，實際執行順序 `001-queue-a → 002-queue-b → 003-queue-c`，第 4 tick 無額外執行。
4. **任務結束自動關閉拉起的模型程序**：fake pi 以 detached session 拉起 `llama-server --port 18080` 與 `ollama runner --model fake`；bridge log 顯示 `process cleanup[010-spawn-llama]: terminated 4 process(es)`，結束後子程序皆死亡，meta 記錄 cleaned PIDs；啟動前既有的 llama-server 未被誤殺。
5. **上限沒寫／寫錯用預設 max_turns=80 跑完**：無上限行任務與 `max_turns=abc` 任務皆以 `limits={'max_turns': 80, 'max_cost': 2.0, 'timeout': 3600}` 執行，完成 `turns=80`、`rc=0`、STATUS=`待評分`；`parse_limits("max_turns=0 max_cost=-1 timeout=oops")` 回傳 80／2.0／3600。

## 產物
- `acceptance.log`：完整執行 stdout（指令輸出、每條 PASS/FAIL、毫秒時間戳）
- `acceptance-results.json`：結構化結果（checks/details/bridge_log/時間戳）
- `acceptance-report.md`：逐條 check 與詳細資料
- `evidence/*-bridge.log`、`evidence/*-STATUS.md`：各條沙盒 bridge log 與 STATUS 快照
- `run_acceptance.py`：可重跑驗收腳本
- `bridge-changes.diff`：bridge.py 修改差異
- `unit-tests.log`：bridge 單元測試輸出
