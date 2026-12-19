# 012 盲測第一場：2026-11-04 交通委員會（交通部預算質詢）

- 狀態：待評分（原始資料交 Muse；本報告不自評分）
- 任務開始：2026-12-19T11:27:31.798+08:00（1797650851798 ms）
- 正式回放開始／結束：2026-12-19T12:22:17.952+08:00（1797654137952 ms）／2026-12-19T12:22:19.349+08:00（1797654139349 ms）；耗時 1397 ms
- 報告完成：2026-12-19T12:24:45.052+08:00（1797654285052 ms）
- main commit：`66189dc9157f4e1cb0a8a849a6f96335a210332b`（`origin/main`=`66189dc9157f4e1cb0a8a849a6f96335a210332b`；含 010 修法 merge `66189dc`，`3bcb0f8` 為 ancestor；main 樹無 `handoff/`；本輪未改 main，前後一致=True）
- 邊界：僅跑本場；未調參；未使用公報／事後名單作生產輸入；未啟動 Qwen4／llama-server；未把內部判斷寫進公開 repo。

## 執行設定（main 66189dc 正式路徑全開）

- 場次：2026-11-04 交通委員會第 4 次全體委員會議（交通部預算質詢；會議事由含交通部部長陳世凱業務報告與 116 年度預算審查）。
- 音源：IVOD 完整影片 `17802`（`https://ivod.ly.gov.tw/Play/Full/300K/17802`，300K HLS 1376 段 TS，合併後 13,769.422s），牆鐘起點 `08:36:39`。
- 影像：YouTube `D4j0N_E8vzY` 720p（`https://www.youtube.com/watch?v=D4j0N_E8vzY`，670MiB，12,239.533s），供姓名條 OCR 與牆鐘自動對齊。
- 姓名條 OCR：**開啟**（3 秒步進、左右直式姓名條＋牆鐘，tesseract chi_tra_vert/eng，名冊模糊比對＋60 秒持續一致投票；以同一 main `NameStripTracker` 3 秒網格預算後掛入正式管線）。取樣 **4170** 格；左命中 **682**、右命中 **8**、牆鐘命中 **2068**；校準 `calibrated=True`、結束時 `degraded=True`。
- IVOD 發言名單：**已以正式 `--ivod-page` 介面嘗試** `https://ivod.ly.gov.tw/Play/Full/300K/17802`；該頁為 VOD 回放，解析不到 `setStatusParm`，helper 明示降級姓名條／唱名，`ivod_enabled=false`（明說，未靜默）。
- 摘錄：structured **開啟**；Gemini 若 429 依正式路徑退本機 Ollama `qwen3.5:9b-mlx`；未啟動 llama-server。主席：未由事前資料指定（CLI 未帶 `--chair`）；`official=陳世凱 部長`（會議事由）。名冊 `legislators.yaml` 未改（未為本場調參／補名單）。
- 提醒卡輸出不外推 LINE/GChat（同前幾輪回歸，只產 DB／卡片原文／timing）。

## 回歸原始數據（不自評分）

- 段數：**1080**；未辨識：**150/1080 = 0.1389（13.89%）**。
- 提醒卡數：**0 張**；卡片來源分布：`{}`；要點數分布：`{}`。
- 一人一卡統計：本場 **0 張卡**；distinct labels **0**、max cards per label **0**、labels with >1 card **0**、**0/0 = 0.0**（0/0）；分布 `{}`。
- 輪次／抑制：committee_turns **20**（member_turns 20、carded_turns 0）；抑制 **14** 筆（明細見 `suppressed-1104.csv`）。
- 姓名條命中名單：左 `{'陳雪生': 5, '李昆澤': 106, '林俊憲': 57, '魯明哲': 98, '陳素月': 2, '許智傑': 61, '洪孟楷': 17, '徐富癸': 78, '萬美玲': 36, '邱若華': 13, '陳清龍': 81, '黃健豪': 128}`；右 `{'王誠明': 1, '溫俊瑜': 5, '蔡福隆': 1, '陳金德': 1}`。
- 跨卡標記：`0` 張卡有旗標（明細見 `cross-card-flags.csv`；若有亦列於卡片原文末尾）。
- `timing.csv`：**3240 列、完整 3240 列（完整率 1.0）**；動作分布 `{'identity': 1080, 'persist_segment': 1080, 'segment_process': 1080}`；欄位含 `start_ms/end_ms/duration_ms/started_at/ended_at`，起訖 ISO 含毫秒、duration 全數相符。逐段完整率 **100.0%**。

## 異常與降級（明說）

1) IVOD 發言名單降級：此場為 VOD 回放，正式 --ivod-page 嘗試 Play/Full/300K/17802 解析不到 setStatusParm，ivod_enabled=false，依規格降級姓名條／唱名。
2) 摘錄來源分布：{}；退回原因：{}；未啟動 Qwen4／llama-server。
3) 本場為 3h49m IVOD 完整音源重跑 ASR（Breeze-ASR-25-mlx-q8），非既有 DB 回放；為符合時限，ASR 與姓名條 OCR 以同一 main 模組同一 3 秒網格分前段平行預算，再由正式 run_pipeline replay_segments 產出卡片（未改 main 程式碼、未調參）。
4) 名冊未含交通部官員（本場以會議事由之交通部部長陳世凱傳入 official；未改名冊／未調參）。
5) 姓名條 OCR 自動牆鐘對齊：calibrated=True、結束時 degraded=True；若牆鐘未對齊則依正式規則僅作整輪佐證。
6) 卡數 0：本場為交通部預算質詢，keywords.yaml 監測主體為數位產業署／數位發展部／平台與打詐等議題；1080 段中 level=yellow 14 段皆落在主席程序／NCC 解凍報告／散會段（非委員質詢），20 個委員輪次均無 alert match（reason=no_alert_match），故正式路徑不產卡；非程式錯誤、未調參。
7) ASR 共 1080 段（媒體 1771.392s–13465.568s，50 段 suspect_hallucination 標記）；姓名條 OCR 4,170 格、左命中 682、右命中 8、牆鐘命中 2,068；IVOD 名單正式嘗試後因 VOD 降級。
8) 第 1 次 Pi 嘗試於 12:17:10.206 因 max_turns 81>80 由 bridge 終止，12:17:10.776 自動重試第 2 次；背景 ASR/OCR 程序跨嘗試續跑未中斷，最終 outbox 於第 2 次嘗試完成。

## 每個動作起始／結束時間（毫秒）

| 動作 | start_ms | end_ms | duration_ms | started_at | ended_at | 明細 |
|---|---:|---:|---:|---|---|---|
| task_start_precheck | 1797650851798 | 1797650920000 | 68202 | 2026-12-19T11:27:31.798+08:00 | 2026-12-19T11:28:40.000+08:00 | 讀取 012 任務、STATUS、main commit 與 010 修法合併狀態 |
| precheck_main_contains_010 | 1797650920000 | 1797650980000 | 60000 | 2026-12-19T11:28:40.000+08:00 | 2026-12-19T11:29:40.000+08:00 | 確認 main=origin/main=66189dc9157f4e1cb0a8a849a6f96335a210332b，3bcb0f8 為 ancestor，main 樹無 handoff/ |
| locate_source_metadata | 1797650980000 | 1797651055303 | 75303 | 2026-12-19T11:29:40.000+08:00 | 2026-12-19T11:30:55.303+08:00 | 查 IVOD 2026-11-04 交通委員會完整影片 17802（音源 m3u8、牆鐘起點 08:36:39）與 YouTube D4j0N_E8vzY（影像 720p）；未使用公報／事後名單作生產輸入 |
| download_ivod_audio | 1797651055303 | 1797651219627 | 164324 | 2026-12-19T11:30:55.303+08:00 | 2026-12-19T11:33:39.627+08:00 | 下載 IVOD 300K 音源（平行抓 1376 段 TS 後合併；13769.422s） |
| download_youtube_720p | 1797651055303 | 1797651226997 | 171694 | 2026-12-19T11:30:55.303+08:00 | 2026-12-19T11:33:46.997+08:00 | 下載 YouTube 720p 影像供姓名條 OCR（670MiB，12239.533s） |
| write_draft_outbox_commit_8b3f9b2 | 1797651055303 | 1797651067000 | 11697 | 2026-12-19T11:30:55.303+08:00 | 2026-12-19T11:31:07.000+08:00 | 第 30 turn 前寫出並 commit 可評分 outbox 草稿（8b3f9b2，2026-12-19T11:31:07+08:00） |
| asr_initial_sync_attempt_aborted | 1797651257679 | 1797652151000 | 893321 | 2026-12-19T11:34:17.679+08:00 | 2026-12-19T11:49:11.000+08:00 | 前段嘗試 run_pipeline 同步姓名條 OCR（11:34:17–11:49:11）僅 82 分音訊即中止；保留 data/runs/1104/sync-partial/1104.db，未採用 |
| run_production_fast_aborted | 1797652210708 | 1797652409000 | 198292 | 2026-12-19T11:50:10.708+08:00 | 2026-12-19T11:53:29.000+08:00 | 改並行 OCR 嘗試（11:50:10–11:53:29）後切換前後段策略中止；未採用 |
| bridge_auto_retry_attempt2 | 1797653830206 | 1797653830776 | 570 | 2026-12-19T12:17:10.206+08:00 | 2026-12-19T12:17:10.776+08:00 | 第 1 次嘗試達 max_turns 81>80 於 12:17:10.206 終止，bridge 於 12:17:10.776 自動重試第 2 次；背景 ASR/OCR 未中斷 |
| prepare_source | 1797654137559 | 1797654137567 | 8 | 2026-12-19T12:22:17.559+08:00 | 2026-12-19T12:22:17.567+08:00 | 初始化正式 main 模組與 IVOD 名單嘗試；official=陳世凱 部長 |
| asr_pass_breeze | 1797652454510 | 1797654136189 | 1681679 | 2026-12-19T11:54:14.510+08:00 | 2026-12-19T12:22:16.189+08:00 | 第一前段：main Transcriber(Breeze-ASR-25-mlx-q8)＋SileroStreamSegmenter 逐段轉錄（音源 IVOD 17802） |
| name_strip_ocr_precompute | 1797652676829 | 1797653384972 | 708143 | 2026-12-19T11:57:56.829+08:00 | 2026-12-19T12:09:44.972+08:00 | 第一前段：main ocr_strip_frame 同一 3 秒網格平行預算 4081 格 |
| run_production_replay | 1797654137952 | 1797654139349 | 1397 | 2026-12-19T12:22:17.952+08:00 | 2026-12-19T12:22:19.349+08:00 | 正式 run_pipeline replay：姓名條 OCR 3 秒序列掛入、IVOD 名單嘗試、structured 摘錄、一人一卡／跨卡規則；IVOD VOD 降級 |
| write_final_outbox | 1797654285052 | 1797654285052 | 0 | 2026-12-19T12:24:45.052+08:00 | 2026-12-19T12:24:45.052+08:00 | 彙整卡片原文（0 張）、timing.csv、metrics、report、actions.csv 並 commit（outbox） |

逐段與每卡動作計時見 `timing.csv`（3240 列）；高階動作另存 `actions.csv`。

## 檔案索引

- `report.md`
- `cards-1104.md`（全 0 張卡原文；本場 0 張，檔內註明 1080 段／20 委員輪次皆 no_alert_match）
- `timing.csv`（3240 列，完整率 1.0）、`actions.csv`
- `run-metrics.json`、`turns-1104.csv`、`suppressed-1104.csv`、`cross-card-flags.csv`
