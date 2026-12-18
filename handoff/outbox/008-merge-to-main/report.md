# 008 合併 002–006 修法進 main（草稿，後續修正）

- 起始時間：2026-12-19T06:31:34.659+08:00（1797633094659 ms）
- 草稿產出時間：2026-12-19T06:41:57.546+08:00（1797633717546 ms）

## 已完成（草稿）
1. 004–006 本機 worktree 改動已確認存在（004=`152a7aa`、005=`5eefcac`、006=`bc4a3d4`，皆非重寫），並推送任務分支：
   - `origin/handoff-task/004-readable-attribution` @ `152a7aa`
   - `origin/handoff-task/005-readable-attribution-v2` @ `5eefcac`
   - `origin/handoff-task/006-residual-fixes` @ `bc4a3d4`（含 002a `7468073`、002b `9b2dcca`、004、005、006）
2. 合併前於 006 分支跑全套測試：`Ran 300 tests in 97.048s`、`OK`。
3. 已合併 002–006 程式碼／測試進 main（排除 `handoff/outbox` 內部報告），main 中間 commit：`a0f03b85c21f194e71e85da14b7649025960fecb`。
   - 合併檔案：`correction-glossary-breeze-20261218.yaml`, `keywords.yaml`, `monitor/{alert_format,cli,committee,extract,gchat,line,notify,pipeline,residual_checks,smoothing,storage,timing,turn_summary}.py`, `tests/{test_alert_format,test_committee_identity,test_monitor,test_residual_checks,test_task005_guards}.py`。

## 待修與待補（本檔為第 30 turn 前草稿）
- 牆鐘 OCR 卡死（frame-0 slowdown）：待修 `NameStripTracker._ensure_calibrated` 重複抽 t=0 與單格牆鐘誤讀。
- 姓名條 OCR 命中 0 原因：待修牆鐘裁切框（1280x720 實際牆鐘被原 `WALL_CLOCK_BOX` 裁掉前段）與 offset 被單次誤讀鎖死。
- IVOD 發言名單接線：待確認／補強正式路徑與測試。
- 開發場 2026-11-18 回歸與 timing.csv 逐段完整率 100%：待最終執行後補上。
- 最終 main 新 hash：待修正合併後更新。
