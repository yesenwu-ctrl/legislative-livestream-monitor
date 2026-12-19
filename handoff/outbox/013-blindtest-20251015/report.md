# 013 盲測第二場：2025-10-15 交通委員會（數位發展部業務報告質詢）

- 狀態：待評分（原始資料交 Muse；本報告不自評分）
- 任務開始：2026-12-19T13:10:31.233+08:00（1797657031233 ms）
- 正式回放開始／結束：2026-12-19T13:48:58.085+08:00（1797659338085 ms）／2026-12-19T13:54:33.796+08:00（1797659673796 ms）；耗時 335711 ms
- 報告完成：2026-12-19T13:54:36.130+08:00（1797659676130 ms）
- main commit：`66189dc9157f4e1cb0a8a849a6f96335a210332b`（`origin/main`=`66189dc9157f4e1cb0a8a849a6f96335a210332b`；含 010 修法 merge `66189dc`，`3bcb0f8` 為 ancestor；main 樹無 `handoff/`；本輪未改 main，前後一致=True）
- 邊界：僅跑本場；未調參；未使用公報／事後名單作生產輸入；未啟動 Qwen4／llama-server；未把內部判斷寫進公開 repo。

## 執行設定（main 66189dc 正式路徑全開）

- 場次：2025-10-15 立法院第11屆第4會期交通委員會第3次全體委員會議（邀請數位發展部部長林宜敬列席報告業務概況，並備質詢；會議期間 08:40:46–13:21:00）。
- 音源：IVOD 完整影片 `16948`（`https://ivod.ly.gov.tw/Play/Full/300K/16948`，300K HLS 1682 段 TS，合併後 16,814s），牆鐘起點 `08:40:46`。
- 影像：YouTube `MdCyV7zm-E0` 720p（`https://www.youtube.com/watch?v=MdCyV7zm-E0`，1.49GiB，15,819s），畫面沿用國會頻道左右姓名條與牆鐘，供姓名條 OCR 與牆鐘自動對齊。
- 姓名條 OCR：**開啟**（3 秒步進、左右直式姓名條＋牆鐘，tesseract chi_tra_vert/eng，名冊模糊比對＋60 秒持續一致投票；以同一 main `NameStripTracker` 3 秒網格預算後掛入正式管線）。取樣 **5048** 格；左命中 **1023**、右命中 **1248**、牆鐘命中 **2997**；校準 `calibrated=True`、結束時 `degraded=False`；自動對齊 `aligner_offset=1673.0s`、`time_offset=-1673.0s`。
- IVOD 發言名單：**已以正式 `--ivod-page` 介面嘗試** `https://ivod.ly.gov.tw/Play/Full/300K/16948`；該頁為 VOD 回放，解析不到 `setStatusParm`，helper 明示降級姓名條／唱名，`ivod_enabled=false`（明說，未靜默）。
- 摘錄：structured **開啟**；依任務模型限制使用本機 Ollama `qwen3.5:9b-mlx`（未啟動 llama-server／Qwen4；Gemini 金鑰於本場執行環境停用）。主席：未由事前資料指定（CLI 未帶 `--chair`）；`official=林宜敬 部長`（IVOD 會議事由）。名冊 `legislators.yaml` 未改（未為本場調參／補名單）。
- 提醒卡輸出不外推 LINE/GChat（同前幾輪回歸，只產 DB／卡片原文／timing）。

## 回歸原始數據（不自評分）

- 段數：**1170**；未辨識：**206/1170 = 0.1761（17.61%）**。
- 提醒卡數：**20 張**；卡片來源分布：`{'LLM／Ollama（qwen3.5:9b-mlx）': 20}`；要點數分布：`{'5': 5, '4': 11, '3': 4}`。
- 一人一卡統計：本場 **20 張卡**；distinct labels **12**、max cards per label **5**、labels with >1 card **4**、**8/12 = 0.6667**；分布 `{'蔡其昌': 5, '魯明哲': 3, '何欣純': 1, '林俊憲': 2, '葛如鈞': 1, '陳雪生': 2, '廖先翔': 1, '邱若華': 1, '黃健豪': 1, '郭國文': 1, '羅美玲': 1, '游顥': 1}`。
- 輪次／抑制：committee_turns **38**（member_turns 38、carded_turns 20）；抑制 **70** 筆（明細見 `suppressed-1015.csv`）。
- 姓名條命中名單：左 `{'陳雪生': 110, '洪孟楷': 36, '許智傑': 59, '陳素月': 129, '徐富癸': 128, '魯明哲': 158, '何欣純': 114, '林俊憲': 54, '李昆澤': 74, '邱若華': 5, '萬美玲': 4, '黃健豪': 133, '游顥': 19}`；右 `{'林宜敬': 1224, '王誠明': 4, '沈恆光': 1, '蔡福隆': 19}`。
- 跨卡標記：`0` 張卡有旗標（明細見 `cross-card-flags.csv`；若有亦列於卡片原文末尾）。
- `timing.csv`：**3590 列、完整 3590 列（完整率 1.0）**；動作分布 `{'identity': 1170, 'persist_segment': 1170, 'segment_process': 1170, 'turn_end': 20, 'structured': 20, 'persist_card': 20, 'notify': 20}`；欄位含 `start_ms/end_ms/duration_ms/started_at/ended_at`，起訖 ISO 含毫秒、duration 全數相符。逐段完整率 **100.0%**。

## 異常與降級（明說）

1) IVOD 發言名單降級：此場為 VOD 回放，正式 --ivod-page 嘗試 https://ivod.ly.gov.tw/Play/Full/300K/16948 解析不到 setStatusParm，ivod_enabled=false，依規格降級姓名條／唱名。
2) 摘錄來源分布：{"LLM／Ollama（qwen3.5:9b-mlx）": 20}；退回原因：{"Gemini：GEMINI_API_KEY 未設…": 20}；未啟動 llama-server／Qwen4，摘錄依任務模型限制使用本機 Ollama qwen3.5:9b-mlx。
3) 本場為 4h40m IVOD 完整音源重跑 ASR（Breeze-ASR-25-mlx-q8），非既有 DB 回放；ASR 與姓名條 OCR 以同一 main 模組同一 3 秒網格分前段平行預算，再由正式 run_pipeline replay_segments 產出卡片（未改 main 程式碼、未調參）。
4) 音源牆鐘起點 08:40:46；YouTube 影像為 CNEWS 完整直播存檔 MdCyV7zm-E0（15819s、720p，畫面沿用國會頻道左右直式姓名條與牆鐘 overlay），以牆鐘自動對齊（aligner_offset=1673.0s、time_offset=-1673.0s）。
5) 姓名條 OCR 自動牆鐘對齊：calibrated=True、結束時 degraded=False；取樣 5048 格、左命中 1023、右命中 1248、牆鐘命中 2997。
6) 名冊未為本場調參／補名單；official=林宜敬 部長（IVOD 會議事由）。

## 每個動作起始／結束時間（毫秒）

| 動作 | start_ms | end_ms | duration_ms | started_at | ended_at | 明細 |
|---|---:|---:|---:|---|---|---|
| task_start_precheck | 1797657031233 | 1797657060000 | 28767 | 2026-12-19T13:10:31.233+08:00 | 2026-12-19T13:11:00.000+08:00 | 讀取 013 任務、STATUS、main commit 與 010 修法合併狀態 |
| precheck_main_contains_010 | 1797657060000 | 1797657120000 | 60000 | 2026-12-19T13:11:00.000+08:00 | 2026-12-19T13:12:00.000+08:00 | 確認 main=origin/main=66189dc9157f4e1cb0a8a849a6f96335a210332b，3bcb0f8 為 ancestor，main 樹無 handoff/ |
| locate_source_metadata | 1797657120000 | 1797657256300 | 136300 | 2026-12-19T13:12:00.000+08:00 | 2026-12-19T13:14:16.300+08:00 | 查 IVOD 2025-10-15 交通委員會第3次全體委員會議完整影片 16948（音源 IVOD 300K m3u8、牆鐘起點 08:40:46）與 YouTube MdCyV7zm-E0（720p 影像，姓名條 OCR）；未使用公報／事後名單作生產輸入 |
| download_ivod_audio | 1797657256300 | 1797657387117 | 130817 | 2026-12-19T13:14:16.300+08:00 | 2026-12-19T13:16:27.117+08:00 | 下載 IVOD 300K 音源（1682 段 TS 平行抓取後合併；16814s） |
| download_youtube_720p | 1797657256300 | 1797657477102 | 220802 | 2026-12-19T13:14:16.300+08:00 | 2026-12-19T13:17:57.102+08:00 | 下載 YouTube 720p 影像供姓名條 OCR（15819s，1.49GiB） |
| write_draft_outbox_commit_c915ef5 | 1797657265699 | 1797657277000 | 11301 | 2026-12-19T13:14:25.699+08:00 | 2026-12-19T13:14:37.000+08:00 | 第 30 turn 前寫出並 commit 可評分 outbox 草稿（c915ef5） |
| prepare_source | 1797659337604 | 1797659337613 | 9 | 2026-12-19T13:48:57.604+08:00 | 2026-12-19T13:48:57.613+08:00 | 初始化正式 main 模組與 IVOD 名單嘗試；official=林宜敬 部長；OCR cache=5273 格、strip_samples=5048、calibrated=True、aligner_offset=1673.0 |
| asr_pass_breeze | 1797657388696 | 1797659336631 | 1947935 | 2026-12-19T13:16:28.696+08:00 | 2026-12-19T13:48:56.631+08:00 | 第一前段：main Transcriber(Breeze-ASR-25-mlx-q8)＋SileroStreamSegmenter 逐段轉錄（音源 IVOD 16948；1170 段） |
| name_strip_ocr_precompute | 1797657477477 | 1797658219871 | 742394 | 2026-12-19T13:17:57.477+08:00 | 2026-12-19T13:30:19.871+08:00 | 第一前段：main ocr_strip_frame 同一 3 秒網格平行預算 5273 格 |
| run_production_replay | 1797659338085 | 1797659673796 | 335711 | 2026-12-19T13:48:58.085+08:00 | 2026-12-19T13:54:33.796+08:00 | 正式 run_pipeline replay：姓名條 OCR 3 秒序列掛入、IVOD 名單嘗試、structured 摘錄（本機 Ollama qwen3.5:9b-mlx）、一人一卡／跨卡規則；IVOD VOD 降級 |
| write_final_outbox | 1797659676130 | 1797659676130 | 0 | 2026-12-19T13:54:36.130+08:00 | 2026-12-19T13:54:36.130+08:00 | 彙整卡片原文、timing.csv、metrics、report、actions.csv 並 commit（outbox） |

逐段與每卡動作計時見 `timing.csv`（3590 列）；高階動作另存 `actions.csv`。

## 檔案索引

- `report.md`
- `cards-1015.md`（全 20 張卡原文）
- `timing.csv`（3590 列，完整率 1.0）、`actions.csv`
- `run-metrics.json`、`turns-1015.csv`、`suppressed-1015.csv`、`cross-card-flags.csv`
