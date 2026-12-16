# 本機依賴清單（2026-12-16 更新）

## 硬體
- M3 Max，36GB RAM，1TB

## 轉錄
- Breeze-ASR-25（Maxkuo/Breeze-ASR-25-mlx-q8，MediaTek-Research/Breeze-ASR-25 的 MLX 8-bit 直轉；程式預設 ASR，2026-12-16 定案）
- 備援：large-v3-turbo（mlx-community/whisper-large-v3-turbo）、Qwen3-ASR-zh-TW
- Silero VAD 串流切段（需 torch）
- OpenCC 簡轉繁、pypinyin 姓名校正

## 摘錄/順稿模型
- 即時線：Google AI Studio API（Gemini）為原則，只送公開質詢原文；退回 Ollama qwen3.5:9b-mlx；再退回規則式
- 會後線：本機主力 qwen4 走 llama.cpp：Qwen4-35B-A3B-GGUF:Q4_K_XL（使用者 2026-12-16 提供）做順稿、彙整、雙重檢查

## 推播
- Google Chat Space webhook（主，需 Workspace 管理員開放）
- LINE 官方帳號「公務龍蝦」（輔助，額度 200/月）

## 金鑰
- 全部 macOS Keychain：LINE secret/token、Google Chat webhook URL、Gemini API key
- 不進 git、不進聊天

## 已移除/降級依賴
- LINE 不再是主通道，驗證階段不跑 LINE
- 即時摘錄不再只靠本地 Ollama
- 數位發展部不再過濾，即時通報人為判斷

## 確認事項（2026-12-16）
- Google Chat webhook：Workspace 已開放
- 即時摘錄模型：AI Studio 免費 key + Gemini Flash 系列為首選，本地 9B 退回；OpenCode 不採用（多一層轉接）
