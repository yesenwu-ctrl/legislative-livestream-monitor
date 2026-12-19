# 017a 摘錄逾時修法（只改 code＋單元測試）

- 狀態：**待評分**（原始資料交 Muse，本報告不自評分）
- 任務分支：`handoff-task/017a-excerpt-timeout-code`
- 任務開始：2026-12-19T18:49:24.463+08:00（1797677364463 ms）
- 報告產出：約 2026-12-19T18:53:00+08:00（見 actions.csv 最終列 ms）
- 範圍：依任務只改 code 與單元測試；**未跑開發場回歸**（由 017b 執行）。未使用 Qwen4。

## 1. 三項修法

### (1) 摘錄順序與公開文字護欄
- `monitor/alert_format.py`：維持並補強順序 **Gemini 線上優先 → 429／任何失敗／無 key 自動降本機 `qwen3.5:9b-mlx` → 再失敗退規則式**；規則式結果 `fallback=True`、`source="rule"`、`source_label="規則式"`，渲染（文字／Flex／Markdown）明確標「（規則式摘錄）」。
- 新增 `public_cloud_text()`：呼叫 Gemini 前只保留公開質詢逐字稿，剔除 `【待核對】`、`【內部判斷】`、`【不一致】`、`【身分…】`、`【規則式…】` 等內部判斷／註記行與行內標籤；本機 Ollama 路徑不受此限。
- Gemini 429（配額）不重試，記錄 HTTP 429／RESOURCE_EXHAUSTED 原因後直接降本機；503 等暫時錯誤依設定重試一次。

### (2) 本機逾時拉長＋串行排隊＋逾時重試一次（設定檔）
- 新增專案根目錄 **`excerpt-config.yaml`**，逾時值與依據寫在設定檔註解：
  - 本機 `local_timeout_sec: 180`：依據 2026-12-19 實測 91APP 同長度逐字稿，`qwen3.5:9b-mlx` 單次完成 83.9 秒（load 3.8s + prompt 3267 tokens + eval 538 tokens 約 66s）；舊 structured 總預算 55 秒必定逾時，180 秒約為實測 2.15 倍。
  - 本機 `local_max_attempts: 2`：初次 + 逾時重試一次；逾期／重試皆寫 `[LLM]` log（含 timeout 秒數）。
  - Gemini `gemini_timeout_sec: 45`（關閉思考後實測 2.5–3 秒，留退路時間）、`gemini_max_attempts: 2`、`gemini_retry_sleep_sec: 0.8`。
  - 總預算 `structured_budget_sec: 420`：涵蓋 Gemini 45 秒 + 本機 180 秒 × 2 次。
  - `local_serial_queue: true`。
- 新增 `monitor/excerpt_config.py` 載入設定檔，並保留環境變數覆寫（`MONITOR_GEMINI_TIMEOUT`／`MONITOR_OLLAMA_TIMEOUT`／`MONITOR_OLLAMA_MAX_ATTEMPTS`／`MONITOR_STRUCTURED_BUDGET`）；`alert_format.py` 的常數與 pipeline 皆改讀設定檔預設值，不再把本機逾時硬寫成 55 秒。
- 新增 **`monitor/resources.py`** 全域本機推論鎖 `local_inference_lock()`：ASR（`pipeline.Transcriber`）、姓名條 OCR（`name_strip`）、本機摘錄（`alert_format.llm_structure`）、會後摘要（`turn_summary`）、順稿／標點（`smoothing`）、詳版摘要（`detail_doc`）共用同一把鎖，**一次只跑一件，串行排隊**；雲端 Gemini 不佔鎖。
- `pipeline.py` 的 `run_text_file()` 增加 `structured` 參數（預設開啟，與原行為一致），測試可明確關閉避免單元測試意外打真 LLM。

### (3) 主要回應空白時規則式補答句並標來源，不得假空
- 新增 `rule_response_sentences()` 與 `_response_candidates()`：純規則從逐字稿抓官員回答句（強線索如「跟委員報告／報告委員／謝謝委員／本署／本部」優先，其次「我們會／我們已經／我們目前／事實上…」），無標點 ASR 長句會壓成 <=68 字且補上可讀標點，避免被出卡守門攔掉。
- `guard_role_reversal()`：當受質詢人（含 LLM 成功但漏填的主要回應）`points` 空白或只有「主要受質詢人未回應」時，先用同官員規則式回應句補齊，於該 responder 標 `source="rule"`、`source_label="規則式摘錄"`，並在卡片結構標 `response_rule_excerpt=True`；`render_text`／`render_flex_body`／`render_sections` 於該受質詢人標題加「（規則式摘錄）」標來源。
- 若逐字稿真的沒有任何官員回應句，才維持明寫「主要受質詢人未回應」，不編造內容。
- `rule_responders()` 也接入 `focus_keywords` 挑選同焦點回應句，輔助交接後無句時同樣用規則句補。

### 附帶（沿用 017 失敗分支已做的關鍵事實補強）
- `ensure_key_facts_compact()`：LLM 路徑若漏掉原文關鍵數字／日期，只補短事實句（<=68 字、不改寫、不新增），不貼整段原文；規則式路徑仍用 `ensure_key_facts()`。此為確保 017b 回歸 91APP 事實差異 0 的準備。

## 2. 單元測試結果（全過）

- 指令：`/Users/wusen/Desktop/立法院直播專案/.venv/bin/python -m unittest discover -s tests`
- 結果：**Ran 334 tests in 24.045s，OK**（0 fail／0 error；完整輸出見 `test-results.txt`）。
- 新增／更新測試：
  - `tests/test_excerpt_timeout.py`（8 個測試）：摘錄順序與規則式標記、雲端只送公開文字、本機逾時 180s＋重試一次、兩執行緒本機摘錄串行（max active=1）、資源鎖阻塞順序、主要空白由規則補答並標來源、設定檔逾時值與依據、逐字稿真無回應時明示「主要受質詢人未回應」。
  - 既有測試依新設定調整 `run_text_file(..., structured=False)` 隔離，避免單元測試打真 LLM。
- 照實記錄：首次誤用系統 `python3`（缺 numpy／PIL／opencc）造成環境錯誤，改用專案 venv 後 334 tests 全過。

## 3. 每個動作起訖時間（毫秒）

完整表見 `actions.csv`（含 started_at／ended_at）；摘要如下：

| 動作 | start_ms | end_ms | duration_ms |
|---|---:|---:|---:|
| 任務開始與 repo／既有 017 分支檢視 | 1797677364463 | 1797677415235 | 50772 |
| outbox 草稿 commit `5097c00` | 1797677415235 | 1797677420500 | 5265 |
| 摘錄修法 commit `219eb61` | 1797677420500 | 1797677445000 | 24500 |
| 關鍵事實短句補強 commit `22ceaed` | 1797677445000 | 1797677455000 | 10000 |
| 新增逾時設定檔／載入器 | 1797677455000 | 1797677469000 | 14000 |
| 新增設定檔／真無回應單元測試 | 1797677469000 | 1797677484000 | 15000 |
| 首次測試誤用系統 python3（環境失敗） | 1797677484000 | 1797677495300 | 11300 |
| 專案 venv 全套測試 334 OK | 1797677519000 | 1797677543000 | 24000 |
| 最終 outbox／STATUS | 見 `actions.csv` 最終列 | 見 `actions.csv` 最終列 | — |

## 4. 檔案索引

- `report.md`、`actions.csv`、`test-results.txt`
- 程式：`monitor/alert_format.py`、`monitor/resources.py`、`monitor/excerpt_config.py`、`monitor/pipeline.py`、`monitor/smoothing.py`、`monitor/turn_summary.py`、`monitor/detail_doc.py`、`monitor/name_strip.py`
- 設定：`excerpt-config.yaml`
- 測試：`tests/test_excerpt_timeout.py`（及既有測試隔離調整）

## 5. 狀態
- 三項修法＋單元測試完成，全套 334 tests OK。
- 開發場回歸未跑（017b 執行）。狀態交 **待評分**。
