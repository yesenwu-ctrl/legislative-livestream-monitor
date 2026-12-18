# Muse ↔ Pi 交接目錄

本目錄位於分支 `handoff`（不影響 `main`）。Muse 放任務 prompt 到 `inbox/`，Pi 無頭執行後把報告與產出寫到 `outbox/<任務名>/`，事件流在 `logs/`，完成後 prompt 移至 `archive/`，狀態更新於 `STATUS.md`。

## 目錄
- `inbox/YYYYMMDD-主題.md`：Muse 撰寫的任務 prompt（檔名去 `.md` 即任務名）
- `outbox/<任務名>/`：Pi 產出（報告與檔案）
- `archive/`：已完成任務的原始 prompt
- `logs/`：Pi JSON 事件流（JSONL）與執行 metadata（`*.meta.json`、`*.stderr.log`）
- `STATUS.md`：目前狀態（待執行／執行中／待評分／完成／失敗）、任務名、開始/結束時間、心跳

## Prompt 可覆寫限制（置於 prompt 行內）
```
max-turns: 50     # 預設 50（橋接層以 JSON 事件流 turn_end 計算）
max-cost: 2       # 預設 US$2（橋接層累計 cost 上限）
timeout: 1800     # 預設 1800 秒（牆鐘逾時）
```
> 註：pi 1.8.0 CLI 無原生 `--max-turns/--max-cost` 選項（`pi --help` 與套件原始碼確認），橋接層以 `--mode json` 事件流即時計數並在超限時終止 Pi，等效落實上限。

## 流程（由 launchd 每 300 秒呼叫 `~/agent-bridge/bridge.py`）
1. `git pull` `handoff` 分支；有 `inbox/*.md` 才啟動 Pi（無 prompt 只更新 `STATUS.md` 心跳，零 token）。
2. 任務 worktree：`~/agent-bridge/worktrees/<任務名>`，分支 `handoff-task/<任務名>`（基於 `origin/main`）。註：Git 不允許同時存在分支 `handoff` 與 `handoff/<任務名>`（ref 命名空間衝突），故任務分支用 `handoff-task/<任務名>`。，Pi cwd 於此。Pi 只能寫此 worktree、`handoff/outbox/`、`handoff/logs/`、`STATUS.md`；不得改 `main`；push 後由使用者核准合併。
3. Pi 執行完，橋接層將 outbox/logs 帶回 `handoff` 分支、prompt 移 `archive/`、`STATUS.md` 設為「待評分」，commit 並 push `handoff`。
4. 失敗（Pi 非零退出、逾時、連續 2 輪零變更、超 limits、main 被改動）寫入 `STATUS.md` 失敗原因並停下，等使用者處理，不自動重試超過 1 次。

## 停用
```
launchctl unload ~/Library/LaunchAgents/com.wusen.muse-pi-bridge.plist
```
（或 `launchctl bootout gui/$(id -u)/com.wusen.muse-pi-bridge`）

## 安全邊界
- 不 `git push --force`、不改 CI/CD、不新增相依套件、不對外發訊息。
- 不讀寫 `.env` 與憑證；Pi 使用既有 `~/.pi/agent/auth.json`，金鑰不寫入 repo。
- 橋接層在每次任務前後比對 `origin/main` SHA，若被改動即判失敗。
