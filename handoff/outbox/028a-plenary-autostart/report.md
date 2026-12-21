# 028a 院會自動啟動 最終報告

- 報告產生時間：2026-12-21T14:54:04.486+08:00
- 任務：只保 2026-12-22 院會監聽自動啟動（不重做 028 其他項目）
- 基準版本核對：目前 worktree `HEAD=79a6868c25ca6c434d600b3728bb507cee69a25e`、`main=79a6868c25...`，與指定基準 `79a6868c25` 相符。未改 main、未 push、未碰憑證（Google Chat webhook 仍只從 Keychain 讀取，報告不含金鑰）。

## 一、盤點結果

### 正式入口與實際版本

- **正式入口（明天自動啟動實際會跑的）**：
  `/Users/wusen/agent-bridge/worktrees/028-plenary-automation-20261222/scripts/plenary_auto_20261222.sh`
  → `/Users/wusen/Desktop/立法院直播專案/.venv/bin/python -m monitor.plenary_runner start`
- 正式設定檔：`/Users/wusen/agent-bridge/worktrees/028-plenary-automation-20261222/plenary-mode.yaml`（院會總質詢、恢復過濾、只推 Google Chat、`line_channel_enabled: false`）
- 失敗檢查入口：`/Users/wusen/agent-bridge/worktrees/028-plenary-automation-20261222/scripts/plenary_watchdog_20261222.sh` → `monitor.plenary_runner watchdog`
- 執行 Python：`/Users/wusen/Desktop/立法院直播專案/.venv/bin/python`（Python 3.12.13，存在且可執行）
- 入口 script `bash -n` OK；`monitor/plenary_runner.py` `py_compile` OK。
- **main 實際版本**：`79a6868c25ca6c434d600b3728bb507cee69a25e`（origin/main 同值）；028 worktree HEAD 也是 `79a6868`，符合基準。

### 028 半成品：用了什麼

1. **直接沿用 028 worktree 的既有院會程式與腳本**（不重做、不新建系統）：
   - `/Users/wusen/agent-bridge/worktrees/028-plenary-automation-20261222`
   - branch `handoff-task/028-plenary-automation-20261222`，HEAD `79a6868`，含 028 未 commit 的院會模式實作（`monitor/plenary*.py`、`plenary-mode.yaml`、`scripts/plenary_auto_20261222.sh`、`scripts/plenary_watchdog_20261222.sh`、launchd plists 等）。
2. **直接沿用 028 已安裝且已載入的兩個正式 LaunchAgent**（未改內容，hash 與 repo 內 plists 相同）：
   - `~/Library/LaunchAgents/com.wusen.plenary-028-start.plist`
   - `~/Library/LaunchAgents/com.wusen.plenary-028-watchdog.plist`
3. **沿用 028 的預檢假觸發模式** `PLENARY_PRECHECK_TRIGGER=1`（走同一支正式入口腳本，但只在測試模式寫心跳／送測試啟動訊息，不會真的連直播）。
   - 為符合本任務「Google Chat 收到標明『測試』的啟動訊息」，只在 028 worktree 的 `monitor/plenary_runner.py` 將 precheck 專用標籤由 `預檢假觸發；正式啟動 12/22 08:15` 改為 `測試：預檢假觸發；正式啟動 12/22 08:15`（僅影響 `--precheck-trigger`，不影響正式啟動訊息；未 commit）。
4. **沿用 028 的正式排程設定**：08:15 拉起監聽、08:40 watchdog；不需重新設計。

### 028 半成品：沒用／沒做

- 不重做 028 的裁切 OCR 重驗、12/18 回放對帳、階段狀態機修法、卡面修復 027、摘錄鏈測試等；028 outbox 既有證據保留不動。
- 沒有跑正式 production 監聽（現在非會議時間；避免連直播／拉重模型／碰 LINE）；只驗自動啟動入口、心跳、Google Chat 測試啟動訊息與失敗機制。
- 沒有新增／修改 LINE 設定、沒有推 LINE、沒有動 Keychain 憑證、沒有改 main、沒有 force push。

## 二、假觸發實測證據（launchd 近時間觸發）

測試方式：建立**一次性** LaunchAgent `com.wusen.plenary-028a-test`（`StartCalendarInterval` 設 2026-12-21 14:52，直接呼叫正式入口 `scripts/plenary_auto_20261222.sh`，環境設 `PLENARY_PRECHECK_TRIGGER=1`），由 launchd 自己觸發，不是 agent 輪詢；測試後立即 bootout 並刪除臨時 plist。

| 項目 | 時間（Asia/Taipei，含毫秒） | 證據 |
|---|---|---|
| launchd 排定觸發 | 2026-12-21T14:52:00.000+08:00 | 臨時 plist StartCalendarInterval 14:52；`launchd-test-print.txt` 顯示 `runs = 1`、`last exit code = 0` |
| runner 程序首次觀測 | 2026-12-21T14:52:05.297+08:00 | `process_events.jsonl`：PID 57186，`monitor.plenary_runner start --precheck-trigger` |
| 監聽 child 首次觀測 | 2026-12-21T14:52:10.714+08:00 | `process_events.jsonl`：PID 57237，`fake-monitor ... --startup-note 測試：預檢假觸發... --gchat` |
| 心跳 log 更新 | 2026-12-21T14:52:10.794+08:00 | `run-out/heartbeat.log` 第一行；距排定觸發 10.794 秒（< 1 分鐘）；`delay_ms=576` |
| Google Chat 啟動訊息牆鐘 | 2026-12-21T14:52:11.258+08:00 | `run-out/auto_start_result.json` 的 `startup_message` 內「牆鐘 14:52:11.258」 |
| Google Chat webhook 成功確認 | 2026-12-21T14:52:12.104+08:00 | `logs/precheck-auto.log`：`startup heartbeat ok ... gchat_ok=True err=—` |
| runner 完成 | 2026-12-21T14:52:13.883+08:00 | `auto_start_result.json` `finished_at`；fake child rc=0 |
| 測試 LaunchAgent 卸載 | 2026-12-21T14:52:14.127–14:52:14.798+08:00 | `cleanup-check.json`：`bootout_rc=0`、`plist_exists_after=false`、`leftover_processes=[]` |

實際送出的 Google Chat 啟動訊息（含「測試」）：

> 【監聽已啟動】院會監聽已啟動（偵測依據：腳本啟動＋心跳時間 2026-12-21T14:52:10.794+08:00）｜牆鐘 14:52:11.258｜模式 院會總質詢｜心跳延遲 576ms（測試：預檢假觸發；正式啟動 12/22 08:15）

- 心跳 `run-out/heartbeat.log` 另於 14:52:13.799、14:52:13.800 更新（測試 child 收尾）。
- 測試後核對：臨時 plist 已不存在、`launchctl print` 已無此 service、`ps` 無任何 `plenary_runner`／`plenary_auto_20261222`／`fake-monitor`／`monitor.plenary` 殘留程序；正式兩個 LaunchAgent 仍載入、未更動、`runs=0 state=not running` 等待 12/22。
- 證據檔：`handoff/outbox/028a-plenary-autostart/fake-trigger/`（`fake-trigger-summary.json`、`process_events.jsonl`、`run-out/auto_start_result.json`、`run-out/heartbeat.log`、`logs/precheck-auto.log`、`launchd-test-print.txt`、`actions-fake-trigger.csv`、`cleanup-check.json`、`official-launchd-verify.txt`）。

## 三、正式排程內容與明天啟動時間

正式排程存在且已載入（Asia/Taipei 系統時區 `/var/db/timezone/zoneinfo/Asia/Taipei`）：

1. **啟動**：`com.wusen.plenary-028-start`
   - 檔案：`/Users/wusen/Library/LaunchAgents/com.wusen.plenary-028-start.plist`（與 028 worktree `scripts/launchd/` 同 hash `222716a6...`，`plutil -lint` OK）
   - `ProgramArguments`：`/bin/bash /Users/wusen/agent-bridge/worktrees/028-plenary-automation-20261222/scripts/plenary_auto_20261222.sh`
   - `WorkingDirectory`：`/Users/wusen/agent-bridge/worktrees/028-plenary-automation-20261222`
   - `StartCalendarInterval`：`Month=12, Day=22, Hour=8, Minute=15` → **2026-12-22 08:15:00 Asia/Taipei**（早於 08:20）
   - `RunAtLoad=false`；log 導向 `/Users/wusen/agent-bridge/logs/plenary-20261222/launchd-start.{out,err}.log`
2. **失敗 watchdog**：`com.wusen.plenary-028-watchdog`
   - 檔案：`/Users/wusen/Library/LaunchAgents/com.wusen.plenary-028-watchdog.plist`（同 hash `1c232ce8...`，`plutil -lint` OK）
   - `ProgramArguments`：`/bin/bash /Users/wusen/agent-bridge/worktrees/028-plenary-automation-20261222/scripts/plenary_watchdog_20261222.sh`
   - `StartCalendarInterval`：`Month=12, Day=22, Hour=8, Minute=40` → **2026-12-22 08:40:00 Asia/Taipei**
   - `RunAtLoad=false`
   - 08:40 若 `outputs/plenary-20261222/heartbeat.log` 不存在或超過 120 秒，會把 `/Users/wusen/agent-bridge/control/handoff/STATUS.md` 標為 `狀態: 異常` 並送 Google Chat 異常通知。
3. 目前 `launchctl print` 顯示兩個正式 job 都已載入、`state = not running`、`runs = 0`，等排程時間到。

### 失敗路徑核對

以正式 `plenary_watchdog_20261222.sh` 對隔離空目錄／隔離 STATUS 實測（`--gchat-dry-run` 避免誤發正式異常）：

- 執行：2026-12-21T14:52:45.312+08:00 → 2026-12-21T14:52:45.587+08:00，rc=1（未見心跳，預期不健康）。
- 結果：隔離 `STATUS.md` 被寫為 `狀態: 異常`、`失敗原因: 08:40 未啟動成功：無 heartbeat.log（門檻 120s）`，`watchdog_result.json` 有 `status_updated: 異常`、`gchat_ok: true`（dry-run），無 traceback。
- 證據：`handoff/outbox/028a-plenary-autostart/failure-check/`；028 先前亦有 `handoff/outbox/028-plenary-automation-20261222/precheck-failure/STATUS.md`。
- 明天 08:40 正式 watchdog 會用真 webhook；本次未等到明天，故「明天 08:40 實際觸發」屬未實測項，但排程與失敗邏輯已存在並隔離驗證。

## 四、手動啟動指令（自動啟動若失敗，明天可直接貼上的完整一行）

```bash
/bin/bash /Users/wusen/agent-bridge/worktrees/028-plenary-automation-20261222/scripts/plenary_auto_20261222.sh
```

（此指令即正式啟動路徑：會用預設的 `outputs/plenary-20261222`、`/Users/wusen/agent-bridge/control/handoff/STATUS.md`、`data/plenary-20261222.db`，只推 Google Chat、不推 LINE；在前景執行，直到散會自動收尾。）

## 五、動作時間（含毫秒；詳見 `actions.csv`）

| 動作 | 開始（+08:00） | 結束（+08:00） | 說明 |
|---|---|---|---|
| 任務開始 | 2026-12-21T14:49:26.045 | 2026-12-21T14:49:26.045 | 由 bridge 啟動（STATUS／launchd.out） |
| 盤點 028 半成品與版本 | 2026-12-21T14:49:26.045 | 2026-12-21T14:50:39.000（概略） | 讀取 worktree／分支／入口／plist／028 outbox；首個唯讀命令回傳秒級 14:49:32，毫秒未由 macOS `date %N` 捕獲（見「無法驗證項」） |
| 寫 outbox 草稿／標籤加「測試」 | 2026-12-21T14:50:39.059 | 2026-12-21T14:50:44.854 | 草稿完成於 14:50:44.837；runner precheck 標籤 edit 完成於 14:50:44.854 |
| 撰寫假觸發測試腳本 | 2026-12-21T14:51:27.298 | 2026-12-21T14:51:27.356 | `/tmp/run_fake_trigger_028a.py` |
| 建立臨時測試 LaunchAgent | 2026-12-21T14:51:30.104 | 2026-12-21T14:51:30.115 | plist 寫入＋`plutil -lint` |
| 載入臨時 LaunchAgent | 2026-12-21T14:51:30.115 | 2026-12-21T14:51:30.125 | `launchctl bootstrap` 成功 |
| 等 launchd 觸發與測試完成 | 2026-12-21T14:51:30.125 | 2026-12-21T14:52:14.038 | 排定 14:52:00；程序 14:52:05.297 現身；心跳 14:52:10.794；Gchat 14:52:11.258；完成 14:52:13.883 |
| 擷取測試 launchd 狀態 | 2026-12-21T14:52:14.038 | 2026-12-21T14:52:14.049 | `runs=1 last exit code=0` |
| 擷取正式 launchd 狀態 | 2026-12-21T14:52:14.049 | 2026-12-21T14:52:14.127 | 兩正式 job 仍載入、排程 08:15／08:40 未變 |
| 清理測試 LaunchAgent | 2026-12-21T14:52:14.127 | 2026-12-21T14:52:14.798 | bootout rc=0、plist 已刪、殘留程序 0 |
| 撰寫 watchdog 失敗測試腳本 | 2026-12-21T14:52:41.273 | 2026-12-21T14:52:41.277 | `/tmp/run_failure_check_028a.py` |
| watchdog 失敗路徑＋語法檢查 | 2026-12-21T14:52:45.312 | 2026-12-21T14:52:45.800 | 隔離 STATUS 標異常；bash -n／py_compile OK |
| 撰寫最終報告 | 2026-12-21T14:54:04.486 | 2026-12-21T14:54:34.164 | 寫入 `report.md`、`actions.csv` |

## 六、無法驗證／未實測項（明說）

1. **Google Chat 聊天室畫面未由本機直接讀取**：以 webhook HTTP 成功回傳（`startup_gchat_ok: true`、`gchat_ok=True err=—`）與實際訊息文字（含「測試」）為證，未截圖／不能讀取聊天室歷史。
2. **明天 12/22 08:15 正式觸發、08:40 正式 watchdog 未等到明天實跑**：已驗證排程存在、plist 校驗、launchd 已載入、近時間假觸發成功、watchdog 隔離失敗路徑成功；未來事件本身未實測。
3. **正式 production 監聽與發卡品質未測**：不在本任務範圍（不拉直播、不評估卡面），留待明天實況 Muse 評分。
4. **最初唯讀盤點動作的精確毫秒**：macOS `date` 不支援 `%3N`，前段唯讀命令僅有秒級回傳時間（首個 14:49:32）；自草稿／測試起之毫秒均由 Python／檔案 mtime／實測 JSON 取得。
5. 測試過程未殘留程序或臨時 LaunchAgent；但 028 worktree 的 `monitor/plenary_runner.py` 留有測試標籤這一行未 commit 變更（正式啟動路徑不受影響）。

## 七、證據檔案索引（都在 `handoff/outbox/028a-plenary-autostart/`）

- `report.md`：本報告
- `actions.csv`：本任務動作起訖毫秒表
- `fake-trigger/fake-trigger-summary.json`、`fake-trigger/process_events.jsonl`、`fake-trigger/run-out/auto_start_result.json`、`fake-trigger/run-out/heartbeat.log`、`fake-trigger/logs/precheck-auto.log`、`fake-trigger/launchd-test-print.txt`、`fake-trigger/cleanup-check.json`、`fake-trigger/official-launchd-verify.txt`
- `failure-check/failure-check.json`、`failure-check/STATUS.md`、`failure-check/empty-out/watchdog_result.json`、`failure-check/logs/watchdog.log`、`failure-check/actions.csv`
- `報告草稿.md`：早期草稿（已由本報告取代）
