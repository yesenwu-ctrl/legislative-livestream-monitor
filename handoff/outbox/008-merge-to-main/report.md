# 008 合併 002–006 修法進 main 報告

- 任務分支：`handoff-task/008-merge-to-main`（worktree `/Users/wusen/agent-bridge/worktrees/008-merge-to-main`）
- **main 新 commit：`64da6b9b041a5e481d2cddab95ea5a4b9e1cdc9a`**（已 push `origin/main`）
- main 合併 commit：`a0f03b85c21f194e71e85da14b7649025960fecb`
- 起始 commit：`9a7659069e4407df65f8b8a4ff822f4b0fb0ec37`
- 任務開始：2026-12-19T06:31:34.659+08:00（1797633094659 ms）；報告完成：2026-12-19T06:52:38.039+08:00（1797634358039 ms）

## 1) 合併清單（分支、commit、檔案）

| 來源 | branch | commit | 狀態 |
|---|---|---|---|
| 002a 身分鎖定 | `handoff-task/002a-identity-points` | `7468073` | 已含於 002b/006 |
| 002b 訊號/可讀 | `handoff-task/002b-signal-readable` | `9b2dcca`（含 002a） | 已合併進 main |
| 004 readable attribution | `handoff-task/004-readable-attribution` | `152a7aa` | 本機改動已推上 origin 任務分支，已合併 |
| 005 readable attribution v2 | `handoff-task/005-readable-attribution-v2` | `5eefcac` | 本機改動已推上 origin 任務分支，已合併 |
| 006 residual fixes | `handoff-task/006-residual-fixes` | `bc4a3d4` | 本機改動已推上 origin 任務分支，已合併 |
| 008 接線修正 | `handoff-task/008-merge-to-main` | `bb0abef`（最終 main `64da6b9`） | 已合併進 main |

- 004–006 本機 worktree 改動確認存在（`../004-readable-attribution`、`../005-readable-attribution-v2`、`../006-residual-fixes` 工作樹乾淨且 commit 完整），未重寫；已 push 到 GitHub 任務分支，未遺失。
- 合併進 main 的檔案：`correction-glossary-breeze-20261218.yaml`、`keywords.yaml`、`monitor/alert_format.py`、`monitor/cli.py`、`monitor/committee.py`、`monitor/extract.py`、`monitor/gchat.py`、`monitor/ivod_speech.py`、`monitor/line.py`、`monitor/name_strip.py`、`monitor/notify.py`、`monitor/pipeline.py`、`monitor/residual_checks.py`、`monitor/smoothing.py`、`monitor/storage.py`、`monitor/timing.py`、`monitor/turn_summary.py`、`tests/test_alert_format.py`、`tests/test_committee_identity.py`、`tests/test_ivod_speech.py`、`tests/test_monitor.py`、`tests/test_name_strip.py`、`tests/test_residual_checks.py`、`tests/test_task005_guards.py`。
- `handoff/outbox/*` 內部報告排除在 main 樹之外（只留在 handoff/任務分支 outbox）；main 無 `handoff/` 檔案。

## 2) 測試結果

- 合併前（`handoff-task/006-residual-fixes` @ `bc4a3d4`）：`/Users/wusen/Desktop/立法院直播專案/.venv/bin/python -m unittest discover -s tests` → **Ran 300 tests in 97.048s，OK（0 fail / 0 error / 0 skip）**。
- 修正後（008 @ `bb0abef`，main `64da6b9` 同程式碼樹排除 handoff）：全套 → **Ran 305 tests in 94.331s，OK**。
- 新增/修正測試：`test_name_strip.py`（牆鐘分號/全形冒號解析、frame-0 不重跑、單格誤讀不鎖死 offset）、`test_ivod_speech.py`（live 頁面→client 參數/CSRF、解析不到降級、CLI `--ivod-page`）。

## 3) 盲測暴露的接線問題與修法

1. **牆鐘 OCR 卡死（frame-0 slowdown）**：原 `NameStripTracker._ensure_calibrated()` 在未校準時每個 chunk 都重抽 `t=0` 影格做 3 次 tesseract；牆鐘漏讀時整場重複跑 frame 0。已改為最多嘗試 2 次、相隔 60 秒媒體時間，主要校準改由主迴圈正常 `advance_to(t)` 的後續影格完成。
2. **姓名條 OCR 命中 0 的原因**：
   - 原 `WALL_CLOCK_BOX=(0.42,0.90,0.85,1.00)` 在 1280x720 會切掉牆鐘最左字元且納入右側箭頭/QR 干擾，單格 OCR 誤讀時間（例 05:57）後把 offset 鎖到影片外，之後取樣全落空，故左右命中 0。已改 `WALL_CLOCK_BOX=(0.40,0.89,0.785,0.985)`，牆鐘改灰階對比＋3x 放大、`eng psm7`，並正規化 `;／：` 分隔符。
   - 校準改需 **2 格一致牆鐘樣本** 才建立 offset，已校準後忽略 >300 秒離群值，避免單格誤讀鎖死。實測影格牆鐘可解析 08:57:45／08:57:48／09:07:45，與 `--audio-wall-start 08:36:26` 自動求 offset 後 `degraded=False`；姓名條残字（如「黃 健 豪 國 )…」「、了 陳 清 龍 眾 )」）模糊比對可命中。
3. **IVOD 發言名單接線**：002a/006 已將 `IdentityLock`（IVOD > 姓名條 60 秒一致 > 唱名）與 pipeline `poll_ivod` 接進正式路徑；本次再把頁面初始化抽成 `monitor/ivod_speech.py::make_ivod_client_from_page`（抓 `/Live/Single/…` → `parse_set_status_parm`/CSRF → `IvodSpeechClient`），CLI `--ivod-page` 改用此入口，失敗明示降級；新增單元測試覆蓋頁面解析與 CLI 參數。VOD 無 `/Live/Status` 仍明示降級姓名條/唱名，不使用事後名單。

## 4) 開發場 2026-11-18 回歸（守 75 水準；未用盲測三場調參）

- 素材：`data/db/1118-full2.db` 651 段（2026-11-18 交通委員會 dev 回放）；姓名條以 dev 人工時序 mock；摘錄 Gemini 429→Ollama `qwen3.5:9b-mlx`（結構化）及規則式對照。
- **headline（structured）**：段數 651、未辨識 **33/651 = 5.07%**、提醒卡 **9 張**、9 位委員各 1 張（**一人一卡 9/9 = 100%**）、要點分布 3點×2/4點×7、抑制 25 筆（role_chair 21、role_unknown 2、role_official 1、invite_only 1；dual_threshold_fail 0）、structured 最長 **18.031 秒**（<60 秒）。
- **規則式對照**：段數 651、未辨識 33（5.07%）、9 張卡、一人一卡 100%。
- **91APP 基準**：1 張卡；**事實差異 0**（無錯寫/新增事實；1329 個品牌、約480萬消費者、每日約280萬次入侵、林宜敬、黃雅萍皆與原文一致；10月16日原文作「10月16號」，本次 fresh LLM 3 點摘要未逐字列入，列為未列入非差異；005/006 定稿基準卡保留完整六項）。
- **timing.csv**：1989 列、完整 1989/1989 = **100.0%**（每列 action/start_ms/end_ms/duration_ms/started_at/ended_at 齊全且 duration=end-start）；`timing-91app.csv` 133/133 = 100.0%。回放為壓縮時鐘，非直播延遲證據。
- 詳細數據：`run-metrics.json`、`timing.csv`、`timing-91app.csv`。

## 5) 後續規則

- 之後所有盲測與正式路徑一律跑 main 最新版；本輪 main 新 commit 為 `64da6b9b041a5e481d2cddab95ea5a4b9e1cdc9a`，後續任務 prompt 必須註明此 commit（或更新後 main hash）。

## 6) 每個動作起始/結束時間（毫秒）

| 動作 | start_ms | end_ms | duration_ms | started_at | ended_at |
|---|---:|---:|---:|---|---|
| task_start_to_inspect | 1797633094659 | 1797633195000 | 100341 | 2026-12-19T06:31:34.659+08:00 | 2026-12-19T06:33:15.000+08:00 |
| push_task_branches_004_006 | 1797633195000 | 1797633203615 | 8615 | 2026-12-19T06:33:15.000+08:00 | 2026-12-19T06:33:23.615+08:00 |
| test_006_before_merge | 1797633203615 | 1797633300898 | 97283 | 2026-12-19T06:33:23.615+08:00 | 2026-12-19T06:35:00.898+08:00 |
| diagnose_ocr_and_ivod_wiring | 1797633300898 | 1797633672000 | 371102 | 2026-12-19T06:35:00.898+08:00 | 2026-12-19T06:41:12.000+08:00 |
| merge_006_to_main_a0f03b8 | 1797633672000 | 1797633697000 | 25000 | 2026-12-19T06:41:12.000+08:00 | 2026-12-19T06:41:37.000+08:00 |
| outbox_draft_commit | 1797633697000 | 1797633717000 | 20000 | 2026-12-19T06:41:37.000+08:00 | 2026-12-19T06:41:57.000+08:00 |
| implement_wiring_fixes | 1797633717000 | 1797633870058 | 153058 | 2026-12-19T06:41:57.000+08:00 | 2026-12-19T06:44:30.058+08:00 |
| test_008_after_fix | 1797633870058 | 1797633964565 | 94507 | 2026-12-19T06:44:30.058+08:00 | 2026-12-19T06:46:04.565+08:00 |
| dev_1118_regression_run | 1797633969942 | 1797634097570 | 127628 | 2026-12-19T06:46:09.942+08:00 | 2026-12-19T06:48:17.570+08:00 |
| verify_91app_and_metrics | 1797634097570 | 1797634250000 | 152430 | 2026-12-19T06:48:17.570+08:00 | 2026-12-19T06:50:50.000+08:00 |
| commit_code_fix_bb0abef | 1797634250000 | 1797634269000 | 19000 | 2026-12-19T06:50:50.000+08:00 | 2026-12-19T06:51:09.000+08:00 |
| final_main_commit_and_push | 1797634269000 | 1797634280000 | 11000 | 2026-12-19T06:51:09.000+08:00 | 2026-12-19T06:51:20.000+08:00 |
| write_final_outbox | 1797634280000 | 1797634358037 | 78037 | 2026-12-19T06:51:20.000+08:00 | 2026-12-19T06:52:38.037+08:00 |

逐段計時見 `timing.csv`；動作明細另存 `actions.csv`。
