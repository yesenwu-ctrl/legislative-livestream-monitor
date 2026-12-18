# 任務 005 回報：委員會修法第四輪（清原始碎句＋真歸屬證據＋格式/時效守門）

- 任務分支：`handoff-task/005-readable-attribution-v2`；基底 `152a7aa`（004 最終），本輪在其上修正。
- 模型：Pi 用 opencode-go/glm-5.3 修 code；摘錄 Gemini 優先、429 退回本機 Ollama `qwen3.5:9b-mlx`。
- Gemini 實際退回原因（完整錯誤只放報告；卡片只印短標記「Gemini 429→Ollama」）：**HTTP 429 RESOURCE_EXHAUSTED Your project has exceeded its monthly spending cap. Please go to AI Studio at https://aistudio.google.com/spend to manage your project spend cap. Learn more at https://aistudio.google.com/docs/billing#project-spend-caps.**。卡片短標記見 `cards-1118-headline.md:4` 等 9 張與 `cards-91app.md:4`；卡片全文掃描無完整錯誤（`run-metrics.json` `cards_format`）。
- bridge 實際生效上限：本輪（attempt3_current）`max_turns=80、max_cost=US$2、timeout=3600s`（`attempts.csv:4`；bridge.log 22:49 TASK START）。前兩次 005 嘗試為 50 turns/1800s 並因 51>50 失敗（`attempts.csv:2-3`）。
- 開發場僅用 2026-11-18 交通委員會降級路徑（人工標註姓名條，非即時 OCR）與 91APP 基準；未用盲測三場調參。純 ASR 本輪**未重跑**，不拿降級數字充純 ASR 成績（`run-metrics.json` `pure_asr_rerun:false`、`degraded_identity_note`）。

## 1. 身分／歸屬（真 segment id、無合成窗）

- 最終 10 張卡（headline 9＋91APP 1）共 46 個回應點，逐點列於 `attribution-1118-91app.csv:2-47`：欄位含真實 `segment_id`、`seg_start_sec/seg_end_sec`、原文 `src_head15/src_tail15`、`response_point`、`attribution_basis`、`shared_segment_note`。逐點回查資料庫 segment 原文首尾 15 字，46/46 相符、0 筆不符（`run-metrics.json` `attribution.headtail_mismatch=0`）。
- 004 合成窗與循環證據已消除：許智傑點1-4 為 seg359/364/377/390（`attribution-1118-91app.csv:15-18`）；李昆澤主要點1-4 為 seg602/609/619/624、輔助點1-3 為 seg594/610/612（`attribution-1118-91app.csv:32-38`）；王安祥點1-4 為 seg631/631/632/638、輔助點1 為 seg634（`attribution-1118-91app.csv:39-43`）。
- 共用同一 segment 僅 2 組且皆有理由與註記：王安祥主要點1/2 共用 seg631（`attribution-1118-91app.csv:39-40`，註記同段含多個問答句、依句意切分）；黃健豪主要點1/2 共用 seg551（`attribution-1118-91app.csv:29-31`，註記同段含處罰與求償兩項說明、依句意切分）。其餘 42 點各自對應不同 segment（`run-metrics.json` `attribution.shared_segments`）。
- code 端歸屬：`monitor/alert_format.py` 的出卡守門、回應清理、主詞/歸屬人校正與語意去重已回收進本次修改；主詞/歸屬全卡掃描逐點 46 列，46/46「一致」、0 筆不符（`subject-scan.csv:2-47`；`run-metrics.json` `subject_scan.results`）。李昆澤輔助（林俊秀）已無「部長強調」句，3 點皆以「署長」為主詞（`cards-1118-headline.md:118-122`）。

- 004 四張「主要（本輪無主要受質詢人回應句）」逐張查明（`no-response-classification.csv:2-5`）：

| 委員 | 004 狀態 | 分類 | 證據與 005 修正 | 出處 |
|---|---|---|---|---|
| 洪孟楷 | 主要（本輪無主要受質詢人回應句） | b+c | 有發言：林宜敬部長實際回應；004 部分遭 clean_response_points 誤刪(b)、部分被歸到輔助蔡福隆(c)；005：主要林宜敬 seg156/158/196；輔助蔡福隆 seg186/187；主要林宜敬3點、輔助蔡福隆2點皆歸位；無「本輪無」標記 | `no-response-classification.csv:2`；`cards-1118-headline.md:25-32` |
| 邱若華 | 主要（本輪無主要受質詢人回應句） | c | 有發言但說話者為林俊秀署長（委員開場直接請教署長，林宜敬部長未發言）；004 將署長回應掛在輔助；005：主要林俊秀 seg405/411/417/422；主要改為林俊秀4點；移除主輔同名重複 | `no-response-classification.csv:3`；`cards-1118-headline.md:69-74` |
| 賴士葆 | 主要（本輪無主要受質詢人回應句） | b+c | 有發言：林宜敬部長實際回應；004 主要點被 clean_response_points 清光(b)且輔助誤掛林俊秀(c)；005：主要林宜敬 seg501/507/512/515；輔助蔡福隆 seg494/503；主要林宜敬4點、輔助改蔡福隆2點；無「本輪無」標記 | `no-response-classification.csv:4`；`cards-1118-headline.md:83-91` |
| 李昆澤 | 主要（本輪無主要受質詢人回應句） | c | 有發言：林宜敬部長實際回應；004 把部長發言歸到輔助林俊秀，主要被清空；005：主要林宜敬 seg602/609/619/624；輔助林俊秀 seg594/610/612；主要林宜敬4點、輔助林俊秀3點；主詞部長/署長一致 | `no-response-classification.csv:5`；`cards-1118-headline.md:113-122` |

- 005 卡片已無「（本輪無主要受質詢人回應句）」與「（原文要點不足）」字樣（`run-metrics.json` `cards_format` 掃描；卡片原文 `cards-1118-headline.md:1-136`、`cards-91app.md:1-16`）。規則式對照另列 `cards-1118-rule-fallback.md:1-86`，不當 headline。
- 未辨識率口徑分開列：降級路徑（人工標註姓名條）651 段、未辨識 33 段、5.07%（`run-metrics.json` `cases.strip.segments/unidentified/unidentified_rate`）。純 ASR 本輪未重跑，明列 `pure_asr_rerun=false`（`run-metrics.json` `pure_asr_rerun`）。

## 2. 可讀：出卡守門、要點充足、語意去重

- 最終 headline 卡片原文 9 張（`cards-1118-headline.md:1-136`），每張 3–4 個質詢重點、每點最長 56 字（≤80）、句尾標點完整；91APP `cards-91app.md:1-16` 4 個質詢重點、最長 55 字。全數無 004 指出的原始碎句/無標點長串（`run-metrics.json` `cards_format`）。
- 出卡守門實際攔截明細 `dedup-gate-detail.csv:2-12`：005 LLM 初稿攔下 3 點（`dedup-gate-detail.csv:2-4`：萬美玲 1 點、邱若華 2 點，原因皆為「無標點長串」）；004 七個已知碎句/長串＋「是。」截斷句回歸測試 8/8 攔下（`dedup-gate-detail.csv:5-12`：洪孟楷點5、許智傑點5、賴士葆點3/點4、黃健豪點3、李昆澤點5、91APP點5、截斷句）。
- 邱若華 004 僅 1 點＋「原文要點不足」：005 structured 輸入該輪 31 段、2,304 字（`run-metrics.json` `input_segments_by_card.邱若華`），非原文不足；定稿為 4 個質詢重點＋4 個署長回應（`cards-1118-headline.md:61-74`）。
- 語意去重（同主題只留資訊量最高一點）：004 重複組回歸明細 `dedup-gate-detail.csv:13-19`（林俊憲 5→4、許智傑 5→3、黃健豪 4→3，逐筆 similarity 與 dropped 原文列於 `:14,16-17,19`）；005 定稿逐卡掃描全部 before=after、重複 0 點（`dedup-gate-detail.csv:20-43`）。黃健豪回應定稿 3 點不重複（`cards-1118-headline.md:99-104`）。

## 3. 事實：逐項明細與專名守門

- `fact-check.csv:1-164` 共 163 列逐項明細（欄位：case/card/card_part/item_type/item_text/card_text/segment_id/segment_excerpt/status/note；含卡片、part、核對項類型與文字、卡內寫法、逐字稿 segment id＋原文片段、狀態）：一致 156、原文如此待確認 3、校正 3、移除 1、**差異 0**（`run-metrics.json` `fact_check`）。歸屬/主詞列逐點核對全「一致」，歸屬錯誤計入差異為 0。
- 專名守門逐項列在 `fact-check.csv:159-164`：黃健豪 9EAPP/19APP→91APP（`:159`，校正）；91APP 卡 AnthropicOpenAIGoogleMicrosoft 黏連拆列＋頓號（`:160`，校正）；「資安水」未進卡（`:161`，移除，來源疑為資安署）；王安祥「公共人才認定指引」依部長用語校正為產業AI人才認定指引（`:162`，校正）；「共通的職人」→共通職能（`:163`，原文如此待確認）；「AI EC 評測平臺」→AI評測平臺（`:164`，原文如此待確認）。卡片原文掃描不含 9EAPP/9APP/19APP/AnthropicOpenAI/資安水/公共人才認定指引/共通的職人/AI EC（`run-metrics.json` 掃描與 `cards-1118-headline.md:92-104`、`cards-91app.md:12`）。
- 91APP 基準維持：1329 個品牌、約480萬消費者、每日約280萬次、10月16日、林宜敬、黃雅萍全部以阿拉伯數字列於 `cards-91app.md:6-16`（`:7` 1329/480萬、`:6` 280萬、`:7` 10月16日、`:11` 林宜敬、`:14` 黃雅萍），對應逐項 fact-check `fact-check.csv:131-161`、差異 0。

## 4. 格式

- 卡片時間戳統一 HH:MM:SS：headline 9 張表頭分別在 `cards-1118-headline.md:3,17,33,47,61,75,92,105,123`（00:36:08、00:44:36、01:03:04、01:18:29、01:28:35、01:46:07、02:04:21、02:18:49、02:27:58）；91APP `cards-91app.md:3` 為 01:54:55。全數表頭格式檢查通過（`run-metrics.json` `cards_format.*.timestamps_ok`）。
- 關鍵詞改人讀格式「關鍵詞：數發部、電子商務」，無 Python list 字面（`cards-1118-headline.md:3,17,33,47,61,75,92,105,123`、`cards-91app.md:3`；`run-metrics.json` `keyword_list_literal=false`）。
- 數字阿拉伯化掃全卡：91APP 輔助「約5、6家」（`cards-91app.md:16`）、王安祥「3層級」已去中文數字（`cards-1118-headline.md:14`）、賴士葆「4大AI安全模型」（`cards-1118-headline.md:86`）、邱若華「100%查核KYC」（`cards-1118-headline.md:73`），通用量詞「一個/一次」保留（code 測試 `tests/test_task005_guards.py`）。
- Gemini 429 卡片只留一行短標記「（退回原因：Gemini 429→Ollama）」（`cards-1118-headline.md:4` 等、`cards-91app.md:4`）；完整錯誤訊息只在報告本節與執行 log，卡片全文無完整錯誤（`run-metrics.json` `full_error_in_cards=false`）。

## 5. 時效、數字自洽、訊號

### timing（逐段計時必填欄位完整率 100%）
- `timing.csv`：1989 列、完整 1989（100.0%）；`timing-1118-rule-fallback.csv`：1989/1989（100.0%）；`timing-91app.csv`：133/133（100.0%）。欄位 `action,start_ms,end_ms,duration_ms,started_at,ended_at` 全齊、`duration_ms=end_ms-start_ms`（`run-metrics.json` `timing`）。

### headline structured 逐卡耗時（門檻 <60 秒，全部通過）
| 卡片 | structured (秒) | 出處 |
|---|---|---|
| 萬美玲 | 20.429 | `timing.csv:449` |
| 洪孟楷 | 20.770 | `timing.csv:612` |
| 林俊憲 | 41.449 | `timing.csv:958` |
| 許智傑 | 22.497 | `timing.csv:1205` |
| 邱若華 | 26.186 | `timing.csv:1311` |
| 賴士葆 | 24.291 | `timing.csv:1573` |
| 黃健豪 | 16.883 | `timing.csv:1697` |
| 李昆澤 | 23.402 | `timing.csv:1902` |
| 王安祥 | 30.321 | `timing.csv:1957` |
| 91APP 萬美玲 | 46.860 | `timing-91app.csv:132` |
- 004 黃健豪 structured 135,713ms 原因：舊版 `monitor/pipeline.py` structured timeout=120s 且 `llm_structure` 例外重試一次，約 120s 逾時＋15.7s 第二次成功；本輪同輪輸入 36 段、2,138 字（`run-metrics.json` `input_segments_by_card.黃健豪`）僅 16.883s（`timing.csv:1697`），非輸入過長。已加單卡 budget=55s/deadline 與逾時退回規則式（`monitor/alert_format.py:1535-1575`、`monitor/pipeline.py:131`，逾時短標記 `monitor/alert_format.py:119-131`），本輪 structured 逾時 0 張。

### notify 延遲（回放壓縮，不當直播證據）
- 11/18 逐卡 delay_sec（`notify-delay-1118.csv:2-10`）：萬美玲 20.432s、洪孟楷 20.776s、林俊憲 41.456s、許智傑 22.503s、邱若華 26.193s、賴士葆 24.295s、黃健豪 16.891s、李昆澤 23.414s、王安祥 30.324s；`structured_ms` 與 `timing.csv` 同卡列一致。
- 91APP（`notify-delay-91app.csv:2`）：delay_sec=46.867s、structured_ms=46860，與 `timing-91app.csv:132` duration_ms=46860 一致；004 報告與 CSV 不一致（23.524s vs 30.362s）已由同一份 timing/CSV 產生消除。全部列 `clock_mode=replay_compressed` 與 `replay_note=回放壓縮：delay_sec 非直播延遲證據`。

### 訊號分母、相關性、漏/誤報與抑制
- 分母 13 輪、相關 9 輪、漏報 0、誤報 0（`signal-denominator-1118.csv:2-14`；`run-metrics.json` `signal`）。逐輪相關性列實際命中詞（如萬美玲「數位發展部、AI人才」`:2`、邱若華「數位發展部、數位產業署、數位產業、第三方支付」`:8`、李昆澤「數位發展部、數位產業署、數位產業、遊戲產業、輔導、新創、補助」`:13`）；黃健豪為混議題輪次，段落層級依據保留（前段工程會 7461-7714 不計、後段數位發展部/91APP 7715-7893 相關、命中「數位發展部」，`:11`）。漏報清單 0 筆、誤報清單 0 筆（`signal-denominator-1118.csv` `missed_reason`/`fp_reason` 全空）。
- 抑制清單 `suppressed-1118-degraded.csv:2-26` 共 25 筆，原因分布 {'role_chair': 21, 'role_unknown': 2, 'role_official': 1, 'invite_only': 1}；**dual_threshold_fail 實際 0 筆**（`run-metrics.json` `suppressed.dual_threshold_fail=0`）。

## 6. 測試結果（實際跑完整 1 套）
- 實跑指令：`/Users/wusen/Desktop/立法院直播專案/.venv/bin/python -m unittest discover -s tests`，**完整 1 套共 295 tests，OK（0 fail / 0 error / 0 skip）**（`test-results.txt:93` `Ran 295 tests`、`test-results.txt:95` `OK`；`run-metrics.json` `tests`）。本輪新增 `tests/test_task005_guards.py` 5 項守門/去重/數字/格式測試；未出現 004 只重跑部分 tests 卻寫全數口徑的問題。

## 7. 花費／回合（單一來源 `attempts.csv`，attempt 分開列、合計另列）
| attempt | turns | cost (US$) | 狀態 | 來源 |
|---|---|---|---|---|
| attempt1 | 51 | 0.1054 | 失敗（max-turns 51>50） | `attempts.csv:2` |
| attempt2 | 51 | 0.083968 | 失敗（max-turns 51>50） | `attempts.csv:3` |
| attempt3_current | — | — | 執行中（本報告產出時） | `attempts.csv:4` |
| total_settled | 102 | 0.189368 | 已結算 attempt1+attempt2 | `attempts.csv:5` |
- 004 不一致來源說明：004 STATUS/meta 寫累計 46 turns/US$0.0845，報告 attempt4 寫 35 turns/US$0.061716（只列單次 attempt），口徑混用；本輪改以 `attempts.csv` 同一份 CSV 產生上表，attempt1/2 分開、total_settled 另列（102 turns / US$0.189368，不含 attempt3_current）。attempt3_current 為本報告產出時仍在執行，最終結算以 bridge meta/STATUS 為準，不臆測未結算數字。

## 8. outbox 檔案索引
- `cards-1118-headline.md`
- `cards-91app.md`
- `cards-1118-rule-fallback.md`
- `attribution-1118-91app.csv`
- `no-response-classification.csv`
- `subject-scan.csv`
- `fact-check.csv`
- `dedup-gate-detail.csv`
- `signal-denominator-1118.csv`
- `suppressed-1118-degraded.csv`
- `timing.csv`
- `timing-1118-rule-fallback.csv`
- `timing-91app.csv`
- `notify-delay-1118.csv`
- `notify-delay-91app.csv`
- `test-results.txt`
- `attempts.csv`
- `run-metrics.json`

