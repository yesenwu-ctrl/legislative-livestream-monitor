# 011 合併 010 修法進 main（盲測前置）

- 狀態：待評分（原始資料交 Muse，本報告不自評分）
- main 新 commit：`66189dc9157f4e1cb0a8a849a6f96335a210332b`（merge commit，父 `64da6b9b041a5e481d2cddab95ea5a4b9e1cdc9a` + `3bcb0f89f9fb9b2dbcb2d7352d829ed4d3d91aee`）
- 併入來源：`handoff-task/010-identity-contradiction-fix`，程式碼 commits `e85ee07`、`40bd3a6`、`b8d7a9d`（含 tests/）；排除 `handoff/outbox/010-identity-contradiction-fix/*`。main 樹無 `handoff/`：True。
- 全部測試（main `66189dc`）：`2026-12-19T10:17:49.032+08:00` 起／`2026-12-19T10:19:03.134+08:00` 止，74102 ms → **Ran 313 tests in 73.651s，OK（0 fail / 0 error / 0 skip）**。
- 本次執行期間 `origin/main` 維持 `66189dc9157f4e1cb0a8a849a6f96335a210332b`（前後比對未改動；合併已存在於 main，本輪不再 push main）。
- 正式路徑驗證（main `66189dc`）：2026-11-18 開發場快速回歸（651 段回放、姓名條 OCR 3 秒步進 2871 格、structured 開、IVOD 嘗試後降級姓名條／唱名、Gemini 429→Ollama `qwen3.5:9b-mlx`）；**9 張卡**（萬美玲, 洪孟楷, 林俊憲, 許智傑, 邱若華, 賴士葆, 黃健豪, 李昆澤, 王安祥），**陳金德／陳雪生假卡未出現**（卡別無陳金德或陳雪生；陳雪生全文 0 次；陳金德僅出現在黃健豪卡質詢原文，不是產卡委員）。未辨識 33/651＝5.07%、一人一卡 9/9＝100%；timing.csv 1989/1989＝1.0。
- 91APP 基準（main `66189dc`）：1 張卡、5 要點、2 受質詢人；基準詞 91APP／1329／480萬／280萬／10月16日／林宜敬／黃雅萍 正規化後皆在卡與原文中，數字 token 缺漏 `[]` → **事實差異 0**；timing-91app.csv 133/133＝1.0。
- 未執行任何盲測場次；本任務未啟動 Qwen4（llama-server）；未把內部判斷寫進公開 repo（main 僅程式碼／測試）。

## 每個動作起始／結束時間（毫秒）

| 動作 | start_ms | end_ms | duration_ms | started_at | ended_at | 明細 |
|---|---:|---:|---:|---|---|---|
| task_start_inspect_main_env | 1797646544517 | 1797646655555 | 111038 | 2026-12-19T10:15:44.517+08:00 | 2026-12-19T10:17:35.555+08:00 | 讀取 011 任務／STATUS、010 分支與先前合併產物、main 66189dc 與 010 修法樹 |
| verify_main_contains_010_merge | 1797646655555 | 1797646669032 | 13477 | 2026-12-19T10:17:35.555+08:00 | 2026-12-19T10:17:49.032+08:00 | 確認 origin/main=main=66189dc、3bcb0f8 為 ancestor、main 樹無 handoff/ |
| full_tests_main | 1797646669032 | 1797646743134 | 74102 | 2026-12-19T10:17:49.032+08:00 | 2026-12-19T10:19:03.134+08:00 | unittest discover -s tests：Ran 313 tests, OK（0 fail/error/skip） |
| prepare_regression_scripts | 1797646743134 | 1797646753606 | 10472 | 2026-12-19T10:19:03.134+08:00 | 2026-12-19T10:19:13.606+08:00 | 準備 91APP 與 2026-11-18 正式路徑快速回歸腳本（沿用 010 設定） |
| run_91app_new_main | 1797646753606 | 1797646778025 | 24419 | 2026-12-19T10:19:13.606+08:00 | 2026-12-19T10:19:38.025+08:00 | 91APP 正式路徑重跑（main 66189dc, structured, Ollama qwen3.5:9b-mlx） |
| prepare_full_regression | 1797646778025 | 1797646785297 | 7272 | 2026-12-19T10:19:38.025+08:00 | 2026-12-19T10:19:45.297+08:00 | 啟動 2026-11-18 正式路徑回歸（651 段、姓名條 OCR 3 秒步進、IVOD 嘗試） |
| run_1118_production_regression_new_main | 1797646785297 | 1797648225692 | 1440395 | 2026-12-19T10:19:45.297+08:00 | 2026-12-19T10:43:45.692+08:00 | 2026-11-18 開發場正式路徑回歸（main 66189dc，structured，姓名條 OCR 2871 格） |
| verify_regression_outputs | 1797648225692 | 1797648273881 | 48189 | 2026-12-19T10:43:45.692+08:00 | 2026-12-19T10:44:33.881+08:00 | 檢查 9 張卡、陳金德／陳雪生假卡、91APP 差異、timing 完整率 |
| verify_main_unchanged_and_write_outbox | 1797648273881 | 1797648312155 | 38274 | 2026-12-19T10:44:33.881+08:00 | 2026-12-19T10:45:12.155+08:00 | 驗證 origin/main 未改動並產出 011 outbox |

逐段計時見 `timing.csv`（1989 列）與 `timing-91app.csv`（133 列）；完整動作明細另存 `actions.csv`。

## 回歸原始摘要

- 卡片成員：['萬美玲', '洪孟楷', '林俊憲', '許智傑', '邱若華', '賴士葆', '黃健豪', '李昆澤', '王安祥']
- 卡片來源：{'LLM／Ollama（qwen3.5:9b-mlx）': 9}
- 要點數分布：{'2': 1, '3': 2, '4': 4, '5': 2}
- 未辨識：33/651 = 0.0507
- 抑制：25 筆；report 階段 4 筆
- 跨卡標記：0 組（本輪 structured 卡片未含 790萬對 480萬同主題句；790萬僅在原始逐字稿 text）
- timing.csv 完整率：1989/1989 = 1.0；timing-91app.csv：133/133 = 1.0
- 91APP 事實檢查：{'91APP': (True, True), '1329': (True, True), '480萬': (True, True), '280萬': (True, True), '10月16日': (True, True), '林宜敬': (True, False), '黃雅萍': (True, False)}；numeric_missing=[]；來源 LLM／Ollama（qwen3.5:9b-mlx）
