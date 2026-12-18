# 007 盲測第二輪 — Baseline / 執行設定

- 任務分支：handoff-task/007-blindtest-2
- 起始 commit（HEAD = origin/main，跑前三場未改 code）：`9a7659069e4407df65f8b8a4ff822f4b0fb0ec37`
- 工作樹：乾淨（`git status --short` 空）
- 任務開始時間：2026-12-19T00:12:35.375+08:00（1797610355375 ms）
- baseline 記錄時間：2026-12-19T00:44:04.343+08:00
- 模型：ASR 預設 `Maxkuo/Breeze-ASR-25-mlx-q8`；摘錄 chain Gemini（若 key/額度可用）→ 本機 Ollama `qwen3.5:9b-mlx` → 規則式。雲端只送公開質詢文字（alert_format 只送質詢段落）。
- VAD：`auto`（venv 有 silero → Silero）。
- 生產設定：本輪使用 `--screen-video` 啟用姓名條 OCR、`--screen-interval 3.0` 預設、`--committee 交通委員會`、`--legislators legislators.yaml`、`--keywords keywords.yaml`；**未使用** `--no-screen-id`。
- IVOD 發言名單：main commit `9a76590` 含 `monitor/ivod_speech.py` 介面但未接進 CLI/pipeline；且本輪為 VOD 回放（非直播），依模組規格回放無 `/Live/Status` 即時名單 → 此訊號不可用（明列降級，未使用事後發言名單/公報/新聞）。
- 主席資訊：`legislators.yaml` 已含交通委員會名冊與 chairs（邱若華、林俊憲）；main CLI 無 `--chair` 旗標，主席僅可由講話內容/名冊規則辨識；本輪未改 code。
- 會前資料：IVOD Demand 列表頁事由與會議名稱（擷取時間 2026-12-19T00:16:15.000+08:00；來源 `https://ivod.ly.gov.tw/Demand/ListCommittee/ListVideo/9/<date>?page=1`、`Play/Full/300K/<vid>` 頁面 metadata）；候選名單用 repo 內 `legislators.yaml`（官網名冊快照 2026-12-15）與委員會名單。未使用公報、新聞、事後發言名單。

## 設定/程式 hash（sha256）
```
keywords.yaml	49ea9fb65e6b83aec9eaa35ac8b49575db44c9c9b01bb277e7305c10abf57452
legislators.yaml	6d91a6f2a169c69d87ec0def214c3194b4e392645df3ca909635c39f3fa00373
monitor/cli.py	abe71bba37f7eccb2814bb645a00a6cf2ee837e5bf8b1d53ba5b869a3a5fbad9
monitor/pipeline.py	8cb1efba81c9fbb4b0351c4235e9a3d5a1d631d542455c303ecfca777ce4de22
monitor/name_strip.py	e8bd673a279854c9e6cb11f665e00ee3a5555e068e38e39ddae75282727bfd69
monitor/ivod_speech.py	77d3b3225b874c03c84196f6d3fd5643f1118997b4947307e2c7b34a3eff433b
monitor/screen_id.py	5e7c5b963f5d70be685b0a35304632a61ecfaef15c3e7e6046653c661526596a
monitor/storage.py	c898d6231180cf8bbbc101cbe57512e7a2f2e2bfa3a16da5552d8a69eb685a49
```
