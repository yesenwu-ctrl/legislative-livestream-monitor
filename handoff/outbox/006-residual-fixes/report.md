# 任務 006 回報：殘留修復（跨卡數字矛盾＋attribution 證據＋回歸確認）

- 任務分支：`handoff-task/006-residual-fixes`；自 `5eefcac`（005 最終）fast-forward 續作。
- 模型：Pi 用 opencode-go/glm-5.3 修 code；摘錄本機 Ollama `qwen3.5:9b-mlx`（沿用 005 的 Gemini 429→Ollama 降級路徑）。
- 開發場僅用 2026-11-18 交通委員會降級路徑與 91APP 基準；未用盲測三場調參。
- 修法程式碼 commit：`da9e257`（跨卡矛盾偵測＋歸屬證據模組）。
- outbox 報告 commit：`87aa0a8`（本報告最終內容隨此 commit 提交；末行 commit 補列本行）。

## 修法一：跨卡數字矛盾偵測

- 改動檔案：`monitor/residual_checks.py`（`extract_direction_number_claims`、`detect_cross_card_contradictions`、`cross_card_annotations`）、`monitor/pipeline.py`（回合結束後跨卡比對並寫回 `cross_card_flags`）、`monitor/storage.py`（alerts 新增 `cross_card_flags` 欄位與 migration）、`tests/test_residual_checks.py`。
- 驗證（11/18 重跑後定稿卡片）：`cross-card-contradictions.csv:2` 共 **1 組** 跨卡矛盾被標出，即賴士葆 vs 黃健豪同數字 500 方向相反；其餘卡 **0 組新增誤標**。

| 卡號/委員 | 部位 | 方向詞 | 原文句 | 對方卡號/原文句 |
|---|---|---|---|---|
| #6 賴士葆 | 回應輔助:蔡福隆2 | 最低 | 署長說明依個資法可提團體訴訟，每人最低500元、最高2億元。 | #7 黃健豪：部長說明客戶求償每人最高500元，累計上限2億元，金額相當大。（最高） |
| #7 黃健豪 | 回應主要:林宜敬2 | 最高 | 部長說明客戶求償每人最高500元，累計上限2億元，金額相當大。 | #6 賴士葆：署長說明依個資法可提團體訴訟，每人最低500元、最高2億元。（最低） |

- 共同主題關鍵詞：91app、數發部；狀態均為「跨卡矛盾待核對」。
- `fact-check.csv` 中雙方相關列已改標「跨卡矛盾待核對」，不得標一致：共 2 列（賴士葆/數字/日期=500元@`fact-check.csv:87`, 黃健豪/數字/日期=500元@`fact-check.csv:97`；完整欄位 `contradiction_other_card`、`contradiction_other_quote` 見 `fact-check.csv`）。
- 卡片原文兩張卡都已附標記（列出對方卡號與原文句）：賴士葆 `cards-1118-headline.md:91`；黃健豪 `cards-1118-headline.md:105`。
- 測試：`tests/test_residual_checks.py` 5 項（含本例偵測、同向不誤報、不同關鍵詞不誤報、三類證據格式、模板句拒收）；全套見下節。

## 修法二：attribution 證據強化

- 改動檔案：`monitor/residual_checks.py` 新增 `format_attribution_basis`、`find_chair_rollcall`、`validate_attribution_basis`（basis 只接受實際證據：姓名條命中時間／IVOD 發言名單／主席唱名原句，並拒收模板句）。
- 固定窗比例（前後）：005 為 **33/46 (71.7%)** 24.992 秒固定窗；006 為 **0/46 (0.0%)**（`seg_start_sec/seg_end_sec` 已改為實際證據窗；`source_seg_start_sec/source_seg_end_sec` 保留原真實來源段供回查，`evidence_start_sec/evidence_end_sec` 同步列證據窗）。新增 `evidence_type/evidence_segment_id/evidence_quote/evidence_duration_sec/fixed_window_25s`（`run-metrics.json` `attribution`）。
- basis 模板句：005 為 **46/46** 罐頭句；006 為 **0/46**，全部 46 列通過 `validate_attribution_basis`。證據類型分布：{'chair_rollcall': 23, 'strip_hit': 23}。
- 實際證據樣例（逐列見 `attribution-1118-91app.csv:2-47`）：`主席唱名原句：seg126「好 謝謝趙偉我們先有請書發部林荊進部長」@2161.056s–2164.480s；對應回應段 seg131@2244.928s`；`姓名條命中：賴士葆 6387.000s–6878.000s（連續 60 秒一致）；對應回應段 seg501@6554.176s`；`主席唱名原句：seg24「據我們瞭解應該這個就是這個數字是不是請我們數產署副署長說明一下」@7162.000s–7172.000s；對應回應段 seg37@7328.000s`。
- 逐點真實 segment id 與原文首尾 15 字仍保留並驗證（`run-metrics.json` 與 `attribution-1118-91app.csv`）。

## 修法三：回歸不退步

- **91APP 基準事實差異維持 0**：`fact-check.csv` 中 91app 共 30 列、差異 0 列；卡片原文含 1329、480萬、每日約280萬次、10月16日、林宜敬、黃雅萍（`cards-91app.md:1-16`；掃描結果 `app_baseline_ok=True`）。
- **主要無回應歸位不退步**：10 張卡掃描「本輪無主要受質詢人回應句」「原文要點不足」共 0 處；no-response 分類與 005 相同，賴士葆/黃健豪等主要回應仍在卡上（`cards-1118-headline.md`、`no-response-classification.csv`）。
- **碎句清除不退步**：定稿守門 `dedup-gate-detail.csv` 攔截 0 點；004 七個已知碎句＋截斷句回歸 8/8 攔下（`dedup-gate-detail.csv` `出卡守門驗證`）；語意去重後定稿 0 重複。
- **structured <60 秒不退步**：本輪 structured 最大 24.765 秒（門檻 60 秒，全部通過）；逐卡：萬美玲 17.775s、洪孟楷 17.895s、林俊憲 14.154s、許智傑 14.870s、邱若華 24.765s、賴士葆 15.851s、黃健豪 13.308s、李昆澤 10.201s、王安祥 12.175s；91APP 13.759s（`timing.csv`、`timing-91app.csv`）。
- 訊號維持：分母 13 輪、相關 9 輪、漏報 0、誤報 0；抑制 25 筆、dual_threshold_fail 0 筆（`signal-denominator-1118.csv`、`suppressed-1118-degraded.csv`）。

## 測試結果（完整 1 套）
- 指令：`/Users/wusen/Desktop/立法院直播專案/.venv/bin/python -m unittest discover -s tests`；實跑 **300 tests，OK（0 fail / 0 error / 0 skip）**（`test-results.txt`；log 明列 Ran 300 tests）。

## 計時（逐段完整率 100%，含 ISO 起訖）

- `timing.csv`：1989 列、完整 1989（100.0%）；欄位 `action,start_ms,end_ms,duration_ms,source,start_sec,member,detail,started_at,ended_at`；duration=end-start 全數相符；動作分布 {'identity': 651, 'persist_segment': 651, 'segment_process': 651, 'turn_end': 9, 'structured': 9, 'persist_card': 9, 'notify': 9}。
- `timing-1118-rule-fallback.csv`：1989 列、完整 1989（100.0%）；欄位 `action,start_ms,end_ms,duration_ms,source,start_sec,member,detail,started_at,ended_at`；duration=end-start 全數相符；動作分布 {'identity': 651, 'persist_segment': 651, 'segment_process': 651, 'turn_end': 9, 'structured': 9, 'persist_card': 9, 'notify': 9}。
- `timing-91app.csv`：133 列、完整 133（100.0%）；欄位 `action,start_ms,end_ms,duration_ms,source,start_sec,member,detail,started_at,ended_at`；duration=end-start 全數相符；動作分布 {'identity': 43, 'persist_segment': 43, 'segment_process': 43, 'turn_end': 1, 'structured': 1, 'persist_card': 1, 'notify': 1}。
- `timing.csv` 與 `timing-91app.csv` 為本輪 006 重跑產出（回放壓縮時鐘，非直播延遲證據）；`timing-1118-rule-fallback.csv` 為規則式對照。
- 工作動作逐筆毫秒起訖見 `actions.csv`。

## 檔案索引
- `report.md`
- `timing.csv`
- `timing-1118-rule-fallback.csv`
- `timing-91app.csv`
- `actions.csv`
- `cards-1118-headline.md`
- `cards-91app.md`
- `cards-1118-rule-fallback.md`
- `cross-card-contradictions.csv`
- `fact-check.csv`
- `attribution-1118-91app.csv`
- `no-response-classification.csv`
- `subject-scan.csv`
- `dedup-gate-detail.csv`
- `signal-denominator-1118.csv`
- `suppressed-1118-degraded.csv`
- `notify-delay-1118.csv`
- `notify-delay-91app.csv`
- `test-results.txt`
- `run-metrics.json`
- `attempts.csv`

