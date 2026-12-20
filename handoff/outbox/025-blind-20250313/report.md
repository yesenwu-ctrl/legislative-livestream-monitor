# 025 盲測：2025-03-13 交通委員會第2次全體委員會議（數位發展部部長黃彥男業務概況報告）

- 狀態：待評分（原始資料交 Muse；本報告不自評分）
- 任務開始：2026-12-20T13:51:54.350+08:00（1797745914350 ms）
- 正式回放開始／結束：2026-12-20T14:31:07.285+08:00（1797748267285 ms）／2026-12-20T14:35:39.525+08:00（1797748539525 ms）；耗時 272240 ms
- 報告完成：2026-12-20T14:35:42.873+08:00（1797748542873 ms）
- 任務分支：`handoff-task/025-blind-20250313`
- 使用程式碼：main `79a6868c25ca6c434d600b3728bb507cee69a25e`（未改 code、未調參）；main=`79a6868c25ca6c434d600b3728bb507cee69a25e`、origin/main=`79a6868c25ca6c434d600b3728bb507cee69a25e`，main 前後一致=True。
- 邊界：僅跑 2025-03-13 本場；盲測不改 code／不調參；未使用公報作輸入；未啟動 Qwen4／llama-server。
- 模型限制：structured 摘錄 Gemini 優先，429／失敗降本機 Ollama `qwen3.5:9b-mlx`；未使用 Qwen4。

## 執行設定（正式路徑全開）

- 場次：2025-03-13 立法院第11屆第3會期交通委員會第2次全體委員會議（邀請數位發展部部長黃彥男列席報告業務概況並備質詢；IVOD 16513 表定 08:30:15–12:36:00）。
- 音源／影像：IVOD 媒體主機 h264media01:443／h264media02 連線逾時，1M HLS 音源無法下載；**降級改以同場 YouTube CNEWS 完整直播存檔 `zEk8EFpDAUc` 720p 影像＋音源回放**，依牆鐘 overlay 對齊後裁切 0–14150s（會議結束段）；ASR 與姓名條 OCR 用同一時間軸。
- 姓名條 OCR：**開啟**（3 秒步進、左右直式姓名條＋牆鐘，名冊模糊比對＋60 秒持續一致投票；正式 `NameStripTracker` 3 秒網格預算後掛入正式管線）。取樣 **4657** 格；左命中 **1379**、右命中 **1071**、牆鐘命中 **2271**；校準 `calibrated=True`、結束時 `degraded=False`；`audio_wall_start=31274.0`、`aligner_offset=2.0s`、`time_offset=-2.0s`。
- IVOD 發言名單：**降級**（`ivod_enabled=False`）；正式嘗試 Demand/Meetvod 與 Play/Full/1M/16513、Play/Full/300K/16513，VOD 頁解析不到 `setStatusParm`，依規格明示降級姓名條／唱名。
- 摘錄：structured **開啟**；Gemini 優先、429／失敗降本機 Ollama `qwen3.5:9b-mlx`；`official=黃彥男 部長`；主席未指定；候選名冊沿用 repo 名冊＋本場官方官員（場次 roster，未改 repo 名冊）。
- 提醒卡輸出不外推 LINE/GChat（只產 DB／卡片原文／timing）。

## 回歸原始數據（不自評分）

- 段數：**1236**；未辨識：**45/1236 = 0.0364（3.64%）**。
- 提醒卡數：**17 張**；摘錄來源分布：`{'LLM／Ollama（qwen3.5:9b-mlx）': 17}`；要點數分布：`{'4': 6, '5': 11}`。
- 一人一卡統計：本場 **17 張卡**；distinct labels **15**、max cards per label **2**、labels with >1 card **2**、**13/15 = 0.8667**；分布 `{'洪孟楷': 1, '林國成': 2, '李昆澤': 1, '林俊憲': 1, '蔡其昌': 1, '魯明哲': 1, '陳素月': 1, '徐富癸': 1, '何欣純': 2, '廖先翔': 1, '黃健豪': 1, '許智傑': 1, '林楚茵': 1, '游顥': 1, '葛如鈞': 1}`。
- 假卡：**待評分方以公報答案鍵核對**（本報告不載入公報作輸入，不自行判定；程式無人工 extra 清單）。
- 漏卡：**待評分方以公報答案鍵核對**（照實提供 turns/suppressed/unidentified CSV 供核對）。
- 切刀數：committee_turns **31**（member_turns 31、carded_turns 20）；抑制 **54** 筆（明細見 `suppressed-0313.csv`）。
- 姓名條來源：同一場 YouTube 720p OCR 3 秒網格快取（4717 格），左 `{'洪孟楷': 61, '林國成': 206, '李昆澤': 80, '林俊憲': 39, '蔡其昌': 131, '魯明哲': 222, '陳素月': 157, '徐富癸': 89, '何欣純': 115, '邱若華': 9, '廖先翔': 1, '黃健豪': 155, '許智傑': 97, '葛如鈞': 17}`；右 `{'黃彥男': 1060, '蔡福隆': 3, '林俊秀': 7, '陳為祥': 1}`。
- 每卡摘錄來源／回應摘要與退回原因：

| # | 委員 | 來源 | 退回原因摘要 | 回應（角色:姓名(點數)） |
|---:|---|---|---|---|
| 1 | 洪孟楷 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(5) |
| 2 | 林國成 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(1) |
| 3 | 林國成 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(2) |
| 4 | 李昆澤 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(3) |
| 5 | 林俊憲 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(1) |
| 6 | 蔡其昌 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(5); 輔助:林俊秀(2) |
| 7 | 魯明哲 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(2) |
| 8 | 陳素月 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(3) |
| 9 | 徐富癸 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(6) |
| 10 | 何欣純 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(3) |
| 11 | 何欣純 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(5) |
| 12 | 廖先翔 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(2) |
| 13 | 黃健豪 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(5) |
| 14 | 許智傑 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(3) |
| 15 | 林楚茵 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(1) |
| 16 | 游顥 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(4) |
| 17 | 葛如鈞 | LLM／Ollama（qwen3.5:9b-mlx） | Gemini 429→Ollama | 主要:黃彥男(3) |

- 逾時次數：**0**（`Ollama 逾時` 0 次：重試 0、仍逾時 0；Gemini 429 17 次、Gemini 失敗列 17、Ollama 失敗列 0；LLM 來源列 {'ollama': 34}）。
- 主要回應空白卡：**0**。
- 跨卡標記：`0` 張卡有旗標（明細見 `cross-card-flags.csv`）。
- `timing.csv`：**3777 列、完整 3777 列（完整率 1.0）**；動作分布 `{'identity': 1236, 'persist_segment': 1236, 'segment_process': 1236, 'turn_end': 17, 'structured': 17, 'persist_card': 17, 'notify': 17, 'merge_cards': 1}`；欄位含 `start_ms/end_ms/duration_ms/started_at/ended_at`，起訖 ISO 含毫秒、duration 全數相符。timing 完整率 **100.0%**。

## 異常與降級（明說）

1) IVOD 發言名單降級：正式 make_ivod_client_from_page 嘗試 Demand/Meetvod、Play/Full/1M/16513、Play/Full/300K/16513，VOD 頁皆解析不到 setStatusParm，ivod_enabled=false，明示降級姓名條／唱名。
2) IVOD 媒體主機降級：h264media01.ly.gov.tw:443 與 h264media02 連線逾時，IVOD 1M HLS 音源無法下載；改以同場 YouTube CNEWS 完整直播存檔 zEk8EFpDAUc 之 720p 影像與音源回放（牆鐘 overlay 確認會議時段，裁切至 14150s；未使用公報作輸入）。
3) 摘錄來源分布：{"LLM／Ollama（qwen3.5:9b-mlx）": 17}；退回原因：{"Gemini 429→Ollama": 17}；LLM stderr 統計：{"gemini_429": 17, "gemini_fail_lines": 17, "ollama_timeout_lines": 0, "ollama_timeout_retry": 0, "ollama_timeout_final": 0, "ollama_fail_lines": 0, "source_lines": {"ollama": 34}, "timeout_count": 0}；未使用 Qwen4／llama-server。
4) 姓名條 OCR 自動牆鐘對齊：calibrated=True、結束時 degraded=False；取樣 4657 格、左命中 1379、右命中 1071、牆鐘命中 2271；audio_wall_start=31274.0、aligner_offset=2.0s、time_offset=-2.0s。
5) 本場官員採任務說明與 IVOD 事由（部長黃彥男、政務次長林宜敬、常務次長葉寧），以場次 roster（data/runs/0313/session-legislators.yaml）傳入；未修改 repo legislators.yaml。
6) 假卡／漏卡：本報告不載入公報作輸入或自評；照實提供全部卡片原文、turns/suppressed/unidentified CSV 供評分方以公報答案鍵核對（狀態待評分）。
7) 主要回應空白卡：0。

## 每個動作起始／結束時間（毫秒）

| 動作 | start_ms | end_ms | duration_ms | started_at | ended_at | 明細 |
|---|---:|---:|---:|---|---|---|
| task_start_and_inspect | 1797745914350 | 1797745950000 | 35650 | 2026-12-20T13:51:54.350+08:00 | 2026-12-20T13:52:30.000+08:00 | 讀 025 任務／前任 018/024 報告，確認正式路徑、盲測不改 code、公報只作評分答案鍵 |
| draft_outbox_and_commit_93e8f87 | 1797745914350 | 1797745950000 | 35650 | 2026-12-20T13:51:54.350+08:00 | 2026-12-20T13:52:30.000+08:00 | 第 20 turn 前建立 outbox 草稿 report.md／actions.csv／STATUS 並 commit 93e8f87 |
| locate_source_metadata | 1797745914350 | 1797745950913 | 36563 | 2026-12-20T13:51:54.350+08:00 | 2026-12-20T13:52:30.913+08:00 | 取得 IVOD 16513 metadata（交通委員會第2次全體委員會議，08:30:15–12:36:00，1M HLS）與 YouTube zEk8EFpDAUc（CNEWS 20250313 720p/16617s） |
| download_youtube_video_720p | 1797745950913 | 1797746214760 | 263847 | 2026-12-20T13:52:30.913+08:00 | 2026-12-20T13:56:54.760+08:00 | IVOD 媒體主機 h264media01:443 連線逾時不可用；改抓 YouTube CNEWS 完整直播存檔 720p 影像供姓名條 OCR |
| download_youtube_audio | 1797745950913 | 1797746285261 | 334348 | 2026-12-20T13:52:30.913+08:00 | 2026-12-20T13:58:05.261+08:00 | 因 IVOD 媒體主機逾時，改抓 YouTube 音源（m4a 16617s）作 ASR 來源；由牆鐘 overlay 確認會議對應時段 |
| trim_to_meeting_window | 1797746285261 | 1797746304870 | 19609 | 2026-12-20T13:58:05.261+08:00 | 2026-12-20T13:58:24.870+08:00 | 依牆鐘 overlay 裁切 YouTube 影音至 0–14150s（對齊 IVOD 12:36 會議結束，避開會後靜態段） |
| prepare_source | 1797748265336 | 1797748265349 | 13 | 2026-12-20T14:31:05.336+08:00 | 2026-12-20T14:31:05.349+08:00 | 初始化正式模組與 IVOD 名單嘗試（Demand/Play Full 1M/300K 皆無 setStatusParm，ivod_enabled=False）；official=黃彥男 部長；OCR cache=4717 格、strip_samples=4657、calibrated=True、aligner_offset=2.0、audio_wall_start=31274.0 |
| asr_pass_breeze | 1797746292495 | 1797747930938 | 1638443 | 2026-12-20T13:58:12.495+08:00 | 2026-12-20T14:25:30.938+08:00 | main Transcriber(Breeze-ASR-25-mlx-q8)＋SileroStreamSegmenter 逐段轉錄（1236 段） |
| name_strip_ocr_precompute | 1797746306216 | 1797746771872 | 465656 | 2026-12-20T13:58:26.216+08:00 | 2026-12-20T14:06:11.872+08:00 | main ocr_strip_frame 同一 3 秒網格預算 4717 格 |
| run_production_replay | 1797748267285 | 1797748539525 | 272240 | 2026-12-20T14:31:07.285+08:00 | 2026-12-20T14:35:39.525+08:00 | 正式 run_pipeline replay：姓名條 OCR 3 秒序列掛入、IVOD 名單嘗試、structured 摘錄（Gemini 優先，429／失敗降本機 Ollama qwen3.5:9b-mlx）、一人一卡／跨卡規則 |
| write_final_outbox | 1797748542873 | 1797748542873 | 0 | 2026-12-20T14:35:42.873+08:00 | 2026-12-20T14:35:42.873+08:00 | 彙整卡片原文、timing.csv、metrics、report、actions.csv 並 commit（outbox） |

逐段與每卡動作計時見 `timing.csv`（3777 列）；高階動作另存 `actions.csv`。

## 檔案索引

- `report.md`
- `cards-0313.md`（全 17 張卡原文）
- `cards-summary.csv`、`per-card-sources.csv`（每卡摘錄來源）
- `timing.csv`（3777 列，完整率 1.0）、`actions.csv`
- `run-metrics.json`、`turns-0313.csv`、`suppressed-0313.csv`、`unidentified-0313.csv`、`cross-card-flags.csv`
