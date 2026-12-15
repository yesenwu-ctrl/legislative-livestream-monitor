# Whisper 重複幻聽防護規格（2026-12-15）

## 先修正上一則建議的兩處

1. **Silero 不能直接在直播模式「預設開啟」**
   - 現況：`monitor/segment.py` 的 Silero 是批次檔案模式；`monitor/cli.py` 明確禁止 `--url` 與 `--vad silero` 併用；`monitor/pipeline.py` 會先把全部音訊讀進 buffer 才切段。
   - 若要直播用，必須另外實作串流版 Silero segmenter（逐 chunk 餵入、保留模型狀態、即時吐段），不能只改預設值。
   - `requirements.txt` 中 `silero-vad` 目前是註解掉的選用依賴；啟用前要確認本機已安裝，且缺席時要明確報錯或明確記錄降級，不可靜默失效。

2. **`condition_on_previous_text` 其實已經關閉**
   - 現況：`monitor/pipeline.py` 的 `Transcriber.transcribe()` 已在 API 支援時傳入 `condition_on_previous_text=False`。
   - 不需要再改；驗證時只需確認本機 mlx-whisper 版本的 `transcribe` 簽名包含此參數。

## 現況對照

| 防線 | 現況 | 缺口 |
|---|---|---|
| VAD 切靜音 | 直播用能量 VAD；Silero 僅批次檔案模式 | 直播串流 Silero 未實作 |
| condition_on_previous_text | 已設 False（API 支援時） | 只需本機確認參數存在 |
| 解碼門檻 | 未傳入，使用 mlx-whisper 預設（compression 2.4 / logprob -1.0 / no_speech 0.6） | 可收緊，但須量測副作用 |
| 已知幻聽句黑名單 | 無 | 「請不吝點讚」等開頭靜音幻聽未濾 |
| 重複偵測 | 僅 `is_hotword_echo()`（熱詞回聲／單一 token 佔多數） | 一般重複句（非熱詞）未偵測 |

## 建議實作（三項，依優先序）

### 1. 黑名單＋一般重複偵測（後處理，先做）
- 已知幻聽句清單（可擴充）：請不吝點讚、訂閱頻道、謝謝觀看、字幕由…提供等；只刪該句，不刪整段，避免誤殺同段真實發言。
- 一般重複偵測：同一子句在一段內重複 ≥3 次時折疊為一次，並把該段標記 `suspect_hallucination` 存入 DB，供會後整理（第 2/3 階段）音檔交叉核對；不要靜默丟棄整段。
- 標記要能出現在會後核對清單中；即時通報若命中標記，卡片照常送出但加註「未經核對」既有標示即可，不另加噪音。

### 2. 解碼門檻收緊（需 A/B 量測，不可直接定版）
- 候選值：`compression_ratio_threshold=2.0`、`logprob_threshold=-0.8`、`no_speech_threshold=0.5`。
- 注意：門檻觸發的是「以更高溫度重解碼」，不是直接丟棄；可能增加延遲，也可能改變原本正確的文字。必須用同一段音檔 A/B 比較後才定版。
- 傳入方式比照 `condition_on_previous_text`：先檢查 API 簽名支援才傳，避免舊版 mlx-whisper 直接報錯。

### 3. 串流 Silero VAD（直播模式，工程量最大）
- 實作串流 segmenter：16kHz、逐 chunk 推論、保留狀態、pre-roll 與 overlap 行為比照現行 EnergySegmenter（max 15s、overlap 1.5s、min 0.4s）。
- 保留 `--vad energy` 作為 fallback；`--vad silero` 允許與 `--url` 併用後，移除 cli.py 的禁止檢查。
- silero-vad 未安裝時明確報錯（比照 OpenCC 缺席拒絕執行的原則），不可靜默退回能量 VAD 卻宣稱用了 Silero。

## 測試標準
- 單元測試新增：黑名單只刪句不刪段、重複 ≥3 次折疊＋標記、正常發言（含委員重複強調同一句兩次）不誤刪。
- 既有全套測試全過（目前 155 個）。
- 門檻傳入有簽名檢查測試（mock 不支援該參數的 transcribe 不應報錯）。

## 驗證標準（本機 M3 Max 實跑）
- 開頭靜音段（2026-11-18 重播 0–627s）：產出逐字稿中幻聽句 = 0。
- B2 段（27:00–37:00）：四個專有名詞正確率不低於現行水準（100%），32:42 段落內容不被覆蓋。
- 門檻 A/B：同一音檔比較預設值 vs 收緊值的逐字稿差異、段數、總耗時；延遲增加須量化回報。
- 若做串流 Silero：直播模擬（--file --realtime）下第一段逐字稿出現時間與能量 VAD 版比較，不得明顯變慢；休會靜音段不產出幻聽。

## 回報資訊
- 每項實作的 commit、測試數（新增/全過）。
- 開頭靜音與 B2 的實跑結果數字（幻聽句數、專有名詞正確率、耗時）。
- 門檻 A/B 的差異清單與最後採用的值及理由。
- 串流 Silero 是否完成；未完成時明確說未完成，不要以批次版充數。
- 任何降級或 fallback 發生時，記錄原因與影響範圍。
