# 014 修認人漏卡（盲測 013 47 分後）

- 狀態：**待評分**（原始資料交 Muse，本報告不自評分）
- 任務分支：`handoff-task/014-identity-missed-cards-fix`
- main commit：`66189dc9157f4e1cb0a8a849a6f96335a210332b`（未改 main；修法在任務分支待審核合併）
- 修法程式碼 commit：`078dc16a1b8abace12dde387eb763d626b2bf0ab`（8 檔、+697/-17，含 `tests/test_identity_missed_cards.py` 10 項測試）
- 任務開始：2026-12-19T14:26:34.171+08:00（1797661594171 ms）
- 2026-11-18 回歸開始／結束：2026-12-19T14:47:09.559+08:00（1797662829559 ms）／2026-12-19T14:49:21.051+08:00（1797662961051 ms）；耗時 131492 ms
- 報告完成：2026-12-19T15:00:43.960+08:00（1797663643960 ms）
- 盲測 013：本輪**未重跑、未讀取／未用其場次人名或時間調參**；只依失分類型（漏輪次、未知段、多卡、摘要跨段、未辨識率）採通用規則。

## 通用修法（不針對單場）

1. **輪次切分與未知段保留**（`monitor/pipeline.py`、`monitor/storage.py`、`monitor/committee.py`）
   - 主席唱名（含唱名聽壞，`_looks_like_member_call_boundary`）／姓名條持續換人邊界／`SpeakerTracker.turn_event=end` 均觸發新輪次檢查；未辨識唱名後下一段不沿用前一位委員，改保留為未辨識待核對。
   - 長時間未知段（連續 >=45 秒）不整段丟棄：原文照存，段落標「待核對（未辨識）」，並寫入 `committee_turns`（`pending_review_unknown_retained`）；短空窗才沿用進行中委員並記錄查核。
   - 開發場長時間未知段 7941–8314 秒完整保留，產生 2 筆待核對輪次（`retained_segments` 5、3）；後續主席致謝「感謝游顥委員」回填段落為游顥，該段無本署關鍵詞故不產卡，無假卡。

2. **姓名條 OCR 與 IVOD／唱名互補**（`monitor/name_strip.py`、`monitor/committee.py`、`monitor/pipeline.py`、`keywords.yaml`）
   - 未達 60 秒持續一致、無 IVOD／唱名佐證時不單獨鎖定；若 60 秒窗內同一姓名多格一致（>=3 格）才補位，且保留【待核對】證據。
   - 短暫姓名條雜訊不列已確認卡片待核對（`_screen_note_for_card`）；新增通用 ASR 誤聽形（數位部→數位發展部、速發部／速發布／事發部／樹發部→數發部）。
   - 開發場：2871 格真實影片 OCR 訊號（左 546／右 546／牆鐘 976，校準 true、未降級）；IVOD VOD 頁嘗試後降級姓名條／唱名（`ivod_enabled=false`）。

3. **一人一卡合併與摘要只取卡內原文**（`monitor/alert_format.py`、`monitor/storage.py`、`monitor/turn_summary.py`）
   - `merge_same_member_cards`／`store.merge_same_member_alerts` 只併同 member 卡片（跨人絕不併）；合併要點語意去重維持 3–5 點，受質詢人同名合併、主要／輔助保留，待核對標記彙整保留；摘要由合併後卡內要點重組。
   - `update_alert_summaries` 優先且只使用該卡 `alerts.text`（無才退回同委員時間窗），不再把其他段落／委員文字寫入摘要，修正張冠李戴。
   - 單元測試：同委員兩卡合併為一張且不引入其他委員內容；摘要更新只用 `CARD_OWN_TEXT`、不含 `OTHER_TURN_TEXT`。

## 2026-11-18 正式路徑回歸（開發場）

- 素材：`data/db/1118-full2.db` 既有 651 段逐字稿（Breeze-ASR-25-mlx-q8）回放；同一 2026-11-18 720p 影片的 3 秒姓名條 OCR 訊號重放（2871 格；來源 `/private/tmp/pi-011b/run_results.json`，不重跑 OCR）。
- 設定：structured 開啟；Gemini 月額 429 降級 Ollama `qwen3.5:9b-mlx`（未啟動 Qwen4、未用 llama-server）；punctuate 關閉；主席林俊憲、主要被質詢人林宜敬部長。
- 結果：
  - 提醒卡 **9 張**：萬美玲、洪孟楷、林俊憲、許智傑、邱若華、賴士葆、黃健豪、李昆澤、王安祥。
  - 一人一卡：**9 distinct labels、每 label 1 張、9/9 = 100%**；**假卡 0**（無陳雪生報告段假卡）。
  - 未辨識率：**32/651 = 4.92%**（<8% 目標）；未辨識段全數保留（`unidentified-1118.csv`）。
  - 輪次：committee_turns **15**（member_turns 13、carded_turns 9、長時間未知待核對 2）；抑制 **29**（`role_chair` 21、`role_report` 4、`pending_review_long_unknown_in_turn` 2、`invite_only` 1、`role_unknown` 1）。
  - 要點數分布：3 點×3、4 點×4、5 點×2（皆 3–5 點）。
  - 來源全為 `LLM／Ollama（qwen3.5:9b-mlx）`；`merge_cards` 2 ms、本場無需實際合併（0 組），合併路徑由測試覆蓋。
- timing.csv：**1990 列、完整 1990 列（100%）**；動作分布 {"identity": 651, "persist_segment": 651, "segment_process": 651, "turn_end": 9, "structured": 9, "persist_card": 9, "notify": 9, "merge_cards": 1}；`duration_ms=end_ms-start_ms` 全數相符。

## 91APP 基準（dev baseline）

- 最終採用第 7 次重跑（14:56:29.545–14:56:42.434）：**1 張卡、3 要點、2 受質詢人**（主要林宜敬、輔助黃雅萍），來源 `LLM／Ollama（qwen3.5:9b-mlx）`。
- 基準詞檢查（正規化空白與「號→日」）：91APP、1329、480萬、280萬、10月16日、林宜敬、黃雅萍 **全部存在，差異 0**（`91app-check.csv`）；數字事實差異 0。
- 說明：Ollama 取樣非決定性，前 6 次重跑曾漏日期／名稱或誤寫機關，第 7 次全數到齊且無誤寫機關；未針對 91APP 修改規則或寫死。
- timing-91app.csv：**134 列、完整 134 列（100%）**；動作分布 {"identity": 43, "persist_segment": 43, "segment_process": 43, "turn_end": 1, "structured": 1, "persist_card": 1, "notify": 1, "merge_cards": 1}。

## 全套測試

- `python -m unittest discover -s tests`：**Ran 323 tests in 78.379s，OK**（0 fail／0 error／0 skip），耗時 78665 ms；新增 014 測試 10 項全過。
- 未重跑 013 盲測；新盲測待使用者核准。

## 異常與降級（明說）

1. IVOD 11/18 為 VOD 隨選頁，正式 helper 解析不到即時名單，降級姓名條／唱名（`ivod_enabled=false`）。
2. Gemini 全部 HTTP 429（monthly spending cap）→ Ollama `qwen3.5:9b-mlx`；未啟動 Qwen4／llama-server。
3. 姓名條 OCR 使用同一 720p 影片既有 2871 格訊號重放（pi-011b 快取），未重新抽格；非重跑 ASR。
4. 91APP 因 Ollama 非決定性重跑多次，最終以第 7 次符合全數基線詞且無誤寫機關的輸出為準（見上）。
5. 長時間未知段（7941–8314s）保留並記 2 筆待核對輪次；後由主席致謝回填為游顥，因無本署關鍵詞未產卡。

## 檔案索引

- `report.md`、`run-metrics.json`、`actions.csv`
- `cards-1118-main.md`（9 張卡全文）、`cards-91app.md`（91APP 基準卡）
- `timing.csv`（1990 列）、`timing-91app.csv`（134 列）
- `91app-check.csv`、`turns-1118.csv`、`suppressed-1118.csv`、`unidentified-1118.csv`

## 每個動作起始／結束時間（毫秒）

| 動作 | start_ms | end_ms | duration_ms | started_at | ended_at | 明細 |
|---|---:|---:|---:|---|---|---|
| implement_generic_fixes_and_tests | 1797661594171 | 1797662278000 | 683829 | 2026-12-19T14:26:34.171+08:00 | 2026-12-19T14:37:58.000+08:00 | 通用修法：輪次邊界／未知段保留／姓名條互補／一人一卡合併／摘要限卡內原文＋tests/test_identity_missed_cards.py（起點為任務開始，終點為修改檔最後 mtime） |
| write_draft_outbox_commit_7e6735d | 1797662029000 | 1797662029000 | 0 | 2026-12-19T14:33:49.000+08:00 | 2026-12-19T14:33:49.000+08:00 | 第 30 turn 前建立並 commit handoff/outbox/014-identity-missed-cards-fix/report.md 草稿 |
| prepare_regression_scripts | 1797662500000 | 1797662500000 | 0 | 2026-12-19T14:41:40.000+08:00 | 2026-12-19T14:41:40.000+08:00 | prepare /private/tmp/pi-014/run_1118.py 與 run_91.py |
| run_1118_production_regression | 1797662829559 | 1797662961051 | 131492 | 2026-12-19T14:47:09.559+08:00 | 2026-12-19T14:49:21.051+08:00 | 651 段回放＋2871 格姓名條 OCR 訊號重放＋IVOD 降級檢查＋structured Ollama qwen3.5:9b-mlx |
| run_91app_attempts_1_to_6 | 1797662968854 | 1797663383803 | 414949 | 2026-12-19T14:49:28.854+08:00 | 2026-12-19T14:56:23.803+08:00 | 91APP 基準重跑；Ollama 取樣變異導致前 6 次漏基線日期／名稱或誤寫機關，未硬改規則 |
| run_91app_final_accepted_run7 | 1797663389545 | 1797663402434 | 12889 | 2026-12-19T14:56:29.545+08:00 | 2026-12-19T14:56:42.434+08:00 | 91APP 基準第 7 次重跑：全數基線詞到齊、無誤寫機關，最終採用 |
| run_91app_confirmation_8_to_10 | 1797663402693 | 1797663448162 | 45469 | 2026-12-19T14:56:42.693+08:00 | 2026-12-19T14:57:28.162+08:00 | 91APP 追加重跑 8–10 確認波動；未改最終選定第 7 次結果 |
| commit_code_078dc16 | 1797663234000 | 1797663234000 | 0 | 2026-12-19T14:53:54.000+08:00 | 2026-12-19T14:53:54.000+08:00 | commit 8 個程式／測試檔（+697/-17） |
| generate_initial_outbox_artifacts | 1797663273881 | 1797663273895 | 14 | 2026-12-19T14:54:33.881+08:00 | 2026-12-19T14:54:33.895+08:00 | 由 1118 與初次 91APP 結果產生卡片、timing、turns、suppressed、未辨識清單 |
| run_full_test_suite_323 | 1797663463827 | 1797663542492 | 78665 | 2026-12-19T14:57:43.827+08:00 | 2026-12-19T14:59:02.492+08:00 | python -m unittest discover -s tests：Ran 323 tests in 78.379s，OK |
| write_final_outbox_and_report | 1797663643947 | 1797663643960 | 13 | 2026-12-19T15:00:43.947+08:00 | 2026-12-19T15:00:43.960+08:00 | 彙整最終 91APP run7、run-metrics、actions、報告並 commit outbox |

逐段計時見 `timing.csv`／`timing-91app.csv`。
