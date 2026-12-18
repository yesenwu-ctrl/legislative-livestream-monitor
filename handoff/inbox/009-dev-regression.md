# 009 開發場回歸評分（合併後 main）

上限：max_turns=80、max_cost US$2、timeout 3600s。第 30 turn 前先把可評分的 outbox 草稿寫出並 commit，之後只做修正。

模型限制：白天禁用 Qwen4（llama-server 不得啟動），摘錄用本機 qwen3.5:9b-mlx；GLM-5.3 只用於必要的 code 修正，本輪原則不改 code。

背景：008 已合併 002–006 進 main（64da6b9），但未給回歸 /100 分數。使用者決定先補回歸評分，守住 75 再選盲測。

## 任務
1. 用 main 最新版（記錄 commit hash，須為 64da6b9 或其後）重跑開發場 2026-11-18 交通委員會，生產設定全開（姓名條 OCR、IVOD 名單），不得降級；有降級必須明說。
2. 附卡片原文全份、卡數、未辨識率、一人一卡統計、91APP 差異數、timing.csv（完整率 100%、ISO 起訖）。
3. 不要自評分數；原始資料交 Muse 用委員會 rubric 評分。
4. 盲測場次禁止調參：2026-03-18/04-08/10-28、2026-12-09/11-09/11-11。

## 回報（outbox/009-dev-regression/）
- report.md：commit、設定、開始/結束時間（毫秒）、異常與降級情形。
- 卡片原文、timing.csv。

邊界：不改 main；不把內部判斷寫進公開 repo；完成後 STATUS 改待評分。
