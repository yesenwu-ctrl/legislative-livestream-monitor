# 本機實測：Breeze-ASR-25 定案與姓名條 OCR 引擎選擇（2026-12-16）

機器：MacBook（M3 Max, 36GB RAM），macOS 26.7.3。

## 1. ASR：預設定案 Breeze-ASR-25

- 程式預設 `monitor/pipeline.py`：`DEFAULT_MODEL = "Maxkuo/Breeze-ASR-25-mlx-q8"`
  - 來源：`MediaTek-Research/Breeze-ASR-25`（台灣華語微調 Whisper large-v2）的 MLX 8-bit 直轉，
    未再訓練；本機 HF 快取已有（`~/.cache/huggingface/hub/models--Maxkuo--Breeze-ASR-25-mlx-q8`）。
  - 離線可載入（`HF_HUB_OFFLINE=1` hs 已驗證）。
  - 策略依據：`docs/specs/STRATEGY-ITERATION1-20261216.md`（IVOD 錯誤率 5.50% 優於
    Qwen3-ASR-zh-TW 6.82%，繁體與專有名詞全對、靜音全空）。
- 備援：`Qwen3-ASR-zh-TW`（策略文件，尚未進程式）、`mlx-community/whisper-large-v3-turbo`
  （舊預設，可用 `--model` 覆寫）。
- 注意：Breeze 原生無標點；顯示層沿用 LLM 補標點＋字元護欄（去標點後必須逐字等於原文）。
- 測試：新增 `tests/test_wiring.py::test_default_asr_is_breeze`；全套 264 測試 OK。

## 2. 姓名條 OCR：chi_tra_vert 取代 chi_tra（Apple Vision 不採用）

### 問題

`monitor/name_strip.py` 的左右姓名條是國會頻道 overlay 的**直式堆疊字**（例如「王」在上
「美」在中「惠」在下），原設定 `_ocr(p, "chi_tra", psm=5)` 是給水平文字用的，直式讀成亂碼。

### 合成測試（6 個姓名 × 3 字級 40/56/72px，深底白字、直式堆疊）

| 引擎／設定 | 40px | 56px | 72px | 完全正確 |
|---|---:|---:|---:|---:|
| tesseract `chi_tra` psm 5（原程式） | 0/6 | 0/6 | 0/6 | 0/18 |
| tesseract `chi_tra` psm 6 | 0/6 | 0/6 | 0/6 | 0/18 |
| **tesseract `chi_tra_vert` psm 6** | **4/6** | 3/6 | 3/6 | **10/18** |
| Apple Vision（VNRecognizeTextRequest，zh-Hant，accurate） | 0/6 | 0/6 | 0/6 | 0/18（全回空） |

- `chi_tra_vert` 錯誤集中在較難字：「黃雅萍」的「萍」→「薄」、兩字名「游顥」→ 空／誤字；
  這類殘字可由既有「名冊模糊比對＋多格投票／60 秒持續一致」吸收。
- Apple Vision 對**水平**中文很強（真實截圖卡片 11 條全讀出、約 10–70ms/格），
  但對直式中文在 revision 2/3、zh-Hant/zh-Hans、自動語言偵測、accurate/fast、墊大畫布
  等變體下都回空 → 不適合作姓名條主引擎，也不需新增 pyobjc 相依。
- 把直式圖旋轉 90° 也沒用：中文字形會橫躺，兩種引擎都讀不出來。
- 速度不是瓶頸：tesseract 每次約 70–100ms（含開行程）、每 3 秒才抽 1 格。

### 真實影格驗證（11/18 VOD `UzvrEwwLUCk`，01:07:50–01:07:56，720p，12 格）

真實 overlay 版面：左側紅底直書「立法委員」＋白底直書「林俊憲(民)」；右側紅底直書
「數發部長」＋白底直書「林宜敬」；底部水平牆鐘「11-18-115 10:04:16」。

| 設定 | 左姓名條（林俊憲(民)） | 右姓名條（數發部長 林宜敬） |
|---|---|---|
| `chi_tra` psm 5（原程式） | 亂碼（0 次正確） | 亂碼（0 次正確） |
| `chi_tra_vert` psm 6 | 亂碼（0 次正確） | 亂碼（0 次正確） |
| **`chi_tra_vert` psm 5** | 讀出「林 俊憲 ( 民 )」 | 讀出「數 發 部 長 林 宜 敬」 |

- 姓名條是多欄版面（紅欄職稱＋白欄姓名），psm 6 假設單一區塊會把兩欄混讀，故用 psm 5（自動版面）。
- 實跑 `ocr_strip_frame` 12 格：左側模糊比對命中 林俊憲 7/12、右側 林宜敬 6/12；
  未命中格為該影格裁切區含簡報文字干擾，由既有「多格投票＋60 秒持續一致」濾除。
- 牆鐘：`chi_tra` 各 psm 皆讀不出；**`eng` psm 7** 讀出「10:04:16」（時間正確，parse 成功），
  12 格中 10 格可讀（36254–36259 秒，對應畫面 10:04:16）。日期前綴「11-18-115」偶爾漏讀，
  但 `parse_wall_clock` 只需 HH:MM:SS。

### 變更

- `monitor/name_strip.py::ocr_strip_frame`：
  - 左／右姓名條：`chi_tra_vert`、`psm=5`
  - 底部牆鐘（水平日期時間）：`eng`、`psm=7`（不可套直式中文模式）
- 文件：`docs/specs/LOCAL-DEPENDENCIES-20261216.md` ASR 段落更新。
- 影格格式：`NameStripTracker._default_sample` 由 `frame.jpg`（ffmpeg q3）改為 `frame.png` 無損——
  同一片段實測左側姓名條命中由 4/34 提升至 15/34（JPEG 壓縮傷細筆畫）。
- 回歸測試：`tests/test_name_strip.py::OcrEngineTest`（確認左右用 chi_tra_vert/5、牆鐘用 eng/7）。
