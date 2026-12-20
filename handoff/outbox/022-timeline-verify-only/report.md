# 022 時間軸修法驗證（只驗證不改 code）

- 狀態：**待評分**（原始資料交 Muse，本報告不自評分）
- 任務分支：`handoff-task/022-timeline-verify-only`
- 驗證對象：main `c05e890cb97d6031f04b6bff473dea229c825294`（已併入 021 姓名條時間軸座標統一修法；本任務未改任何 code、未合併）
- 任務開始：2026-12-20T11:58:55.072+08:00（`1797739135072` ms）
- 報告完成：2026-12-20T12:16:36.799+08:00（`1797740196799` ms）
- 模型限制：未使用 Qwen4／未啟動 llama-server；摘錄先試 Gemini（9/9 HTTP 429 月額上限），再依規則退本機 Ollama `qwen3.5:9b-mlx`；盲測場未執行、未用於調參。

## 1. 開發場 2026-11-18 正式路徑回放（只跑一次，照實記錄）

- 回放執行：2026-12-20T12:02:18.546+08:00–2026-12-20T12:07:08.055+08:00（`1797739338546`–`1797739628055` ms，耗時 `289509` ms；外層 shell 動作 `1797739338172`–`1797739628527` ms）。
- 素材／設定：`data/db/1118-full2.db` 651 段既有逐字稿回放（不重跑 ASR）；同一 2026-11-18 720p 影片 2871 格姓名條 OCR 訊號快取（`/private/tmp/pi-011b/run_results.json`；原樣重用、不重跑 OCR；left 546／right 546／wall 976、calibrated=true、未降級）。structured=開、punctuate=關。
- **卡數：9 張**（萬美玲、洪孟楷、林俊憲、許智傑、邱若華、賴士葆、黃健豪、李昆澤、王安祥）。
- **一人一卡率：9/9 = 100%**；**假卡 0**（多卡名單 `{}`、extra `[]`、missing `[]`）；主要回應空白卡 0；輔助回應空白 3 列（#2 洪孟楷／蔡福隆、#6 賴士葆／林俊秀、#8 李昆澤／林俊秀）。
- **未辨識率：32/651 = 4.92%**（分母 651 段）。
- **切刀／輪次：turns 15、member turns 13、carded turns 10、抑制 29**（其中 carded turns 10 係 #5 林俊憲短段指向同一張卡 #3，實際卡數仍 9；逐輪見 `turns-1118.csv`）。
- **timing 完整率：1990/1990 = 100.0%**（必要欄位齊、`duration_ms=end_ms-start_ms`、ISO 可解析；`first_start_ms=1797739339065`、`last_end_ms=1797739627966`；動作分布 `{"identity": 651, "persist_segment": 651, "segment_process": 651, "turn_end": 9, "structured": 9, "persist_card": 9, "notify": 9, "merge_cards": 1}`）。
- **姓名條來源**：同一 720p 影片既有 3 秒 OCR 訊號快取重放，取樣 **2871** 格（left 546／right 546／wall 976），校準 `calibrated=true`、結束 `degraded=false`；未重跑 OCR。
- **IVOD：降級**（`ivod_enabled=false`；stderr 第 1 行「[IVOD發言名單] 頁面解析不到 setStatusParm，降級姓名條／唱名」）。
- **摘錄／LLM 實況**：Gemini 9/9 皆 HTTP 429（monthly spending cap，不重試）；本機 Ollama `qwen3.5:9b-mlx` 僅 2/9 成功（#2、#3），7/9 失敗（6 次 `HTTP Error 500`、1 次 `TimeoutError: timed out` 於 #5，structured 耗時 55.068s），依規則退回規則式 7 卡；逾時自訂字串「Ollama 逾時」0 次（main c05e890 的 `llm_structure` 直接記錄 `TimeoutError`，未套用 017a 的 `excerpt-config.yaml` 逾時／重試設定，該設定與 `monitor/excerpt_config.py` 不在 main c05e890 樹）。本輪依任務「只跑一次」不重跑。
- 跨卡矛盾旗標：2 列／1 組（#6 賴士葆 vs #7 黃健豪，790 萬筆 vs 480 萬人，共同關鍵詞 91app；見 `cross-card-flags.csv`）。

### 逐卡摘錄來源

| # | 委員 | 來源類別（原始） | 要點數 | 主要回應 | 輔助回應 | 退回原因（短） |
|---:|---|---|---:|---|---|---|
| 1 | 萬美玲 | 規則式（`規則式`） | 4 | 林宜敬(1) | — | Gemini 429→Ollama 500→規則式 |
| 2 | 洪孟楷 | 本機（`LLM／Ollama（qwen3.5:9b-mlx）`） | 5 | 林宜敬(1) | 蔡福隆(0) | Gemini 429→本機 Ollama |
| 3 | 林俊憲 | 本機（`LLM／Ollama（qwen3.5:9b-mlx）`） | 4 | 林宜敬(1) | — | Gemini 429→本機 Ollama |
| 4 | 許智傑 | 規則式（`規則式`） | 1 | 林宜敬(1) | — | Gemini 429→Ollama 500→規則式 |
| 5 | 邱若華 | 規則式（`規則式`） | 2 | 林俊秀(1) | — | Gemini 429→Ollama 逾時→規則式 |
| 6 | 賴士葆 | 規則式（`規則式`） | 4 | 林宜敬(1) | 林俊秀(0) | Gemini 429→Ollama 500→規則式 |
| 7 | 黃健豪 | 規則式（`規則式`） | 3 | 林宜敬(1) | — | Gemini 429→Ollama 500→規則式 |
| 8 | 李昆澤 | 規則式（`規則式`） | 5 | 林宜敬(1) | 林俊秀(0) | Gemini 429→Ollama 500→規則式 |
| 9 | 王安祥 | 規則式（`規則式`） | 5 | 林宜敬(1) | 王誠明(0) | Gemini 429→Ollama 500→規則式 |

完整逐卡文字見 `cards-1118-main.md`，逐卡欄位見 `cards-summary.csv`。

## 2. 修前／修後對照表（同基準：017b 開發場）

> 修前基準：017b outbox 的 2026-11-18 開發場正式路徑單次回放（執行 `1797678004887`–`1797678135829` ms；使用者所稱 73 分那次）。僅對同項指標，不把分數當品質換算。

| 指標 | 修前 017b 開發場 | 修後 022（main c05e890） | 對照說明 |
|---|---:|---:|---|
| 回放起訖 ms | 1797678004887–1797678135829 | 1797739338546–1797739628055 | 皆單次回放 |
| 段落數 | 651 | 651 | 相同素材 |
| 卡數 alerts | 9 | 9 | 委員名單完全相同 |
| 一人一卡率 | 9/9 = 100% | 9/9 = 100% | 同項相同 |
| 假卡數 | 0 | 0 | extra=[]、missing=[] |
| 未辨識率 | 32/651 = 4.92% | 32/651 = 4.92% | 同項相同 |
| 切刀 turns | 15 | 15 | 同項相同 |
| member turns | 13 | 13 | 同項相同 |
| carded turns | 9 | 10 | #5 林俊憲短段指向同卡 #3；卡數仍 9 |
| 抑制 suppressed | 29 | 29 | 同項相同 |
| timing 完整率 | 1990/1990 = 100% | 1990/1990 = 100% | 同項相同 |
| 姓名條樣本／校準 | 2871（546/546/976）、calibrated=true、degraded=false | 2871（546/546/976）、calibrated=true、degraded=false | 同一 OCR 快取重放 |
| IVOD | 降級（ivod_enabled=false） | 降級（ivod_enabled=false） | 與修前相同，明示降級 |
| 摘錄來源 | 本機 9/9（Ollama `qwen3.5:9b-mlx`；Gemini 9/9 429） | **本機 2/9＋規則式 7/9**（Gemini 9/9 429；Ollama 6×HTTP500＋1×TimeoutError） | **來源不同；不能宣稱摘錄品質守住** |
| 要點分布 | {'3': 1, '4': 5, '5': 3} | {'1': 1, '2': 1, '3': 1, '4': 3, '5': 3} | 規則式 7 卡與 LLM 9 卡不可直接比品質 |
| 013/018 盲測切刀 A/B | 017b 開發場未列此數字（**缺**） | 022 未重跑盲測（**缺**） | 明寫缺，不宣稱守住；021 報告自述 legacy→fixed 合計 turns 172→93／member 156→81，僅供參考、非 022 獨立驗證 |

- 可對同基準確認的項目：卡數 9、一人一卡 9/9、假卡 0、未辨識 4.92%、turns 15／member 13、抑制 29、timing 100%、姓名條快取與校準狀態、IVOD 降級，皆與 017b 同項相同。
- 不能宣稱守住的項目：摘錄來源由 017b 本機 9/9 變成本輪本機 2/9＋規則式 7/9（本機 Ollama 7/9 失敗），摘錄品質／要點品質未證明不退步；盲測 013/018 切刀 A/B 缺修前同場數字，不宣稱。

## 3. 80 分場口徑

- 005 的 **82**、006 的 **81** 是半自動分數，**不得直接與本輪結果比較並宣稱降級／守住**；本報告未做此比較，也未把 022 的指標換算成分數。
- 本報告僅以 017b 開發場同場同項指標做修前／修後對照（第 2 節）；第 1 節照實記錄本輪結果。

## 4. 異常與限制（明說）

1. Gemini 9/9 皆 HTTP 429（月額上限），依規則不重試、退回本機 Ollama。
2. 本機 Ollama `qwen3.5:9b-mlx` 本輪 7/9 失敗：6 卡 HTTP 500、1 卡 TimeoutError timed out（#5，55.068s），導致 7 卡退回規則式；依任務只跑一次，未重跑挑結果。
3. main `c05e890cb9` 未含 017a 的 `excerpt-config.yaml`／`monitor/excerpt_config.py`（逾時 180s 與重試設定、本機推論鎖），本輪 `structure()` 走預設 55s 預算；此為本輪摘錄降級的環境／程式基準事實，照實列出。
4. IVOD VOD 頁解析不到 `setStatusParm`，明示降級姓名條／唱名。
5. 本輪未使用 Qwen4、未啟動 llama-server、未執行盲測場、未改 code、未合併。

## 5. 單元測試

- 專案 venv：`/Users/wusen/Desktop/立法院直播專案/.venv/bin/python -m unittest discover -s tests` → **Ran 332 tests in 470.213s，OK**（rc=0；`1797739664157`–`1797740139593` ms）。輸出見 `test-results.txt`。

## 6. 動作起訖時間（毫秒）

| 動作 | start_ms | end_ms | duration_ms | started_at | ended_at | 明細 |
|---|---:|---:|---:|---|---|---|
| read_task_precheck_and_write_draft_outbox_commit_15b49c2 | 1797739135072 | 1797739330000 | 194928 | 2026-12-20T11:58:55.072+08:00 | 2026-12-20T12:02:10.000+08:00 | 讀任務／確認 main c05e890 與 021 修法、既有 1118 素材；第 20 turn 前建立 outbox 草稿與 STATUS 並 commit 15b49c2 |
| run_1118_single_formal_replay | 1797739338172 | 1797739628527 | 290355 | 2026-12-20T12:02:18.172+08:00 | 2026-12-20T12:07:08.527+08:00 | 2026-11-18 開發場正式路徑回放一次（structured=1）：651 段、9 卡、一人一卡 9/9、假卡 0、未辨識 32/651=4.92%、turns 15/member 13/carded 10、timing 1990/1990；腳本內起訖 1797739338546–1797739628055 ms；摘錄來源 本機 2/9＋規則式 7/9（Gemini 9/9 429，Ollama 7/9 失敗） |
| run_full_unit_tests_332 | 1797739664157 | 1797740139593 | 475436 | 2026-12-20T12:07:44.157+08:00 | 2026-12-20T12:15:39.593+08:00 | 專案 venv python：Ran 332 tests in 470.213s，OK（0 fail/0 error） |
| build_outbox_artifacts_and_report | 1797740196790 | 1797740196799 | 9 | 2026-12-20T12:16:36.790+08:00 | 2026-12-20T12:16:36.799+08:00 | 解析回放輸出/stderr、產生逐卡來源與 timing/turns/suppressed/unidentified/cross-card artifacts、run-metrics.json、report.md、STATUS 待評分 |

## 7. 檔案索引

- `report.md`、`run-metrics.json`、`actions.csv`、`test-results.txt`
- `cards-1118-main.md`、`cards-summary.csv`
- `timing.csv`（1990 列）、`turns-1118.csv`、`suppressed-1118.csv`、`unidentified-1118.csv`、`cross-card-flags.csv`

## 8. 狀態

- 只跑一次正式路徑回放並照實記錄；未改 code、未合併。
- STATUS 改 **待評分**，交 Muse 評分。
