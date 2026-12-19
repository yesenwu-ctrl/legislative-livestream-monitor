# 011 合併 010 修法進 main（盲測前置）

- 狀態：待評分（原始資料交 Muse，本報告不自評分）
- main 新 commit：`66189dc9157f4e1cb0a8a849a6f96335a210332b`（merge commit `66189dc9157f4e1cb0a8a849a6f96335a210332b`；父 commit `66189dc9157f4e1cb0a8a849a6f96335a210332b` 與 `3bcb0f89f9fb9b2dbcb2d7352d829ed4d3d91aee`）
- 併入來源：`handoff-task/010-identity-contradiction-fix`，程式碼 commit `e85ee07`、`40bd3a6`、`b8d7a9d`（含 `tests/`）；排除 `handoff/outbox/010-identity-contradiction-fix/*`（`99cfc2b`、`3bcb0f8`），main 樹無 `handoff/` 檔。
- 合併前全套測試（候選合併樹）：`2026-12-19T09:35:41.229+08:00` 起／`2026-12-19T09:37:02.705+08:00` 止，共 81476 ms → **Ran 313 tests in 81.045s，OK（0 fail / 0 error / 0 skip）**；測試通過後才更新並 push `origin/main`。
- 正式路徑驗證（新 main `66189dc`）：2026-11-18 開發場快速回歸（651 段回放、姓名條 OCR 3 秒步進 2871 格、structured 開、IVOD 名單嘗試後降級姓名條／唱名、Gemini 429→Ollama `qwen3.5:9b-mlx`）；**9 張卡**（萬美玲、洪孟楷、林俊憲、許智傑、邱若華、賴士葆、黃健豪、李昆澤、王安祥），**陳金德／陳雪生假卡未出現**（卡別無陳金德或陳雪生；陳雪生全文 0 次，陳金德僅出現在黃健豪卡引用的質詢原文，不是產卡委員）。未辨識 33/651＝5.07%、一人一卡 9/9＝100%；timing.csv 1989/1989＝100%。
- 91APP 基準（新 main）：1 張卡，基準詞 91APP／1329／480萬／280萬／10月16日／林宜敬／黃雅萍 正規化後皆在卡與原文中，數字 token 缺漏 `[]` → **事實差異 0**；timing-91app.csv 133/133＝100%。
- 未執行任何盲測場次；未啟動／未使用 Qwen4（llama-server）；未把內部判斷寫進公開 repo（main 僅程式碼／測試）。

## 每個動作起始／結束時間（毫秒）

| 動作 | start_ms | end_ms | duration_ms | started_at | ended_at | 明細 |
|---|---:|---:|---:|---|---|---|
| task_start_inspect_env | 1797644037133 | 1797644125443 | 88310 | 2026-12-19T09:33:57.133+08:00 | 2026-12-19T09:35:25.443+08:00 | 讀取任務、010 分支／outbox、main 64da6b9、009/010 回歸資料與程式碼 |
| merge_candidate_010 | 1797644133769 | 1797644137786 | 4017 | 2026-12-19T09:35:33.769+08:00 | 2026-12-19T09:35:37.786+08:00 | origin/handoff-task/010 併入目前在 main 的 011 分支，排除 handoff/outbox，候選 merge commit 66189dc |
| full_tests_candidate_tree | 1797644141229 | 1797644222705 | 81476 | 2026-12-19T09:35:41.229+08:00 | 2026-12-19T09:37:02.705+08:00 | 候選合併樹全套 unittest：Ran 313 tests in 81.045s, OK（0 fail/error/skip）；通過後才更新 main |
| update_and_push_main | 1797644233617 | 1797644236130 | 2513 | 2026-12-19T09:37:13.617+08:00 | 2026-12-19T09:37:16.130+08:00 | main 64da6b9 fast-forward 至 66189dc 並 push origin main |
| prepare_regression_scripts | 1797644236130 | 1797644277057 | 40927 | 2026-12-19T09:37:16.130+08:00 | 2026-12-19T09:37:57.057+08:00 | 準備新 main 的 91APP 與 2026-11-18 開發場回歸腳本（沿用 010 正式路徑設定） |
| run_91app_new_main | 1797644277057 | 1797644310110 | 33053 | 2026-12-19T09:37:57.057+08:00 | 2026-12-19T09:38:30.110+08:00 | 91APP 正式路徑基準重跑（新 main 66189dc, structured, Ollama qwen3.5:9b-mlx） |
| run_1118_production_regression_new_main | 1797644319426 | 1797645764037 | 1444611 | 2026-12-19T09:38:39.426+08:00 | 2026-12-19T10:02:44.037+08:00 | 2026-11-18 651 段回放＋真實姓名條 OCR（3 秒步進 2871 格）＋IVOD 嘗試＋structured（新 main 66189dc） |
| write_final_outbox | 1797645764037 | 1797645875121 | 111084 | 2026-12-19T10:02:44.037+08:00 | 2026-12-19T10:04:35.121+08:00 | 生成 011 outbox（report/cards/91app-check/run-metrics/timing/actions/suppressed/turns） |
| commit_outbox_to_task_branch | 1797645893870 | 1797645895921 | 2051 | 2026-12-19T10:04:53.870+08:00 | 2026-12-19T10:04:55.921+08:00 | commit 011 outbox 至 handoff-task/011 分支並 push（main 不含 handoff/outbox） |

逐段計時見 `timing.csv`（1989 列）與 `timing-91app.csv`（133 列）；完整動作明細另存 `actions.csv`。

## 驗證原始摘要

- 9 張卡成員：萬美玲, 洪孟楷, 林俊憲, 許智傑, 邱若華, 賴士葆, 黃健豪, 李昆澤, 王安祥
- 卡片來源：Counter({'LLM／Ollama（qwen3.5:9b-mlx）': 9})
- 要點數分布：{'4': 6, '5': 3}
- 未辨識：33/651 = 0.0507
- 抑制：25 筆；report 階段 4 筆
- timing.csv 完整率：1989/1989 = 1.0；timing-91app.csv：133/133 = 1.0
- 91APP 事實檢查：{'91APP': (True, True), '1329': (True, True), '480萬': (True, True), '280萬': (True, True), '10月16日': (True, True), '林宜敬': (True, False), '黃雅萍': (True, False)}；numeric_missing=[]；來源 LLM／Ollama（qwen3.5:9b-mlx）
