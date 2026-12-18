# 009 開發場回歸報告（合併後 main）

- 狀態：草稿（production 回歸執行中，完成後補最終數據）
- main commit：`64da6b9b041a5e481d2cddab95ea5a4b9e1cdc9a`（本輪未改 code、未改 main）
- 場次：2026-11-18 交通委員會（YouTube `UzvrEwwLUCk`，IVOD VOD `17848`）
- 任務開始：2026-12-19T07:21:08.767+08:00（1797636068767 ms）
- 回歸開始：後補（production run 啟動中）
- 結束時間：後補
- 設定：main 最新版；`replay_segments` 使用既有 1118-full2.db 651 段（Breeze-ASR-25-mlx-q8）；姓名條 OCR 開（真實 720p YouTube 影片 `/private/tmp/pi-009/1118-720p.mp4`、3 秒步進實際 tesseract OCR）；IVOD 發言名單（嘗試正式 CLI `--ivod-page` 介面）；structured 開；punctuate 關（沿用 008 開發場回歸設定）；摘錄 Gemini→Ollama `qwen3.5:9b-mlx`。
- 已知降級（明說）：IVOD VOD 回放無即時 `/Live/Status` 發言名單；實際 11/18 IVOD 頁面解析不到 `setStatusParm`，`--ivod-page` helper 明示降級為姓名條／唱名。其餘結果後補。
