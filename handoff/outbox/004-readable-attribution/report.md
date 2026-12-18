# 任務 004 回報：委員會修法第三輪（開 structured 摘錄＋受質詢人歸屬修正）

- 任務分支：`handoff-task/004-readable-attribution`；基底為 `handoff-task/002b-signal-readable`（已 fast-forward 繼承 002a/002b 修法）。
- 模型：Pi 用 opencode-go/glm-5.3 修 code；structs 摘錄 Gemini 優先，本輪 Gemini 實測 **HTTP 429 RESOURCE_EXHAUSTED (monthly spending cap)** 後自動退回本機 Ollama `qwen3.5:9b-mlx`；卡片與本報告皆明標來源與退回原因，未靜默降級。
- bridge 實際生效上限：**max_turns=50、max_cost=US$2、timeout=1800s**（依 bridge.log TASK START 21:07:20）。
- 驗證僅使用開發場：2026-11-18 交通委員會降級路徑（人工標註姓名條，非即時 OCR）與 91APP 基準；未使用盲測三場調參。

## 1. 可讀：headline 全部開 structured 摘錄
- 11/18 降級 headline 卡來源統計：{'LLM／Ollama（qwen3.5:9b-mlx）': 9}；91APP：{'LLM／Ollama（qwen3.5:9b-mlx）': 1}。
- structured 路徑：Gemini 429 → Ollama `qwen3.5:9b-mlx`；規則式僅另列 `cards-1118-rule-fallback.md` 作對照，不當 headline。
- LLM 輸出不足 3 點時明標「（原文要點不足）」；已停用 `ensure_key_facts`/`ensure_points_range` 以原始 ASR 長段補滿，並限制每點約 80 字、補標點、中文數字轉阿拉伯數字（通用量詞「一個/一次」保留中文）。
- headline 卡片原文：`cards-1118-headline.md`（9 張）；91APP：`cards-91app.md`（1 張）。

## 2. 身分／受質詢人歸屬
- 降級 headline：姓名條時段為 **人工標註姓名條（非即時 OCR）**，不稱即時成績。
- 語音段 651、未辨識 33、未辨識率 5.07%（≤10%）；一人一卡 9/9；相關 9/9 出卡，漏報 0、誤報 0。
- 未辨識段分類：角色不明（開場／官員報告／程序段）28、角色不明（委員回合內未定）1、唱名缺失（過場短句）4。
- 回應歸屬規則：官員名冊＋原文交接語/姓名職稱判定；新增 `clean_response_points` 移除委員問句、空話（「來請說明」）、與質詢句重疊、與其他受質詢人重複、混機關工程會段落；主要無回應明標「（本輪無主要受質詢人回應句）」。
- 逐卡主要／輔助回應句起訖秒數與說話者判定依據見 `attribution-1118-91app.csv`。

### headline 逐卡受質詢人
| 委員 | 起秒 | 受質詢人（主要／輔助） |
|---|---|---|
| 萬美玲 | 2168.544 | 主要 林宜敬 部長  |
| 洪孟楷 | 2676.576 | 主要 林宜敬 部長 ；輔助 蔡福隆 資通安全署署長 原文「請我們資通安全署署長」後接手（規則式） |
| 林俊憲 | 3784.384 | 主要 林宜敬 部長  |
| 許智傑 | 4709.056 | 主要 林宜敬 部長  |
| 邱若華 | 5315.296 | 主要 林宜敬 部長 ；輔助 林俊秀 數位產業署署長 01:29:11 原文「請教署長」後接手（規則式） |
| 賴士葆 | 6367.328 | 主要 林宜敬 部長  |
| 黃健豪 | 7461.632 | 主要 林宜敬 數位發展部部長  |
| 李昆澤 | 8329.664 | 主要 林宜敬 部長 ；輔助 林俊秀 署長 02:18:49 原文「請林署長」後接手（規則式） |
| 王安祥 | 8878.624 | 主要 林宜敬 部長 ；輔助 王誠明 數位政府司司長 02:29:37 原文「請司長」後接手（規則式） |
### 91APP 逐卡受質詢人
| 委員 | 起秒 | 受質詢人（主要／輔助） |
|---|---|---|
| 萬美玲 | 6895.0 | 主要 林宜敬 數位發展部部長 ；輔助 黃雅萍 數位產業署副署長 01:59:22 原文「請我們數產署副署長」後接手（規則式） |

- 自動檢查：回應句與質詢重點重疊 0 筆、跨受質詢人重複 0 筆（明細：overlap=[]；dup=[]）。

## 3. 事實：語意核對
- headline：核對 43 項、差異 0 筆 []；角色反轉 0。
- 規則式對照：核對 65 項、差異 0。
- 91APP：核對 11 項、差異 0 筆 []；基準檢查 {'1329': True, '480': True, '280': True, '10月16': True, '林宜敬': True, '黃雅萍': True}。
- 明細見 `fact-check.csv`。專有名詞校正由 `keywords.yaml` / `correction-glossary-breeze-20261218.yaml` 套用（例：蘇澳部/蘇阿布→數發部、樹正司→數位政府司、陳慶龍→陳清龍、9EAPP/19APP→91APP）。

## 4. 訊號：分母、相關性與抑制口徑一致
- 分母：11/18 公報發言時序 13 輪，其中本署相關 9 輪、工程會/非本署 4 輪；headline 出卡 9 張，漏報 **0**、誤報 **0**（明細 `signal-denominator-1118.csv`）。
- 相關性判定逐輪列依據（命中詞/議題）；黃健豪混議題輪次列段落層級相關性（前段工程會 7461–7714s 不相關，後段數發部/91APP 7715–7893s 相關）。
- `committee_suppressed` 共 25 筆：原因分布 {'role_chair': 21, 'role_unknown': 2, 'role_official': 1, 'invite_only': 1}。**dual_threshold_fail 實際 0 筆**（11/18 委員段只要關鍵詞命中即同時具議題/機關命中；角色非委員者記 role_*，進場短句記 invite_only）。002b 報告稱 dual_threshold_fail 的口徑已修正為本節實際分布，明細 `suppressed-1118-degraded.csv`。

## 5. 格式與時效
### timing.csv（逐段計時完整率 100%）
| 檔案 | 列數 | 完整列數 | 完整率 | 欄位數 | 動作統計 |
|---|---|---|---|---|---|
| timing.csv | 1989 | 1989 | 100.0% | 10 | {'identity': 651, 'persist_segment': 651, 'segment_process': 651, 'turn_end': 9, 'structured': 9, 'persist_card': 9, 'notify': 9} |
| timing-1118-rule-fallback.csv | 1989 | 1989 | 100.0% | 10 | {'identity': 651, 'persist_segment': 651, 'segment_process': 651, 'turn_end': 9, 'structured': 9, 'persist_card': 9, 'notify': 9} |
| timing-91app.csv | 133 | 133 | 100.0% | 10 | {'identity': 43, 'notify': 1, 'persist_card': 1, 'persist_segment': 43, 'segment_process': 43, 'structured': 1, 'turn_end': 1} |
- 欄位與 002b 一致：`action,start_ms,end_ms,duration_ms,source,start_sec,member,detail,started_at,ended_at`；每列 `duration_ms == end_ms-start_ms`、ISO 起訖與秒數無缺漏。
### 輪次結束→notify 延遲（回放壓縮，不得當直播證據）
| 場次/委員 | turn_end_sec | notify_at | delay_sec | structured_ms | clock_mode |
|---|---|---|---|---|---|
| 11/18 萬美玲 | 2648.832 | 2026-12-18T21:21:23.087 | 18.193 | 18190 | replay_compressed |
| 11/18 洪孟楷 | 3357.024 | 2026-12-18T21:21:38.740 | 15.565 | 15559 | replay_compressed |
| 11/18 林俊憲 | 4218.048 | 2026-12-18T21:21:58.175 | 19.248 | 19244 | replay_compressed |
| 11/18 許智傑 | 5278.560 | 2026-12-18T21:22:25.490 | 27.181 | 27176 | replay_compressed |
| 11/18 邱若華 | 5732.768 | 2026-12-18T21:22:40.085 | 14.518 | 14513 | replay_compressed |
| 11/18 賴士葆 | 6817.248 | 2026-12-18T21:23:00.769 | 20.529 | 20522 | replay_compressed |
| 11/18 黃健豪 | 7893.664 | 2026-12-18T21:25:16.575 | 135.717 | 135713 | replay_compressed |
| 11/18 李昆澤 | 8839.328 | 2026-12-18T21:25:41.305 | 24.605 | 24599 | replay_compressed |
| 11/18 王安祥 | 9141.088 | 2026-12-18T21:26:03.301 | 21.95 | 21945 | replay_compressed |
| 91APP 萬美玲 | 7419.000 | 2026-12-18T21:28:44.813 | 23.524 | 23522 | replay_compressed |

## 6. 測試結果
全套 unittest：290 tests（第一次全套 289 pass / 1 fail：test_pipeline_attaches_structured_and_current_segment_summary 因不足3點標記改附加最後一點；已修正為獨立標記點）。
修正後重跑該失敗測試＋test_committee_identity＋test_alert_format 共 28 tests OK；其餘 262 tests 第一次已 OK。


## 7. 花費／回合（attempt 分開列）
| attempt | turns | cost (US$) | 備註 |
|---|---|---|---|
| attempt1 | 51 | 0.1108 | 19:29 起，max-turns 51>50 終止 |
| attempt2 | 51 | 0.112 | 19:45 起，max-turns 51>50 終止 |
| attempt3 | 6 | 0.005558 | 20:37 起，timeout 1800s 終止 |
| 本次 attempt4 | 35 | 0.061716 | 21:07 起（bridge 實際 50 turns / US$2 / 1800s） |
| 合計 | 143 | 0.2901 | 以 bridge meta 最終值為準 |

## 8. 主要修改檔案
- `monitor/alert_format.py`：LLM 不再以原始 ASR 補點、每點限長/標點、受質詢人回應句歸屬清理（委員問句/空話/重複/無回應標記/跨機關過濾）、prompt 強化。
- `monitor/pipeline.py`：混機關輪次只取本署相關段落進 structured/guard；保留 002b timing/notify。
- `tests/`：新增/維持歸屬與格式回歸（待最終全套測試補列）。
