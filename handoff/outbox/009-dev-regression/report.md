# 009 開發場回歸報告（合併後 main）

- 狀態：待評分（原始資料交 Muse，本報告不自評分）
- main commit：`64da6b9b041a5e481d2cddab95ea5a4b9e1cdc9a`（本輪未改 code、未改 main；outbox 僅在任務分支 `handoff-task/009-dev-regression`）
- 場次：2026-11-18 交通委員會（YouTube `UzvrEwwLUCk`，IVOD VOD `17848`）
- 任務開始：2026-12-19T07:21:08.767+08:00（1797636068767 ms）
- 回歸開始：2026-12-19T07:29:34.995+08:00（1797636574995 ms）
- 回歸結束：2026-12-19T07:54:05.888+08:00（1797638045888 ms）；回放耗時 1470893 ms
- 報告完成：2026-12-19T07:56:29.079+08:00（1797638189079 ms）
- 盲測場次（2026-03-18/04-08/10-28、2026-12-09/11-09/11-11）本輪未執行、未調參。

## 設定（main 最新版，生產設定全開）

- 素材：`data/db/1118-full2.db` 既有 651 段逐字稿（Breeze-ASR-25-mlx-q8）回放，不重跑 ASR（同 008 開發場回歸）；來源標註 YouTube `UzvrEwwLUCk`。
- 姓名條 OCR：**開啟**。`NameStripTracker` 讀實際下載的 YouTube 720p 影片（format 136，9292.07s，`/private/tmp/pi-009/1118-720p.mp4`）；同一來源 `screen_offset=0.0`；比照直播主迴圈以 3 秒步進實際執行 ffmpeg 抽格＋tesseract（chi_tra_vert/eng），共取樣 **2871** 格。
  - 左姓名條命中 546 格、右姓名條命中 546 格、牆鐘命中 976 格；校準 `calibrated=True`、結束時 `degraded=False`。
  - 左側命中分布：{"陳雪生": 4, "萬美玲": 83, "洪孟楷": 10, "陳清龍": 87, "林俊憲": 68, "徐富癸": 53, "許智傑": 41, "邱若華": 11, "魯明哲": 75, "黃健豪": 57, "游顥": 6, "李昆澤": 51}；右側命中分布：{"陳金德": 209, "林俊秀": 133, "林宜敬": 187, "蔡福隆": 15, "陳為祥": 2}。
- IVOD 發言名單：**已以正式 CLI `--ivod-page` 介面嘗試** `https://ivod.ly.gov.tw/Play/Full/300K/17848`。該 11/18 頁為會議隨選（VOD），解析不到 `setStatusParm`，helper 明示 `[IVOD發言名單] 頁面解析不到 setStatusParm，降級姓名條／唱名`，`ivod_enabled=false`。→ **降級明說：11/18 為歷史 VOD，IVOD 平台不提供即時 `/Live/Status` 發言名單，本輪降級為姓名條／唱名**（未用其他場即時名單、未造假 mock）。
- 摘錄：structured **開啟**；Gemini 全部 HTTP 429（monthly spending cap）→ 本機 Ollama `qwen3.5:9b-mlx`（本輪禁用 Qwen4、未啟動 llama-server）；10 張卡來源皆 `LLM／Ollama（qwen3.5:9b-mlx）`。
- punctuate 關閉（沿用 008 開發場回歸設定）；主席 `林俊憲`、主要被質詢人 `林宜敬 部長`；未使用盲測場次調參。
- 91APP 基準另跑：main `64da6b9`、structured 開、Gemini 429→Ollama `qwen3.5:9b-mlx`，來源 `/private/tmp/pi-002a/91app-src.db`。

## 回歸數據（原始，不自評分）

- 段數：**651**；未辨識：**6/651 = 0.92%**（6 段 member 空／未辨識；`unidentified_rate=0.0092`）。
- 提醒卡數：**10 張**（`#1` 陳雪生、`#2` 萬美玲、`#3` 洪孟楷、`#4` 林俊憲、`#5` 許智傑、`#6` 邱若華、`#7` 賴士葆、`#8` 黃健豪、`#9` 李昆澤、`#10` 王安祥）。
- 一人一卡統計：distinct labels **10**、max cards per label **1**、labels with >1 card **0**、**10/10 = 100%**；分布：{"陳雪生": 1, "萬美玲": 1, "洪孟楷": 1, "林俊憲": 1, "許智傑": 1, "邱若華": 1, "賴士葆": 1, "黃健豪": 1, "李昆澤": 1, "王安祥": 1}。
- 要點數分布：{"3": 6, "4": 3, "5": 1}（3 點×6、4 點×3、5 點×1）。
- 輪次／抑制：committee_turns **23**（member_turns 23、carded_turns 10）；抑制 **23** 筆（role_chair 21、role_official 1、invite_only 1；dual_threshold_fail 0、role_unknown 0）。
- 91APP 基準：**1 張卡**、3 要點、2 受質詢人（主要 林宜敬、輔助 黃雅萍）；事實差異數 **0**（卡片數字 token 缺漏 0；基準詞 91APP／1329／480萬／280萬／10月16日／林宜敬／黃雅萍 正規化空白與「號→日」後皆存在，見 `91app-check.csv`）。
- timing.csv：**1993 列、完整 1993 列（100.0%）**；欄位含 `start_ms/end_ms/duration_ms/started_at/ended_at`，起訖皆 ISO 含毫秒、`duration_ms=end_ms-start_ms` 全數相符；動作分布 {"identity": 651, "persist_segment": 651, "segment_process": 651, "turn_end": 10, "structured": 10, "persist_card": 10, "notify": 10}。
- timing-91app.csv：**133 列、完整 133 列（100.0%）**；ISO 起訖與 duration 全數相符。
- structured 耗時（ms）：{"陳雪生": 17541, "萬美玲": 16232, "洪孟楷": 13486, "林俊憲": 10934, "許智傑": 15518, "邱若華": 17363, "賴士葆": 12811, "黃健豪": 12122, "李昆澤": 11007, "王安祥": 15513}（回放壓縮時鐘，非直播延遲證據）。

## 異常與降級（明說）

1. **IVOD 發言名單降級**：11/18 是 VOD 回放，正式 `--ivod-page` 介面解析不到 `setStatusParm`，降級姓名條／唱名（細節見上）。
2. **姓名條 OCR 誤歸屬**：實際影片無固定左右直式姓名條 overlay，OCR 部分命中來自畫面字卡／背板；左側 OCR 曾命中「陳雪生」4 格，導致 **#1 卡（00:20:45，實際為公共工程委員會陳金德業務報告段）被姓名條補位為陳雪生**，屬誤歸屬異常；原卡照列未手改。
3. **Gemini 429 降級**：Gemini 全部 429（monthly spending cap）→ Ollama `qwen3.5:9b-mlx`，所有卡片退回原因短標「Gemini 429→Ollama」。
4. **ASR 未重跑**：沿用既有 1118-full2.db 651 段（Breeze-ASR-25-mlx-q8）回放，非本輪重新解碼音檔。
5. **LLM 佔位句**：#1、#6、#7 要點含「（原文要點不足）」，原文照列不修改。

## 檔案索引

- `report.md`
- `cards-1118-main.md`（10 張卡全文：摘要＋質詢重點＋受質詢人回應）
- `cards-91app.md`（91APP 卡全文）
- `timing.csv`（1993 列，100% 完整、ISO 起訖）
- `timing-91app.csv`（133 列，100% 完整）
- `run-metrics.json`、`actions.csv`、`91app-check.csv`、`turns-1118.csv`、`suppressed-1118.csv`
