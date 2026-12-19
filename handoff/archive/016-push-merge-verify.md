# 016 推 014b 合併上 GitHub 並驗證（使用者核准合併與推送）

上限：max_turns=80、max_cost US$2、timeout 3600s。第 30 turn 前先寫可評分 outbox 草稿並 commit。
模型限制：白天禁用 Qwen4（llama-server 不得啟動），摘錄本機 qwen3.5:9b-mlx。

背景：014b 報告宣稱合併 main ceada7e，但 GitHub main 仍 66189dc915，合併只在本機。使用者決定：直接推上 GitHub 再驗證。

## 任務
1. 把本機 014/014b 合併結果推上 origin/main，記錄新 main commit，確認 GitHub 上可見（push 後 fetch 核對）。
2. 在推上後的 main 上驗證：全部測試通過、開發場 2026-11-18 回歸（9/9一人一卡、假卡0、矛盾正確標記零誤標、91APP差異0、未辨識<8%、timing完整）。
3. 穩定性照實記錄：回歸跑幾次、每次結果，不得只報成功那次。
4. 禁止用盲測場調參/驗證。報告含每動作起訖時間（毫秒）。
完成 STATUS 改待評分。
