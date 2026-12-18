# 007 盲測第二輪報告

- 起始 commit：`9a7659069e4407df65f8b8a4ff822f4b0fb0ec37`（跑前工作樹乾淨；三場期間未改 repo code）
- 任務分支：`handoff-task/007-blindtest-2`；任務開始：2026-12-19T00:12:35.375+08:00（1797610355375 ms）；報告完成：2026-12-19T01:10:18.864+08:00（1797613818864 ms）
- 盲測規則：未用 `--no-screen-id`；未使用公報/新聞/事後發言名單調參或產卡；會前僅用 IVOD Demand 事由/會議名稱（擷取時間 2026-12-19T00:16:11.958+08:00，來源 `https://ivod.ly.gov.tw/Demand/ListCommittee/ListVideo/9/<date>?page=1`、`Play/Full/300K/<vid>`）與 repo 名冊快照。即時雲端只送公開質詢文字；本輪 Gemini 全 429 → Ollama `qwen3.5:9b-mlx` → 規則式。

## 執行結果總表
| 場次 | 狀態 | 卡數 | 未辨識率 | 主席卡 | 具名委員卡 | 逐段 timing 完整率 | 回放時間/等效 |
|---|---|---:|---:|---:|---:|---:|---|
| 2026-12-09 數位發展部＋資通安全署 116 年度預算詢答 | **部分完成（媒體 8055.6/8671.9s = 92.9%）**，因 ASR 卡住中止 | 40 | 5/40 = 12.5% | 25 | 10 | 100.0%（507/507 段） | 牆鐘 2026-12-19T00:40:29.777+08:00–2026-12-19T01:09:47.918+08:00（1758141 ms）；總回放倍率 4.93x |
| 2026-11-09 數位發展部預算＋NCC 業務報告同場 | **未完成（無可評分卡）**：牆鐘 OCR 漏讀/每 chunk 重跑 t=0 OCR，attempt2 仍僅約 3x，逾時前停止 | 0 | N/A | 0 | 0 | N/A（0 段） | 未完成（estimate > 60 min） |
| 2026-11-11（對照場）民航局單位預算 | **未完成（無可評分卡）**：同上，四小時音訊無法於本輪剩餘時間完成 | 0 | N/A | 0 | 0 | N/A（0 段） | 未完成 |

## 各場執行設定與異常/降級（明說，不靜默）
### 1) 2026-12-09
- 來源：IVOD VOD `17889`（300K HLS，ffmpeg 合併 `2026-12-09-ivod-full.m4a`，8671.893s，牆鐘起點 08:36:26）；影像 YouTube `_d3_jw1UJis` 720p（`data/video/blindtest2/2026-12-09.mp4`）。
- 指令（正式路徑）：`--file <IVOD m4a> --committee 交通委員會 --legislators legislators.yaml --keywords keywords.yaml --screen-video <YT mp4> --audio-wall-start 08:36:26 --source-url https://www.youtube.com/watch?v=_d3_jw1UJis --line-meeting ...`；未加 `--no-screen-id`，無 LINE/GChat 推送。
- 時間（毫秒）：part1 起 1797612029777（00:40:29.777）、media 4910s resume、結束 1797613787918（01:09:47.918）；總 1758141 ms。part1 在 media 4908s 後 MLX transcribe 卡住 >5 分鐘，從 media 4910s 以相同參數續跑（DB session 2 已平移 4910s 合併；`run-metrics.json`、`actions.csv` 有記）。
- 姓名條 OCR：`--screen-video` 有開、共抽樣 2908 格、左/右命中 0/0。**降級**：牆鐘裁剪 OCR (`WALL_CLOCK_BOX`) 只在 t=3s 誤讀到 wall=21466（2 次），校準偏移錯誤後取樣落在影片外；`NameStripTracker.arbitrate_at` 因 `degraded` 僅作整輪佐證（stderr/actions 有據）。此為 main commit 9a76590 行為，本輪未改 code。
- IVOD 發言名單：**不可用/降級**——main `monitor/ivod_speech.py` 尚未接進 CLI/pipeline，且 VOD 回放無直播 `/Live/Status`；依規則不用事後發言名單。主席資訊：僅名冊/內容規則，CLI 無 `--chair`；本場卡多落「主席」。
- 摘錄：Gemini 全 429 → Ollama `qwen3.5:9b-mlx`；Ollama 逾時/失敗時退規則式（見 `2026-12-09-run.err`）；會後 Ollama 摘要僅完成部分即中止，卡片摘要以 DB 欄位為準。
- 一人一卡統計：{"distinct_labels": 6, "max_cards_per_label": 25, "labels_with_gt1": 5, "counts": {"主席": 25, "陳清龍": 1, "魯明哲": 4, "委員（未辨識）": 5, "許智傑": 3, "徐富癸": 2}}。main 9a76590 無一人一卡回合合併，實測為 alert 去重粒度（同一委員多卡）；未辨識=5、主席=25、具名委員=10。
- 卡片全文：見 `cards-2026-12-09.md`（全 40 張原文全附，含 DB 欄位、alert.text、ASR 原文對照）；DB 備份 `2026-12-09.db`。

### 2) 2026-11-09
- 來源 IVOD `17811`（12209.347s，牆鐘起點 08:30:59）、YouTube `4cwq3yZgcSU`。第一次 `--audio-wall-start 08:30:59` 因牆鐘 OCR 多數回空，`_ensure_calibrated` 每個 chunk 重跑 t=0 OCR，僅約 1x，於 00:44 前停止；第二次改 `--screen-offset -1570`（由 YouTube overlay 牆鐘 2400s→09:37:10 與 IVOD 08:30:59 求得，屬對齊降級；仍開姓名條 OCR、未改 code），但每 3s tesseract OCR 使速度約 3x，預估需 40–60 分鐘，超過本輪剩餘時間，於 00:45 左右停止。無 segments/alerts 產出（見 `cards-2026-11-09.md`、`run-metrics.json`）。未使用事後資料。

### 3) 2026-11-11（對照場）
- 來源 IVOD `17821`（15802.384s，牆鐘起點 08:36:17）、YouTube `6MTR36LPKf4`。同 11/09，attempt1 牆鐘 OCR 回空拖慢；attempt2 改 `--screen-offset -1284`（overlay 2000s→09:31:01）後四小時音訊仍遠超剩餘時間，於 00:45 左右停止；無 segments/alerts（見 `cards-2026-11-11.md`）。未使用事後資料。

## timing.csv 與回放換算方式
- `timing.csv`（= `timing-2026-12-09.csv`）：4005 列；涵蓋 asr/persist_segment 507/507=100.0% 逐段完整、persist_alert/notify 40/40、screen_sample 2908（含 part1+part2；已去重 notify 失敗重試）。欄位含 ISO `started_at`/`ended_at`（毫秒）、`start_ms`/`end_ms`/`duration_ms`、`media_start_sec`/`media_end_sec`。
- **回放換算即時等效時間**：`replay_equiv_started_at` / `replay_equiv_ended_at` = 會議牆鐘起點（2026-12-09T08:36:26+08:00）+ 音訊媒體時間（start_sec/end_sec），即該段若在直播當下發生之牆鐘等效時間；非處理耗時倍率換算。`replay_speed_x` = 當時累計媒體進度秒 ÷ 回放牆鐘經過秒。整體回放倍率=4.93x（媒體 8671.893s ÷ 牆鐘 1758.1s；因中止/續跑含卡住時間）。ASR 耗時統計：mean 1149.2ms、median 838ms、max 21708ms（507 段）。
- `actions.csv`：本輪每個主要動作（下載、前處理、各場起訖、續跑、最終 commit）起始/結束毫秒與 ISO。

## 檔案索引
- `report.md`、`baseline.md`、`actions.csv`、`run-metrics.json`
- `cards-2026-12-09.md`（40 張全附）、`cards-2026-11-09.md`（未完成）、`cards-2026-11-11.md`（未完成）
- `timing.csv`、`timing-2026-12-09.csv`、`2026-12-09.db`、`2026-12-09-run.log`、`2026-12-09-run.err`
