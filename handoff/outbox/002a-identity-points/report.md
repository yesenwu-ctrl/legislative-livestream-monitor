# 任務 002a 回報：委員會修法第一半（身分鎖定＋要點/主輔助產出）

- 任務分支：`handoff-task/002a-identity-points`（worktree `/Users/wusen/agent-bridge/worktrees/002a-identity-points`）
- 基準 commit：`9a76590`
- 驗證時間：2026-12-18（Asia/Taipei）
- 使用模型：Pi `opencode-go/glm-5.3`（本輪實際由 bridge 啟動之 pi）；摘錄本機 Ollama `qwen3.5:9b-mlx`（Gemini 額度上限回 429 後自動退回 Ollama；日間本機模型）。
- 未使用盲測三場（2026-03-18／04-08／10-28）調參；僅用開發場 11/18 交通委員會與 91APP 基準。

## 一、完成項目（只做指定兩項）

### 1. 身分鎖定進正式路徑
- `monitor/committee.py`：`IdentityLock` 正式路徑仲裁，優先序 **IVOD 即時發言名單 > 姓名條 60 秒持續一致 > 主席唱名**；衝突保留雙方證據並標「【不一致】／待核對」，輪次交界保護帶不單獨以 IVOD 改寫。
- 角色分類：委員／主席／官員／未辨識；主席、官員報告、報告事項與程序段一律抑制並寫入 `committee_suppressed`（含角色、命中詞、理由）。
- 一人一卡：`monitor/pipeline.py` 以委員回合合併所有拆段，拆卡合為 1 張卡；輪次寫入 `committee_turns`（card_id 綁定、會後 `reconcile_committee_turns` 對帳）。
- 正式 CLI 已接線：`--replay-db`、`--chair`、`--timing-log`、`--ivod-page`（直播頁解析 setStatusParm／CSRF 後啟用 IVOD 輪詢；VOD 無即時名單時降級姓名條/唱名）。
- 新增 `monitor/timing.py`：每動作起訖時間（`started_at`/`ended_at`、`start_ms`/`end_ms`、duration）寫入 timing.csv。

### 2. 質詢重點要點＋主要/輔助受質詢人產出並存 DB
- `alerts` schema/migration 新增 `points`、`responders` JSON 欄位；正式 pipeline（LLM／規則 fallback 兩條路）皆實際產出並寫入 DB。
- `monitor/alert_format.py`：主要／輔助受質詢人規則對照官員名冊（職稱交接語→姓名、輔助標接手時間與原話）；`guard_role_reversal` 角色反轉護欄：
  - 委員、主席、委員會成員不得列為受質詢人；
  - 部長／官員回答句不得留在委員質詢重點（必要時移入官員回應）；
  - 只能有一位主要，其餘為輔助；確保 3–5 點且關鍵數字/日期不遺漏。
- `monitor/turn_summary.py` 會後彙整改讀 DB 的 `points`/`responders`，三處渲染共用。
- 新增 `tests/test_committee_identity.py`（身分優先序、角色抑制、一人一卡、要點/主輔助存 DB、角色反轉、schema migration）。

## 二、測試

```
/Users/wusen/Desktop/立法院直播專案/.venv/bin/python -m unittest discover -s tests
Ran 288 tests ... OK
```
（全套 288 測試通過；含本任務新增測試與既有 276 測試。）

## 三、開發場回放驗證（2026-11-18 交通委員會）

### A. 11/18 正式路徑回放（IVOD 優先；470 發言回合）
因 VOD 無 IVOD 即時發言名單，回放以 11/18 公報發言時序模擬 IVOD「發言中」名單，走正式 `run_pipeline` + `IdentityLock` + 一人一卡 + 抑制；摘錄以規則式（`MONITOR_STRUCTURED=0`）確保可重現。
- 語音段：470
- 未辨識：12／470 = **2.55%**（門檻 ≤10%）
- 質詢提醒卡：9 張，涵蓋 9 位委員（萬美玲、洪孟楷、林俊憲、許智傑、邱若華、賴士葆、黃健豪、李昆澤、王安祥）
- **一人一卡率：100%**（9/9 委員各 1 張；門檻 ≥90%）
- **要點產出率：100%**（9/9 卡有 `points`，每卡 1–3 點）
- **主要／輔助受質詢人產出率：100%**（9/9 卡有 `responders`）
- 主席／程序抑制：20 段（`committee_suppressed`，含報告事項、主席程序與官員報告）
- 回放耗時：約 0.85 秒（rule 模式，不含 ASR）
- 檔：`data/dev/1118-ivod/replay.db`、`timing.csv`（本 outbox `timing.csv` 即此場）

### B. 11/18 ASR 全場 DB 回放（651 段，無 VOD IVOD/姓名條降級）
- 提醒卡：6 張、6 位委員，**一人一卡率 100%**（6/6）
- **要點產出率 100%**（6/6）、**主要／輔助受質詢人產出率 100%**（6/6）
- 未辨識：124／651 = 19.0%（此場無 IVOD、無姓名條、純 ASR 唱名降級；非正式直播路徑門檻）
- 檔：`data/dev/1118/replay.db`、`data/dev/1118/timing.csv`

## 四、91APP 基準（2026-11-09 開發場片段）

- 來源：`nov09p0.db` 91APP 質詢段（43 段；`--time-offset 104`），本機 Ollama `qwen3.5:9b-mlx` 摘錄成功（Gemini 429 自動退回 Ollama）。
- 產出：1 張卡；**質詢重點 5 點**；主要受質詢人 **林宜敬 部長**；輔助 **黃雅萍 副署長**，note「02:01:06 部長說『請我們數產署副署長說明一下』後接手」。
- 事實核對：`1329` 個品牌、約 `480` 萬消費者、每日約 `280` 萬次入侵嘗試、`10月16日`公告、`91APP`、`林宜敬`、`黃雅萍` 均與基準一致，**事實差異 0**（無錯寫數字／日期／人名；未新增原文沒有的內容）。
- 檔：`/tmp/pi-002a/91app.db`（工作用），timing 見 `timing-91app.csv`；structured 耗時 37,830 ms。

## 五、timing.csv（每動作起訖）

- `timing.csv`（11/18 IVOD 回放）：1529 列；欄位 `action,start_ms,end_ms,duration_ms,source,start_sec,member,detail,started_at,ended_at`。
- 動作摘要（ms）：identity n=470 avg=0.0；ivod_poll n=92；segment_process n=470 avg=1.3 max=111.0；structured n=9 avg=1.6；persist_card n=9；notify n=9。
- `timing-91app.csv`：132 列，structured 37,830 ms。
- 每動作起訖時間同時有 epoch 毫秒（start_ms/end_ms）與 ISO 本地時間（started_at/ended_at）。

## 六、花費／回合

- 本次任務第一次嘗試（attempt1）：51 turns 超限終止，US$0.1469。
- 本次回報產出時 attempt2（本輪重試）：已記錄 39 turns、約 US$0.0691（最終以 bridge meta 為準；上限 80 turns／US$2／3600s）。
- 合計截至產出：90 turns、約 US$0.2159。

## 七、邊界與心跳

- 僅在 worktree 任務分支作業；未 push main、未改 CI、未安裝新依賴（沿用專案既有 `.venv`）、未寫入任何金鑰／webhook、未讀 Keychain 內容。
- **心跳調整**：已將 `/Users/wusen/agent-bridge/bridge.py` 無 prompt 時之 5 分鐘 heartbeat 改為只寫本機 `logs/heartbeat.log`，不再更新／commit `STATUS.md`；STATUS.md 僅於狀態變化（開始／失敗／完成待評分／bridge error）時 commit push。
- 未修改盲測三場資料或以其調參；內部判斷未進公開 repo 文件。
