# 任務 002b 回報：委員會修法第二半（訊號分母＋可讀證據＋身分降級路徑）

- 任務分支：`handoff-task/002b-signal-readable`（worktree `/Users/wusen/agent-bridge/worktrees/002b-signal-readable`）
- 基準 commit：`9a76590`；本任務未 push main、未改 CI、未安裝新套件、未寫入金鑰。
- 產出時間：2026-12-18（Asia/Taipei）。
- 模型：Pi `opencode-go/glm-5.3` 修 code；摘錄本機 Ollama `qwen3.5:9b-mlx`。Gemini 首選但本次回傳 **HTTP 429 RESOURCE_EXHAUSTED（monthly spending cap）**，已自動退回 Ollama；91APP 卡片與本報告皆明標「LLM／Ollama（qwen3.5:9b-mlx）」與 Gemini 429 退回原因，未靜默降級。
- **bridge 實際生效上限：`max_turns=80`、`max_cost=US$2`、`timeout=3600s`**（`bridge.log` 18:12 TASK START 與本 task 啟動參數一致；000-bridge-limits 已修正上限解析）。
- 驗證場次僅用開發場：2026-11-18 交通委員會回放、91APP 基準（未使用盲測三場 2026-03-18／04-08／10-28 調參）。

## 1. 訊號分母（漏報／誤報）

### 1.1 誤報雙門檻＋每輪必出卡＋抑制
- 正式 `run_pipeline` 路徑保留雙門檻：角色＝委員，且 tier1／tier2 議題或機關詞命中；未達門檻寫入 `committee_suppressed`（reason=`dual_threshold_fail`）。
- 每輪（同委員回合）合併為 1 張卡；另加：主席程序段／請官員回答不得誤判委員、只有「有請部長／署長」的進場短句不得出卡（`invite_only`）、主席本人實質質詢仍可出卡。
- 11/18 全部質詢輪次分母＝公報發言時序 **13 輪**（其中與本署／數位發展部相關 **9 輪**，工程會 4 輪）。

### 1.2 全部質詢輪次清單與出卡對照（分母）
| 委員 | 起訖秒數 | 與本署相關 | 降級路徑出卡 | 純ASR出卡 | 模擬IVOD出卡 |
|---|---|---|---|---|---|
| 萬美玲 | 2210–2716 | 是 | 是 | 是 | 是 |
| 洪孟楷 | 2727–3460 | 是 | 是 | 是 | 是 |
| 陳清龍 | 3470–3750 | 否 | 否 | 否 | 否 |
| 林俊憲 | 3807–4261 | 是 | 是 | 是 | 是 |
| 徐富癸 | 4287–4689 | 否 | 否 | 否 | 否 |
| 許智傑 | 4707–5256 | 是 | 是 | 是 | 是 |
| 邱若華 | 5307–5802 | 是 | 是 | 是 | 是 |
| 魯明哲 | 5817–6366 | 否 | 否 | 否 | 否 |
| 賴士葆 | 6387–6878 | 是 | 是 | 是 | 是 |
| 黃健豪 | 7467–7867 | 是 | 是 | 是 | 是 |
| 游顥 | 7947–8275 | 否 | 否 | 否 | 否 |
| 李昆澤 | 8367–8823 | 是 | 是 | 是 | 是 |
| 王安祥 | 8907–9212 | 是 | 是 | 是 | 是 |

- 降級路徑（headline，姓名條 60 秒一致＞主席唱名，無公報）：相關 9 輪／實際出卡 9 張（9 人各 1 張）；**漏報 0 輪、誤報 0 張**。
- 純 ASR 無姓名條：相關 9 輪／出卡 9 張；漏報 0 輪、誤報 0 張。
- 模擬 IVOD（公報輔助，另列不作正式直播成績）：相關 9 輪／出卡 9 張；漏報 0 輪、誤報 0 張。
- 漏報清單：無（0 筆）。誤報清單：無（0 筆）。明細見 `signal-denominator-1118.csv`。

### 1.3 抑制段（committee_suppressed）抽查
- 降級路徑 `committee_suppressed` 共 25 筆；原因分布：{'role_chair': 21, 'role_unknown': 2, 'role_official': 1, 'invite_only': 1}。
- 抽查結論：全數為主席程序段／官員報告／未辨識段或 `invite_only`（例如 5302s「好謝謝主席有請數位產業署林俊秀署長」只有進場句、無質詢內容，已抑制而不單獨出卡）；無「委員實質質詢被抑制」案例。完整清單見 `suppressed-1118-degraded.csv`。

## 2. 可讀：要點 3–5 點＋卡片原文
- 規則式 fallback 以 `rule_points` 產生 3–5 點；原文不足才在末點標「（原文要點不足）」，不灌水；LLM 路徑共用 `ensure_points_range`（補句只取含焦點關鍵詞原文句）。
| 路徑 | 卡數 | 要點點數分布 | 受質詢人數分布 |
|---|---|---|---|
| 11/18 降級（規則式 9 卡） | 9 | {5: 9} | {1: 4, 2: 5} |
| 11/18 純 ASR（規則式 9 卡） | 9 | {5: 9} | {1: 4, 2: 5} |
| 11/18 模擬 IVOD（規則式 9 卡） | 9 | {4: 1, 5: 8} | {1: 3, 2: 6} |
| 91APP（LLM／Ollama 1 卡） | 1 | {5: 1} | {2: 1} |
- 本輪全部 28 張卡皆在 3–5 點（降級 9/9 為 5 點、純 ASR 9/9 為 5 點、模擬 IVOD 8 張 5 點＋1 張 4 點、91APP 1 張 5 點），無 1–3 點未說明案例。
- **outbox 全部卡片原文**（每張含 points、主要／輔助受質詢人與來源標記）：
  - `cards-1118-degraded.md`（headline 降級路徑 9 張）
  - `cards-1118-raw-asr.md`（純 ASR 9 張）
  - `cards-1118-simulated-ivod.md`（模擬 IVOD（公報輔助）9 張）
  - `cards-91app.md`（91APP 基準 1 張，LLM／Ollama＋Gemini 429 退回原因）

## 3. 身分：降級路徑 vs 模擬 IVOD（分開列）
| 路徑 | 語音段 | 未辨識段 | 未辨識率 | 出卡數 | 一人一卡率 | 備註 |
|---|---|---|---|---|---|---|
| **降級路徑（headline）**：無公報模擬；姓名條 60 秒一致＞主席唱名（姓名條時段由 11/18 錄影逐字稿問答段落人工標註，未讀公報 JSON） | 651 | 33 | 5.07% | 9 | 9/9 = 100% | 達 ≤10% 目標 |
| 純 ASR 無姓名條（補充） | 651 | 33 | 5.07% | 9 | 9/9 = 100% | 回合續行修正後同達 ≤10% |
| 模擬 IVOD（公報輔助，另列；不作正式直播成績） | 470 | 5 | 1.06% | 9 | 9/9 = 100% | 僅供對照，不列入 headline |

**降級路徑未辨識段失敗分類（33 段）**：
| 分類 | 數量 |
|---|---|
| 角色不明（開場／官員報告／程序段） | 28 |
| 角色不明（委員回合內未定） | 1 |
| 唱名缺失（過場短句，未進入委員回合） | 4 |
- 對應要求三分類：角色不明（開場／官員報告／程序段＋委員回合內未定）＝29 段；唱名缺失（過場短句）＝4 段；姓名條缺失（委員回合內）＝0 段。
- 純 ASR 未辨識 33 段分類：{"角色不明（開場／官員報告／程序段）": 28, "角色不明（委員回合內未定）": 3, "唱名缺失（過場短句，未進入委員回合）": 2}。

**詞彙表 Breeze 逐字稿重挖**：新增 **24 條**（`correction-glossary-breeze-20261218.yaml`，同步 `keywords.yaml` corrections）：
- 2026-12-16 經濟委員會 Breeze-ASR（`data/db/1216-經濟.db`，1,720 段）：12 條（林楚英→林楚茵等 6 人名、投資底減/低減→投資抵減等 6 法制詞）。
- 2026-11-18 交通委員會 Breeze 抽樣（3700–4270s、5280–5810s）：9 條（陳慶龍→陳清龍、蘇澳部→數發部、定期化契約→定型化契約等）。
- 2026-11-18 交通委員會 ASR 降級觀察：3 條（蘇阿布→數發部、樹正司→數位政府司、邱樂華→邱若華）。

## 4. 事實：全卡核對（不只 91APP）
| 路徑 | 卡數 | 數字／日期核對項數 | 人名核對項數 | 差異數 | 角色反轉數 | 受質詢人異常數 |
|---|---|---|---|---|---|---|
| 11/18 降級 9 卡 | 9 | 110 | 15 | 0 | 0 | 0 |
| 11/18 純 ASR 9 卡 | 9 | 110 | 15 | 0 | 0 | 0 |
| 11/18 模擬 IVOD 9 卡 | 9 | 175 | 15 | 0 | 0 | 0 |
| 91APP 1 卡 | 1 | 21 | 2 | 0 | 0 | 0 |
- 核對方式：逐卡取該輪逐字稿原文，檢查卡內所有數字／日期 token 是否出現於原文（容許千分位與「號／日」等價）、委員人名是否與原文／名冊一致、官員人名是否在官員名冊且無委員列受質詢人；時間戳 `[HH:MM:SS]` 先排除不列入事實 token。
- 差異明細：降級 []；純 ASR []；模擬 IVOD []；91APP []。角色反轉（部長回答歸委員／委員列受質詢人）全部為 **0**。
- **主要／輔助受質詢人逐卡核對**：
| 路徑 | 委員 | 起秒 | 受質詢人（主要／輔助） |
|---|---|---|---|
| 11/18 降級 | 萬美玲 | 2168.5 | 主要 林宜敬 部長 |
| 11/18 降級 | 洪孟楷 | 2676.6 | 主要 林宜敬 部長；輔助 蔡福隆 署長 47:27 原文「請我們資通安全署署長」後接手（規則式） |
| 11/18 降級 | 林俊憲 | 3784.4 | 主要 林宜敬 部長 |
| 11/18 降級 | 許智傑 | 4709.1 | 主要 林宜敬 部長 |
| 11/18 降級 | 邱若華 | 5315.3 | 主要 林宜敬 部長；輔助 林俊秀 署長 01:29:11 原文「請教署長」後接手（規則式） |
| 11/18 降級 | 賴士葆 | 6367.3 | 主要 林宜敬 部長；輔助 林俊秀 署長 01:49:43 原文「請署長」後接手（規則式） |
| 11/18 降級 | 黃健豪 | 7461.6 | 主要 林宜敬 部長 |
| 11/18 降級 | 李昆澤 | 8329.7 | 主要 林宜敬 部長；輔助 林俊秀 署長 02:18:49 原文「請林署長」後接手（規則式） |
| 11/18 降級 | 王安祥 | 8878.6 | 主要 林宜敬 部長；輔助 王誠明 數位政府司司長 02:29:37 原文「請司長」後接手（規則式） |
| 91APP | 萬美玲 | 6895.0 | 主要 林宜敬 部長；輔助 黃雅萍 副署長 01:59:22 原文「請我們數產署副署長」後接手（規則式） |
- **91APP 基準回歸**：1329=✓、480=✓、280=✓、10月16=✓、林宜敬=✓、黃雅萍=✓；事實差異 **0**。91APP structured 耗時 **12,822 ms（12.82 秒，<120 秒）**。

## 5. 格式與時效：timing.csv 與 notify 延遲
| 檔案 | 列數 | 完整列數 | 完整率 | 欄位數 | 動作統計 |
|---|---|---|---|---|---|
| timing.csv | 1989 | 1989 | 100.0% | 10 | {'identity': 651, 'persist_segment': 651, 'segment_process': 651, 'turn_end': 9, 'structured': 9, 'persist_card': 9, 'notify': 9} |
| timing-1118-raw-asr.csv | 1989 | 1989 | 100.0% | 10 | {'identity': 651, 'persist_segment': 651, 'segment_process': 651, 'turn_end': 9, 'structured': 9, 'persist_card': 9, 'notify': 9} |
| timing-1118-ivod.csv | 1538 | 1538 | 100.0% | 10 | {'ivod_poll': 92, 'identity': 470, 'persist_segment': 470, 'segment_process': 470, 'turn_end': 9, 'structured': 9, 'persist_card': 9, 'notify': 9} |
| timing-91app.csv | 133 | 133 | 100.0% | 10 | {'identity': 43, 'persist_segment': 43, 'segment_process': 43, 'turn_end': 1, 'structured': 1, 'persist_card': 1, 'notify': 1} |
- 四個 timing 檔欄位完全一致：`action,start_ms,end_ms,duration_ms,source,start_sec,member,detail,started_at,ended_at`；每列 `duration_ms == end_ms - start_ms` 且 ISO `started_at/ended_at` 無缺漏（100%）。
- **輪次結束→notify 延遲**（`notify-delay-1118.csv`、`notify-delay-91app.csv`；timing notify 列 detail 也含 `turn_end_sec`、`delay_ms`、`mode`）：
| 場次 | 委員 | 質詢結束秒 | notify 時間（ISO） | 延遲秒 | structured ms | clock_mode | 檔案 |
|---|---|---|---|---|---|---|---|
| 11/18（降級 headline） | 萬美玲 | 2648.832 | 2026-12-18T18:20:43.352 | 0.002 | 2 | replay_compressed | notify-delay-1118.csv |
| 11/18（降級 headline） | 洪孟楷 | 3357.024 | 2026-12-18T18:20:43.412 | 0.003 | 2 | replay_compressed | notify-delay-1118.csv |
| 11/18（降級 headline） | 林俊憲 | 4218.048 | 2026-12-18T18:20:43.536 | 0.002 | 2 | replay_compressed | notify-delay-1118.csv |
| 11/18（降級 headline） | 許智傑 | 5278.560 | 2026-12-18T18:20:43.625 | 0.002 | 1 | replay_compressed | notify-delay-1118.csv |
| 11/18（降級 headline） | 邱若華 | 5732.768 | 2026-12-18T18:20:43.672 | 0.002 | 1 | replay_compressed | notify-delay-1118.csv |
| 11/18（降級 headline） | 賴士葆 | 6817.248 | 2026-12-18T18:20:43.782 | 0.002 | 1 | replay_compressed | notify-delay-1118.csv |
| 11/18（降級 headline） | 黃健豪 | 7893.664 | 2026-12-18T18:20:43.830 | 0.002 | 1 | replay_compressed | notify-delay-1118.csv |
| 11/18（降級 headline） | 李昆澤 | 8839.328 | 2026-12-18T18:20:43.910 | 0.002 | 1 | replay_compressed | notify-delay-1118.csv |
| 11/18（降級 headline） | 王安祥 | 9141.088 | 2026-12-18T18:20:43.935 | 0.002 | 1 | replay_compressed | notify-delay-1118.csv |
| 91APP | 萬美玲 | 7419.000 | 2026-12-18T18:20:57.448 | 12.824 | 12822 | replay_compressed | notify-delay-91app.csv |
- 11/18 與 91APP 回放皆為 `clock_mode=replay_compressed`，延遲趨近 0 秒是 **回放壓縮時間，不得當直播延遲證據**；CSV 與本報告已明標。91APP structured 實際耗時 12,822 ms（12.82 秒 < 120 秒）。

## 6. 測試結果
- 全套：`Ran 290 tests ... OK`（含新增：中文數字還原＋錯誤摘要刪除、回合內未辨識段沿用委員；既有 288 測試全過）。
- 驗證腳本輸出檔：`results3.json` 之 metrics 均由正式 `run_pipeline`（`--replay-db` 等價路徑）產出；outbox 附 cards、timing、notify-delay、signal-denominator、suppressed 清單。

## 7. 花費／回合（attempt 分開列）
| attempt | turns | cost (US$) | 備註 |
|---|---|---|---|
| 本次 attempt1（18:12 起，80 turns／US$2／3600s） | 41 | 0.064214 | bridge 實際 80 turns / US$2 / 3600s |
| 合計 | 41 | 0.064214 | 本次執行單一 attempt |
- 本次為 18:12 依 bridge 新解析上限（80 turns／US$2／3600s）啟動之 attempt1；回合與金額取自本次 pi-events log，最終以 bridge meta 為準。先前 15:38／17:10 兩次重跑紀錄已由 000-bridge-limits 重新排入，不列入本次上限。

## 8. 主要修改檔案
- `monitor/pipeline.py`：主席程序／交接句抑制（避免誤出程序卡、切斷委員回合）、進場短句不出卡、回合內 role=unknown 沿用進行中委員（降級未辨識 5.07%）、notify 延遲欄位、來源標記 persist。
- `monitor/alert_format.py`：規則式 3–5 點與「原文要點不足」標記、要點補句焦點過濾、主輔助受質詢人規則補齊與錯誤官員過濾、中文數字轉阿拉伯數字供事實核對（91APP 四十八萬→48萬會被護欄刪除，不靜默保留錯值）、Gemini／Ollama 退回原因明標。
- `monitor/extract.py`：唱名寬鬆解析與主席請官員回歸主席（符合既有測試）。
- `monitor/storage.py`：alerts 新增 `structured_source`／`fallback_reason`（含 migration）。
- `monitor/timing.py`：ISO `started_at`／`ended_at` 與毫秒起訖。
- `keywords.yaml`、`correction-glossary-breeze-20261218.yaml`：Breeze 逐字稿重挖 24 條。
- `tests/test_monitor.py`、`tests/test_alert_format.py`、`tests/test_committee_identity.py`：3–5 點、中文數字事實、回合續行身分回歸測試。
