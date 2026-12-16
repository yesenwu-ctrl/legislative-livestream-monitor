# 立法院直播監測（立法院交通委員會）

把立法院委員會的直播／重播，轉成可追蹤的質詢紀錄：**即時通報 → 會後摘要 → 核對與管考**，
並把每一則提醒連回 YouTube 的正確時間點。

- 目前版本：**v14（策略定案迭代一為底＋姓名條鎖定＋IVOD 發言名單＋AI 仲裁標記；ASR 本機 Breeze-ASR-25 優先、Qwen3-ASR-zh-TW 備援；詳 docs/specs/STRATEGY-ITERATION1-20261216.md）**，程式在 `monitor/`
- 最近驗證場次：**115/11/09 交通委員會第 5 次會議**（YouTube `4cwq3yZgcSU`）、**115/11/18 第 7 次會議**（`UzvrEwwLUCk`）
- 通報通道：**Google Chat（主，待 webhook 啟用）＋ LINE 群組「立院直播通報」（輔）**
- 原則：原文逐字稿是證據、不可改；數字／期限／人名不得被摘要改寫；內部判斷（應分派、應做什麼）只進 Google Chat，不進 LINE


## 兩大功能（雙線架構）

同一份 ASR 逐字稿、兩條處理線：

1. **即時通報（時效優先）**：A 委員質詢結束後立刻摘要重要資訊送出，讓單位先知悉；標「未經核對」。AI 參與：單次 LLM 結構化摘錄（alert_format），不可用時規則 excerpt。
2. **會後整理（完整正確）**：會議結束後彙整所有委員質詢回報單位參考；時間充裕，走順稿→Subagent1 字詞/人名稱謂檢查→定版卡片→Subagent2 語意檢查（有問題回順稿，上限2次）→送出＋期限管考。會後版同時核對即時版，錯誤發更正。

```mermaid
flowchart TD
  A[ASR逐字稿+角色標示<br/>原文存證] --> B[功能1 即時通報<br/>快速摘錄→定版卡片]
  A --> C[功能2 會後整理<br/>順稿→Subagent1檢查→定版格式]
  C --> D{Subagent2 語意檢查}
  D -->|有問題| C
  D -->|無誤| E[送出+追蹤<br/>Google Chat主/LINE輔/管考]
  B --> E
```

---

## 1. 快速開始

```bash
# 1) 環境（macOS Apple Silicon）
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
brew install ffmpeg                    # 音訊解碼
# 2) 金鑰放 macOS Keychain（不要寫進檔案）
security add-generic-password -s pi-line-channel-token  -a "$USER" -w '<LINE token>'
security add-generic-password -s pi-line-channel-secret -a "$USER" -w '<LINE secret>'
security add-generic-password -s gchat-webhook-url      -a "$USER" -w '<Google Chat webhook>'
security add-generic-password -s gemini-api-key         -a "$USER" -w '<Google AI Studio key>'  # 即時摘錄首選（Gemini Flash）
cp .env.example .env && chmod 600 .env # 只放 LINE_USER_ID / LINE_GROUP_ID
# 3) 測試
.venv/bin/python -m unittest discover -s tests
```

---

## 2. 目錄結構與「資料放哪裡」

```
.
├─ monitor/               # 程式（9+ 模組，見第 4 節）
├─ tests/                 # 147 個單元測試（mock，不需網路）
├─ keywords.yaml          # 三層關鍵詞、近形詞校正（ASR 誤聽 → 正確詞）
├─ legislators.yaml       # 立委名冊（官方來源）＋官員名冊＋別名
├─ requirements.txt
├─ .env.example           # 只放非機密設定；真正 .env 由使用者建立（gitignore）
├─ .gitignore
├─ scripts/
│  ├─ backup.sh           # 備份程式＋文件＋DB（保留最近 10 份）
│  ├─ run_monitor.sh      # 執行監測包裝（自動選 venv）
│  └─ send_summary.sh     # 產出第 2 階段會議摘要
├─ docs/
│  ├─ specs/              # 規格：TESTING、LINE-SETUP、P0、THREE-STAGE
│  ├─ reports/            # 成果報告、跨模型判讀、各輪驗收、程式說明
│  ├─ p0-1/               # P0-1 兩階段順稿檢查（原文/順稿/差異清單/README）
│  └─ cross-model/        # 三個模型的原始判讀輸出＋prompt
├─ outputs/               # 產出（不進版控）
│  ├─ 1109/               # 11/09 逐字、B 式摘錄、詳版摘要
│  └─ 1118/               # 11/18 逐字稿 PDF/MD/JPG、會議摘要
├─ data/                  # 執行資料（不進版控）
│  ├─ db/                 # SQLite（sessions/segments/alerts/line_pushes/followups）
│  ├─ transcripts/        # 全檔逐字稿 JSON、文字檔
│  ├─ audio/              # 下載的音訊（大檔）
│  └─ measurements/       # 實測 log（B1/B2、額度驗證）
└─ archive/               # 開發端原始 v1–v4 zip、舊版整合包（不進版控）
```

### 資料的儲存／備份／調用規則

| 種類 | 放哪裡 | 是否進版控 | 備份方式 | 調用方式 |
|---|---|---|---|---|
| 程式、測試、設定、名冊、文件 | 根目錄／`docs/` | ✅ 進 git | `scripts/backup.sh` | 直接執行 |
| 憑證（LINE token/secret、Google Chat webhook） | **macOS Keychain** | ❌ 絕不 | 不備份（可重新發行） | 程式以 `security` 讀取 |
| 非機密 ID（LINE userId/groupId） | `.env`（權限 600） | ❌ | 可備份（非機密） | `line.load_token` 旁讀 `.env` |
| SQLite（逐字稿、提醒、管考、推播對帳） | `data/db/` | ❌ | `scripts/backup.sh`（含 DB） | `--db data/db/<場次>.db` |
| 逐字稿 JSON／文字 | `data/transcripts/` | ❌ | 同上 | `--text-file`、`turn_summary` |
| 音訊 | `data/audio/` | ❌ | 不備份（可重下） | `--file data/audio/...` |
| 產出（摘要 md/pdf/jpg、逐字稿 PDF） | `outputs/<月日>/` | ❌ | 手動保存 | 開檔／上傳 Drive |
| 舊版 zip、舊整合包 | `archive/` | ❌ | 不備份 | 僅供比對 |

**規則一句話**：`git` 只追程式與文件；`data/` 與 `outputs/` 是機器產物；金鑰永遠只在 Keychain。

---

## 3. 三階段使用方式

### 第 1 階段：即時通報（速度優先）

```bash
# 不分紅黃：命中數位產業署業務就通報
./scripts/run_monitor.sh data/audio/1109-重播.m4a \
  --stage1 --gchat-dry-run \
  --line --line-group-id "$(grep LINE_GROUP_ID .env | cut -d= -f2)" \
  --line-user-id "$(grep LINE_USER_ID .env | cut -d= -f2)" \
  --meeting "立法院第11屆第6會期交通委員會第5次全體委員會議" \
  --db data/db/1109.db
```

- `--stage1`：不分級、即時推；LINE 卡片只放公開事實（委員、議題、時間、引句、連結）
- `--gchat`：Google Chat 主通道（含「應分派」「摘要」等內部判斷）；webhook 未設定時自動跳過
- LINE 額度：50%/80% 提醒、90% 改推個人；每則以「群組人數」計費，寫入 `line_pushes` 對帳

### 第 2 階段：會後摘要（完整優先）

```bash
./scripts/send_summary.sh data/db/1109.db 1 \
  "立法院第11屆第6會期交通委員會第5次全體委員會議" \
  "https://www.youtube.com/watch?v=4cwq3yZgcSU" "2026-11-09" outputs/1109
```

產出 `會議摘要.md` / `.pdf`：固定欄位（會議、日期、時間、連結；每則委員／議題／要求／期限／
委員說明／受質詢者回應／應分派／時間戳連結；結尾統計）。Drive 上傳待 Google 認證。

### 第 3 階段：核對版與追蹤（正確優先）

```bash
# 逐字順稿＋差異比對：見 docs/p0-1/README.md（sub agent 兩階段）
# 期限管考與提醒（今天＝2026-11-29 模擬）
.venv/bin/python -m monitor.tracking --db data/db/1109.db --session 1 \
  --base-date 2026-11-09 --today 2026-11-29 --gchat-dry-run
```

- 管考表 `followups`、提醒 `reminders`（到期前 3 天／當天／逾期每週一，去重）
- 更正訊息：`monitor.gchat.send_correction(client, thread_key, 原文, 更正後)`

---

## 4. 模組一覽（`monitor/`）

| 模組 | 用途 |
|---|---|
| `cli.py` | 命令列：來源、模型、LINE／Google Chat、驗證 |
| `pipeline.py` | 音訊→VAD→轉錄→關鍵詞→DB→通報（含跨段上下文） |
| `segment.py` | 能量 VAD（自適應門檻、強制切分重疊） |
| `keywords.py` | 三層分級、正規化（NFKC/空白/大小寫/繁簡）、去重簽章、校正表 |
| `extract.py` | 委員追蹤（唱名）、名冊拼音校正、要求／期限抽取、摘要句 |
| `line.py` | LINE client、額度、冪等、Flex 卡片、90% 降個人 |
| `line_webhook.py` | 一次性 webhook（驗簽、取 userId/groupId、寫 .env） |
| `gchat.py` | Google Chat webhook、thread、更正訊息 |
| `summary_doc.py` | 第 2 階段摘要（固定欄位＋統計） |
| `detail_doc.py` | 詳版六塊格式（一句話／背景／質詢重點／回應／數字表／待追蹤） |
| `turn_summary.py` | 整段質詢三行摘要（本機 LLM）＋合併通報檔 |
| `qa_pdf.py` | 逐字稿節錄 PDF／MD／JPG |
| `tracking.py` | 期限解析、管考表、提醒（去重） |
| `screen_id.py` | 畫面辨識備詢人／發言委員（發言登記表紅底 OCR） |
| `notify.py` | Alert 資料結構、主控台輸出、Fanout |
| `storage.py` | SQLite schema／migration（segments/alerts/line_pushes/followups） |

---

## 5. 測試與品質

```bash
.venv/bin/python -m unittest discover -s tests   # 147 tests
```

- 全部以 mock／本地資料執行，不需網路、不會消耗 LINE 額度
- 事實護欄：`monitor/../docs/p0-1/check_guard.py`（原文雜湊＋事實 token 對照，事實差異必須 0）
- 名冊校正回歸案例：萬美林→萬美玲、洪夢凱→洪孟楷、徐務鬼→徐富癸、洪玉祥→洪毓祥、
  油耗→游顥、黃亞萍→黃雅萍、蔡芙蓉→蔡福隆、陳慶榮→陳清龍；李坤哲不得變成李坤城

---

## 6. 版控規則（給未來的自己）

1. **commit 只含**：`monitor/ tests/ docs/ scripts/ keywords.yaml legislators.yaml README.md requirements.txt .env.example .gitignore`
2. **絕不 commit**：`.env`、任何 token／secret／webhook URL、`data/`、`outputs/`、`archive/*.zip`
3. 每次跑完一場會議：
   - DB 進 `data/db/<YYYYMMDD>.db`（不進 git）
   - 產出放 `outputs/<MMDD>/`（不進 git）
   - 若修改程式／名冊／關鍵詞 → commit 一則，訊息寫「場次＋改了什麼」
4. 備份：`scripts/backup.sh`（程式＋文件＋DB，保留 10 份）
5. 名冊／關鍵詞變動需附來源（官方網址或使用者確認），寫在 yaml 的 `sources`

---

## 7. 已知限制

- Google Chat webhook 需 Workspace 管理員開放；未開放前只走 LINE（規格允許）
- Google Drive 上傳尚未實作（第 2 階段目前產本機 md/pdf）
- 委員／備詢人辨識以「主席唱名＋名冊拼音＋畫面名牌 OCR」為準，無人聲分離；剪輯版或無唱名段落會標「未辨識」
- ASR 仍有同音錯字（例：稅出／歲出、巡答／詢答），靠 `keywords.yaml` 的 `corrections` 於比對層修正，逐字稿保留原文
- 本機 LLM 摘要可能轉述失準，提交前需人工核對；事實護欄只保證「不新增原文沒有的數字／期限／人名」
- Whisper 中文若無 initial_prompt 幾乎不吐標點（加 prompt 又會在名單段幻聽）→ 顯示層用 LLM `--punctuate` 只加標點（字元護欄）；
  幻聽防線：`--vad auto` 預設用串流 Silero VAD（靜音不進解碼器）＋`compression_ratio_threshold=2.0`＋重複迴圈/幻聽黑名單偵測＋失敗段重解碼一次

---

## 8. 文件索引

| 文件 | 內容 |
|---|---|
| `docs/specs/THREE-STAGE-REPORTING-SPEC-20261215.md` | 三階段通報規格（現行主規格） |
| `docs/specs/OPTIMIZATION-P0-SPEC-20261215.md` | P0 規格（P0-3 已被三階段取代） |
| `docs/specs/LINE-SETUP.md` | LINE 官方帳號設定與 webhook 取 ID 流程 |
| `docs/specs/TESTING.md` | 驗收標準（安裝／轉錄／分級／連結／效能） |
| `docs/p0-1/README.md` | 逐字稿順稿「不可改事實」兩階段檢查 |
| `docs/reports/成果說明報告-20261215.md` | 目前成果與現況總覽 |
| `docs/reports/判讀報告-跨模型-20261214.md` | 3 模型盲判 25 項缺陷 |
| `docs/reports/驗收-V3…`、`驗收-V4…`、`修正-V4…` | 各輪回歸驗收 |
| `docs/reports/程式使用說明-v8.md` | 程式層使用說明（v8 版，含舊旗標） |

## 影像截圖輔助辨識（screen_tracker）

`--file`/`--url` 有影片來源時預設啟用（`--no-screen-id` 關閉，
`--screen-interval` 調間隔，預設 3 秒）：每間隔抽影格 OCR 發言登記表
紅底列（`monitor/screen_id.py`），多數決平滑後與主席唱名仲裁——
一致標畫面佐證、唱名缺失由畫面補位；衝突時連續截圖取證：畫面
訊號在 1 分鐘內持續一致（60 秒窗內成功讀取 ≥16 格、同一委員佔
≥90%、首末間隔 ≥54 秒；OCR 空讀不計分母）則依截圖修正歸屬並
記錄「唱名X→畫面Y」，未達持續一致才標【待核對】記錄兩方證據。答詢者第一版以交接語（「請副署長說明」）+官員名冊辨識；
畫面官員名牌辨識為第二階段，待本機影格驗證名牌位置（未完成）。
本機相依：`brew install tesseract tesseract-lang`（含 chi_tra）與 ffmpeg；
缺相依或 OCR 失敗時自動停用並在 stderr 明示，行為與未啟用相同。

## v14 影像新模式：YouTube 姓名條（name_strip）

來源分工：音源以 IVOD 為主、影像用 YouTube 國會頻道輔助（左右
直式姓名條是國會頻道 overlay，IVOD 版沒有）。`--screen-video <YT
直播/回放>` 啟用：固定座標裁切左（質詢者）右（備詢者）姓名條，
每 3 秒 OCR 一格（即抽即丟、背景平行不擋 ASR），名冊模糊比對＋
多格投票，60 秒持續一致依截圖（門檻同上）。同格 OCR 底部牆鐘
時間戳對齊 IVOD 音源（IVOD 牆鐘每 10 分鐘重校漂移，輪次交界
±30 秒保護帶不做逐段修正，牆鐘漏讀 >2 分鐘降級整輪佐證並明示）。
整輪鎖定質詢者/備詢者一對名字，段落歸屬二選一（交接語＋內容
判讀）；判不出的疑難段逐幀嘴型仲裁（介面先行，本機 Apple
Vision/MediaPipe 實測後接）。OCR 本機 Apple Vision 優先，
tesseract chi_tra 備援（實測直式堆疊字命中率低，單格不可靠）。

## IVOD 來源依據與發言名單主訊號（ivod_speech，直播限定）

來源：https://ivod.ly.gov.tw/index（2026-12-16 查證）。
最新實況 `/Live`、會議預報 `/Forecast`、會議隨選 `/Demand`
（以委員查詢＝委員發言片段含發言起訖時間、以主辦單位查詢、
進階查詢；完整影片頁含公報連結、會議相關資料、發言紀錄）。
單一會議頁 `/Live/Single/{comtid}/{meetid}/live/{HH:MM}` 有
「會議狀態及發言名單（每分鐘更新一次）」：會議狀態、發言名單
（發言中/發言完畢/不在場）、出席/列席委員發言時間。
取得方式：頁面 JS 每 60 秒 POST `/Live/Status`
（comtid/order/meetid/mettyp＋CSRF，值取自頁面
`setStatusParm`）回 JSON `speech:[{order_,ch_nam,stausa}]`
（3=發言中、2=發言完畢、1=待發言、0=不在場）與
`menu:[{status,speech_time,guest_speech_time,...}]`；
委員會清單 POST `/Live/FetchCommInfo` 回 HTML fragment。
精度：每分鐘更新，輪次交界誤差最長約 60 秒，交界 ±60 秒
保護帶內不單獨修正。仲裁優先序：IVOD 發言名單（質詢者
主訊號）> YT 姓名條 60 秒持續一致 > 主席唱名；備詢者靠
YT 姓名條右側＋交接語。回放無此即時資料，降級姓名條/唱名
並明示。介面：`monitor/ivod_speech.py`（mock 測試見
`tests/test_ivod_speech.py`）。
