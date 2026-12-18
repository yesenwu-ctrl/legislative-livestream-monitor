# 008 合併 002–006 修法進 main（使用者已核准）

上限：max_turns=80、max_cost US$2、timeout 3600s。第 30 turn 前先把可評分的 outbox 草稿寫出並 commit，之後只做修正。

背景：盲測第二輪 31/100，根源是跑 main 9a76590 舊版，002–006 修法未合併。GitHub 上只有 handoff-task/002a-identity-points 與 handoff-task/002b-signal-readable 分支；004–006 改動只在本機 worktree，未推上 GitHub。

## 任務步驟
1. 收集 004–006 本機 worktree 改動，整理成可合併狀態，推上任務分支（不得遺失；找不到改動就停下回報，不要重寫）。
2. 將 002b 分支（含 002a）與 004–006 改動合併進 main。合併前跑全部測試，測試不過不合併、停下回報。
3. 修盲測暴露的接線問題：牆鐘 OCR 卡死（frame-0 slowdown）、IVOD 發言名單接線、姓名條 OCR 命中 0 的原因。修完用開發場 2026-11-18 回歸，確認守住 75 水準（卡數、未辨識率、一人一卡、91APP 差異 0）。
4. 合併後記錄 main 新 commit hash；之後所有盲測與正式路徑一律跑 main 最新版，任務 prompt 必須註明 commit。

## 回報（outbox/008-merge-to-main/）
- report.md：合併清單（分支、commit、檔案）、測試結果、開發場回歸數字、main 新 hash、每個動作起始/結束時間（毫秒）。
- timing.csv：逐段計時完整率 100%。
- 找不到 004–006 改動或測試失敗時，報告寫明卡在哪，不要硬合併。

邊界：使用者已核准合併進 main；不把內部判斷寫進公開 repo；完成後 STATUS 改待評分。盲測場次（12/09、11/09、11/11 及舊三場）不得用於調參。
