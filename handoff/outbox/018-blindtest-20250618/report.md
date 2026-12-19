# 018 盲測：2025-06-18 交通委員會（數位發展部 AI 專題報告）

- 狀態：待評分（原始資料交 Muse；本報告不自評分）
- 任務開始：2026-12-19T19:25:11.828+08:00（1797679511828 ms）
- 正式回放開始／結束：2026-12-19T20:05:46.678+08:00（1797681946678 ms）／2026-12-19T20:15:21.364+08:00（1797682521364 ms）；耗時 574686 ms
- 報告完成：2026-12-19T20:16:16.456+08:00（1797682576456 ms）
- 任务分支：`handoff-task/018-blindtest-20250618`
- 使用程式碼：base `ceada7e` + 017a 摘錄修法 cherry-pick `e4787e4`、`b046b3b`、`8e43908`；最新 code commit `8e43908`（正式回放時 HEAD `44ce048`，僅多 outbox 草稿；本場未改程式碼）。main=`ceada7efc51fd7c527d00ee794b463649a1c274f`、origin/main=`ceada7efc51fd7c527d00ee794b463649a1c274f`，main 前後一致=True。
- 邊界：僅跑 2025-06-18 本場；未調參；未使用公報／事後名單作生產輸入；未啟動 Qwen4／llama-server；IVOD Meet 頁 21 段委員名單僅作姓名條候選名冊。
- 模型限制：structured 摘錄 Gemini 優先，429／失敗降本機 Ollama `qwen3.5:9b-mlx`；未使用 Qwen4。

## 執行設定（017a code 正式路徑全開）

- 場次：2025-06-18 立法院第11屆第3會期交通委員會第16次全體委員會議（邀請數位發展部部長黃彥男就「推動AI之產業發展政策」進行專題報告，並備質詢；會議錄影 08:30:15–12:52:00）。
- 音源：IVOD 完整影片 `16765`（`Meet=00769990395893276790`，300K HLS 1642 段 TS 合併），牆鐘起點 `08:30:15`。
- 影像：YouTube `wYGLShRyfOM` 720p（CNEWS 20250618，15136s），供姓名條 OCR 與牆鐘自動對齊。
- 姓名條 OCR：**開啟**（3 秒步進、左右直式姓名條＋牆鐘，名冊模糊比對＋60 秒持續一致投票；正式 `NameStripTracker` 3 秒網格預算後掛入正式管線）。取樣 **4937** 格；左命中 **1375**、右命中 **1943**、牆鐘命中 **3985**；校準 `calibrated=True`、結束時 `degraded=False`；自動對齊 `aligner_offset=897.0s`、`time_offset=-897.0s`。
- IVOD 發言名單：正式 `make_ivod_client_from_page` 嘗試 Demand 頁與 `Play/Full/300K/16765`；VOD 頁解析不到 `setStatusParm`，`ivod_enabled=False`，明示降級姓名條／唱名。另由 IVOD Meet 頁取得 21 段委員發言名單（何欣純、王鴻薇、游顥、廖先翔、魯明哲、葉元之、鍾佳濱、翁曉玲、張雅琳、黃健豪、劉書彬、葛如鈞、蔡其昌、邱若華、徐富癸、許智傑、林俊憲、陳素月、林國成、李昆澤、洪孟楷）作本場候選名冊；官員依 IVOD 事由「部長黃彥男」與任務說明「林宜敬為政務次長」，以場次 roster 傳入，未改 repo 名冊、未用現行名單寫死。
- 摘錄：structured **開啟**；Gemini 優先、429／失敗降本機 Ollama `qwen3.5:9b-mlx`；`official=黃彥男 部長`；主席未指定。
- 提醒卡輸出不外推 LINE/GChat（只產 DB／卡片原文／timing）。

## 回歸原始數據（不自評分）

- 段數：**1129**；未辨識：**72/1129 = 0.0638（6.38%）**。
- 提醒卡數：**28 張**；卡片來源分布：`{'LLM／Ollama（qwen3.5:9b-mlx）': 28}`；要點數分布：`{'5': 13, '4': 7, '3': 8}`。
- 一人一卡統計：本場 **28 張卡**；distinct labels **17**、max cards per label **7**、labels with >1 card **5**、**12/17 = 0.7059**；分布 `{'洪孟楷': 1, '李昆澤': 1, '林國成': 2, '陳素月': 1, '林俊憲': 1, '徐富癸': 7, '蔡其昌': 1, '葛如鈞': 1, '黃健豪': 3, '劉書彬': 2, '張雅琳': 1, '翁曉玲': 1, '魯明哲': 1, '葉元之': 1, '廖先翔': 1, '游顥': 1, '王鴻薇': 2}`。
- 輪次／抑制：committee_turns **41**（member_turns 39、carded_turns 28）；抑制 **44** 筆（明細見 `suppressed-0618.csv`）。
- 姓名條命中名單：左 `{'洪孟楷': 11, '李昆澤': 50, '林國成': 136, '陳素月': 58, '林俊憲': 74, '許智傑': 85, '徐富癸': 75, '邱若華': 25, '蔡其昌': 161, '葛如鈞': 1, '劉書彬': 1, '黃健豪': 176, '張雅琳': 51, '翁曉玲': 15, '葉元之': 71, '鍾佳濱': 23, '魯明哲': 166, '廖先翔': 16, '王鴻薇': 68, '何欣純': 112}`；右 `{'黃彥男': 1921, '林宜敬': 16, '王誠明': 5, '沈恆光': 1}`。
- 每卡摘錄來源與退回原因：

| # | 委員 | 來源 | 退回原因摘要 |
|---:|---|---|---|
| 1 | 洪孟楷 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 2 | 李昆澤 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 3 | 林國成 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 4 | 林國成 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 5 | 陳素月 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 6 | 林俊憲 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 7 | 徐富癸 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 8 | 徐富癸 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 9 | 徐富癸 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 10 | 徐富癸 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 11 | 徐富癸 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 12 | 蔡其昌 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 13 | 徐富癸 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 14 | 徐富癸 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 15 | 葛如鈞 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 16 | 黃健豪 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 17 | 劉書彬 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 18 | 黃健豪 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 19 | 劉書彬 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 20 | 黃健豪 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 21 | 張雅琳 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 22 | 翁曉玲 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 23 | 魯明哲 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 24 | 葉元之 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 25 | 廖先翔 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 26 | 游顥 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 27 | 王鴻薇 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |
| 28 | 王鴻薇 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama |

- 逾時次數：**1**（`Ollama 逾時` 1 次：重試 1、仍逾時 0；Gemini 429 28 次、Gemini 失敗列 28、Ollama 失敗列 0；LLM 來源列 {'ollama': 56}）。
- 主要回應空白卡：**5**（#6 林俊憲、#10 徐富癸、#12 蔡其昌、#15 葛如鈞、#16 黃健豪）。
- 跨卡標記：`7` 張卡有旗標（明細見 `cross-card-flags.csv`；若有亦列於卡片原文末尾）。
- `timing.csv`：**3500 列、完整 3500 列（完整率 1.0）**；動作分布 `{'identity': 1129, 'persist_segment': 1129, 'segment_process': 1129, 'turn_end': 28, 'structured': 28, 'persist_card': 28, 'notify': 28, 'merge_cards': 1}`；欄位含 `start_ms/end_ms/duration_ms/started_at/ended_at`，起訖 ISO 含毫秒、duration 全數相符。timing 完整率 **100.0%**。

## 異常與降級（明說）

1) IVOD 發言名單降級：正式 make_ivod_client_from_page 嘗試 Demand 頁與 Play/Full/300K/16765 兩頁皆解析不到 setStatusParm，ivod_enabled=false，依規格明示降級姓名條／唱名；另以 IVOD Meet 頁 21 段委員發言名單僅作姓名條候選名冊（未作公報／事後名單生產輸入）。
2) 摘錄來源分布：{"LLM／Ollama（qwen3.5:9b-mlx）": 28}；退回原因：{"Gemini 429→Ollama": 28}；LLM stderr 統計：{"gemini_429": 28, "gemini_fail_lines": 28, "ollama_timeout_lines": 1, "ollama_timeout_retry": 1, "ollama_timeout_final": 0, "ollama_fail_lines": 0, "source_lines": {"ollama": 56}, "timeout_count": 1}；未使用 Qwen4／llama-server。
3) 本場為 4h22m IVOD 完整音源重跑 ASR（Breeze-ASR-25-mlx-q8），非既有 DB 回放；ASR 與姓名條 OCR 以正式模組同一 3 秒網格分前段平行預算，再由正式 run_pipeline replay_segments 產出卡片（未改程式碼、未調參）。
4) 音源牆鐘起點 08:30:15；YouTube 影像 wYGLShRyfOM（15136s、720p）以牆鐘自動對齊（aligner_offset=897.0s、time_offset=-897.0s）。
5) 姓名條 OCR 自動牆鐘對齊：calibrated=True、結束時 degraded=False；取樣 4937 格、左命中 1375、右命中 1943、牆鐘命中 3985。
6) 本場官員採 IVOD 會議事由與任務說明（部長黃彥男、政務次長林宜敬），以場次 roster（data/runs/0618/session-legislators.yaml，由 repo 名冊＋IVOD 名單/事由產生）傳入；未修改 repo legislators.yaml、未用現行名單寫死。
7) 主要回應空白卡：#6 林俊憲、#10 徐富癸、#12 蔡其昌、#15 葛如鈞、#16 黃健豪（照實列出）。

## 每個動作起始／結束時間（毫秒）

| 動作 | start_ms | end_ms | duration_ms | started_at | ended_at | 明細 |
|---|---:|---:|---:|---|---|---|
| task_start_and_017a_precheck | 1797679511828 | 1797679591213 | 79385 | 2026-12-19T19:25:11.828+08:00 | 2026-12-19T19:26:31.213+08:00 | 讀取 018 任務／STATUS／repo 與 017a、017b 分支報告，確認 017a 摘錄修法程式碼可用（219eb61、22ceaed、81182e4），未改程式碼 |
| locate_source_metadata | 1797679591213 | 1797679742164 | 150951 | 2026-12-19T19:26:31.213+08:00 | 2026-12-19T19:29:02.164+08:00 | 查 IVOD Meet=00769990395893276790／完整影片 16765（08:30:15–12:52:00）與 YouTube wYGLShRyfOM（CNEWS 20250618 720p 15136s）；抓 IVOD Meet 21 段委員名單作姓名條候選名冊（非公報） |
| integrate_017a_code_cherrypick_e4787e4_b046b3b_8e43908 | 1797679742164 | 1797679765000 | 22836 | 2026-12-19T19:29:02.164+08:00 | 2026-12-19T19:29:25.000+08:00 | cherry-pick 017a 程式碼至 018 任務分支（不含 017a outbox）：e4787e4、b046b3b、8e43908；最新 code commit 8e43908 |
| download_ivod_audio | 1797679742164 | 1797679870016 | 127852 | 2026-12-19T19:29:02.164+08:00 | 2026-12-19T19:31:10.016+08:00 | 下載 IVOD 300K 音源（1642 段 TS 合併；約 15705s） |
| download_youtube_720p | 1797679742164 | 1797680222248 | 480084 | 2026-12-19T19:29:02.164+08:00 | 2026-12-19T19:37:02.248+08:00 | 下載 YouTube 720p 影像供姓名條 OCR 與牆鐘對齊 |
| write_draft_outbox_commit_44ce048 | 1797679834819 | 1797679853000 | 18181 | 2026-12-19T19:30:34.819+08:00 | 2026-12-19T19:30:53.000+08:00 | 第 20 turn 前寫出並 commit outbox 草稿（44ce048） |
| prepare_source | 1797681945591 | 1797681945605 | 14 | 2026-12-19T20:05:45.591+08:00 | 2026-12-19T20:05:45.605+08:00 | 初始化正式模組與 IVOD 名單嘗試（Demand/Full 兩頁皆無 setStatusParm，ivod_enabled=False）；official=黃彥男 部長；OCR cache=5046 格、strip_samples=4937、calibrated=True、aligner_offset=897.0 |
| asr_pass_breeze | 1797679912411 | 1797681942505 | 2030094 | 2026-12-19T19:31:52.411+08:00 | 2026-12-19T20:05:42.505+08:00 | main Transcriber(Breeze-ASR-25-mlx-q8)＋SileroStreamSegmenter 逐段轉錄（IVOD 16765；1129 段） |
| name_strip_ocr_precompute | 1797680224503 | 1797681189610 | 965107 | 2026-12-19T19:37:04.503+08:00 | 2026-12-19T19:53:09.610+08:00 | main ocr_strip_frame 同一 3 秒網格預算 5046 格 |
| run_production_replay | 1797681946678 | 1797682521364 | 574686 | 2026-12-19T20:05:46.678+08:00 | 2026-12-19T20:15:21.364+08:00 | 正式 run_pipeline replay：姓名條 OCR 3 秒序列掛入、IVOD 名單嘗試、structured 摘錄（Gemini 優先，429 降本機 Ollama qwen3.5:9b-mlx）、一人一卡／跨卡規則 |
| write_final_outbox | 1797682576456 | 1797682576456 | 0 | 2026-12-19T20:16:16.456+08:00 | 2026-12-19T20:16:16.456+08:00 | 彙整卡片原文、timing.csv、metrics、report、actions.csv 並 commit（outbox） |

逐段與每卡動作計時見 `timing.csv`（3500 列）；高階動作另存 `actions.csv`。

## 檔案索引

- `report.md`
- `cards-0618.md`（全 28 張卡原文）
- `cards-summary.csv`、`per-card-sources.csv`（每卡摘錄來源）
- `timing.csv`（3500 列，完整率 1.0）、`actions.csv`
- `run-metrics.json`、`turns-0618.csv`、`suppressed-0618.csv`、`cross-card-flags.csv`
