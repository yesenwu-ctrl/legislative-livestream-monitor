## 缺陷（依嚴重度排序）

---

**1. 嚴重度：high**
**位置：** `monitor/pipeline.py:43-50`（`pcm_chunks_from_file`）、`monitor/pipeline.py:78-86`（`_read_pcm`）、`monitor/cli.py:73-80`
**症狀：** ffmpeg／yt-dlp 失敗（檔案不存在、格式不支援、直播已結束、地區限制、網址打錯）時完全沒有錯誤傳遞：子程序 stderr 印一堆訊息，但 generator 直接 yield 0 個 chunk，`run_pipeline` 回傳 `{segments:0, alerts:0}`，CLI 印「完成：0 個語音段、0 則提醒」並 **exit code 0**，還在 DB 留下一筆空 session。整場質詢 100% 漏報，使用者以為跑完了（典型靜默失效）。
**觸發／重現：**
```bash
python -m monitor --file /tmp/nonexist.m4a --no-asr --db /tmp/t.db ; echo "EXIT=$?"
# → 完成：0 個語音段、0 則提醒   EXIT=0
```
（已實測：不存在的檔案與壞檔皆回傳 0）
**建議修法：** `_read_pcm` 結束後檢查 `proc.wait()` 的 returncode，非 0 就 raise RuntimeError；`run_pipeline` 結束後若 `stats["segments"]==0` 且未設 `--no-asr`/未達 max-seconds，也要報錯並非零退出。

---

**2. 嚴重度：high**
**位置：** `monitor/keywords.py:89-90`（`_hits` 純 `w in text`）、`keywords.yaml:14-45`
**症狀：** 關鍵詞比對無任何正規化（空白、大小寫、全形/半形、繁簡、別名），而 yaml 裡本身就寫了含空格與英文大小寫的词。ASR 輸出只要差一個空格或大小寫就整條漏報：`AI 產品評測`/`主權 AI`/`KPI`/`MyData` 全部命中失敗。
**觸發／重現：**
```python
from monitor.keywords import load_keywords, match_text
KW = load_keywords("keywords.yaml")
for t in ["AI產品評測的結果如何", "主權AI發展", "這個案的kpi怎麼訂", "mydata 平台"]:
    print(match_text(t, KW).level)   # 全部 none（yaml 寫 "AI 產品評測"/"主權 AI"/"KPI"/"MyData"）
```
**建議修法：** 比對前把 text 與詞條同時做 `lower()`＋移除所有空白（含全形空格）＋NFKC；另加繁簡統一（用同一個 OpenCC converter 轉換詞條）與別名表（數產署/數位產業署/數發部產業署…）。

---

**3. 嚴重度：high**
**位置：** `monitor/segment.py:39`（`threshold=0.01` 絕對 RMS）、`monitor/pipeline.py:151`（`EnergySegmenter()` 全用預設值，無 CLI 可調）
**症狀：** 能量 VAD 用**固定絕對門檻**，無噪音底線自適應、無音量正規化。音量偏低的直播（遠場麥克風、立法院 ivod 常見）整段被判為靜音 → 0 個語音段 → 全場漏報且無任何警告；音量偏高或有掌聲/背景音時則全程判為 speech，只靠 15 秒硬切，關鍵詞跨段被拆散（見第 4 項）。參數也沒有暴露成 CLI 選項，現場無法即時調整。
**觸發／重現：**
```python
import numpy as np
from monitor.segment import segment_audio, SAMPLE_RATE
t = np.arange(int(5*SAMPLE_RATE))/SAMPLE_RATE
quiet = (0.009*np.sin(2*np.pi*440*t)).astype(np.float32)   # 只是振幅低於 0.01
print(len(segment_audio(quiet)))   # → 0（5 秒有聲訊號被全部丟棄）
```
**建議修法：** 改用相對門檻（滑動噪音底線 × 倍率，或 dBFS 峰值正規化）；至少在 `stats["segments"]==0` 或「判為靜音比例 > X%」時印警告，並把 threshold/silence_hold 暴露成 CLI 參數。

---

**4. 嚴重度：high**
**位置：** `monitor/pipeline.py:155-173`（`handle` 逐段比對，無上下文）、`monitor/segment.py:41`（`max_seconds=15.0` 硬切）
**症狀：** 紅色規則要求「預算詞＋點名/議題**同段**出現」，但段落是 15 秒硬切／VAD 切的，一句超過 15 秒的質詢一定被拆開。拆開後前段只剩 tier1（降為 yellow）、後段只剩 budget 詞（降為 **green，不告警**），紅色要求（預算凍結、限期書面報告、主決議）系統性漏報；README 承諾的「前後 2–3 分鐘上下文」完全沒有實作。
**觸發／重現：**
```python
from monitor.keywords import load_keywords, match_text
KW = load_keywords("keywords.yaml")
print(match_text("請數位產業署就本案說明", KW).level)                 # yellow
print(match_text("…並要求兩週內提出書面報告，預算凍結", KW).level)      # green（不告警）
# 同一句話未被切段時是 red
```
**建議修法：** 比對時使用滑動上下文（前一段＋本段＋後一段，或前 N 秒文字）判定 level，段落的 `start_sec` 仍取命中詞所在段；並在硬切時保留 1–2 秒重疊（README 已要求，實作未做）。

---

**5. 嚴重度：high**
**位置：** `monitor/pipeline.py:175-187`（silero 分支）、`monitor/cli.py:70-72`
**症狀：** `--vad silero` 先把**整段音訊塞進記憶體**才開始切段與轉錄：(a) 直播/長重播記憶體無上限；(b) 第一則提醒要等整檔結束才出現，延遲 = 全長，TESTING.md 的「即時」標準直接不達標；(c) 中途 Ctrl+C（第 70 行）時 `handle()` 一次都沒跑過，**SQLite 完全沒有任何 segment**，整場資料歸零；(d) CLI 沒有阻擋 `--url --vad silero`，說明只寫在 help 文字裡。
**觸發／重現：**
```bash
python -m monitor --url "<直播>" --vad silero     # 不會有任何輸出，直到串流結束；Ctrl+C → DB 0 筆
```
**建議修法：** silero 改成滑動視窗（例如每 60 秒切一次、段間重疊）並在視窗內即刻 handle；`--url` 搭配 `--vad silero` 直接 argparse error；Ctrl+C 時保留已 buffer 的音訊做最後一次切段入庫。

---

**6. 嚴重度：medium**
**位置：** `monitor/pipeline.py:166-172`、`monitor/segment.py:63-64`
**症狀：** 提醒與 YouTube 連結的時間點一律用 `segment.start`（段首），whisper 回傳的 `result["segments"][i]["start"]/["end"]` 逐句偏移被丟棄。段落最長 15 秒，命中詞可能出現在段尾 → 連結落點誤差可達 ~15 秒，正好卡在 TESTING.md 第 8 項「±15 秒」的失敗邊緣；加上第 5 項（silero 無 pre-roll）與第 7 項（end 與 samples 不一致），實測容易超標。
**觸發／重現：** 對一個 15 秒段，詞在第 12 秒說出 → `youtube_timestamp_link(url, segment.start)` 給的是第 0 秒。
**建議修法：** `Transcriber.transcribe` 回傳 (text, 逐句時間軸)，命中詞時用 whisper 的 word/segment offset 換算絕對秒數（`segment.start + offset`）再存 `alerts.start_sec`。

---

**7. 嚴重度：medium**
**位置：** `monitor/segment.py:60-71`（`_emit`）、`monitor/segment.py:96-98`
**症狀：** 由靜音結尾觸發 emit 時，`end_frame = frame_index - silence_frames + 1`（扣掉 0.6 秒尾靜音），但 `samples` 仍含那 0.6 秒靜音 → `end_sec` 與實際音訊長度**永久差 0.6 秒**，DB 的 `end_sec` 不誠實、相鄰段看起來有 gap，會後核對回放時對不上；多送 0.6 秒靜音給 whisper 也提高幻聽/重複輸出機率。
**觸發／重現：**
```python
import numpy as np
from monitor.segment import segment_audio, SAMPLE_RATE
def tone(s,amp=.3): t=np.arange(int(s*SAMPLE_RATE))/SAMPLE_RATE; return (amp*np.sin(2*np.pi*440*t)).astype(np.float32)
def sil(s): return np.zeros(int(s*SAMPLE_RATE),dtype=np.float32)
s = segment_audio(np.concatenate([sil(.5),tone(2.),sil(1.5)]))[0]
print(s.duration, len(s.samples)/SAMPLE_RATE)   # 2.34 vs 2.94
```
**建議修法：** emit 時同步裁掉 `_speech` 尾端的 `silence_frames` 個 frame（或反過來讓 `end` 包含它們），並讓 `Segment` 提供 `assert len(samples)==round(duration*SR)` 的一致性檢查。

---

**8. 嚴重度：medium**
**位置：** `monitor/pipeline.py:119-129`（`Transcriber.transcribe` 每段都傳 `path_or_hf_repo=self.model`）
**症狀：** 每段都走「以 repo 路徑呼叫 transcribe」，沒有用 `mlx_whisper.load_models()` 預載一次並以 `model=` 傳入，等於每個 15 秒段都重新載入 ~1.6GB 權重。一場 3 小時質詢約 700–1000 段，固定開銷直接吃掉 TESTING.md 第 9 項「600 秒音訊 ≤ 600 秒」的預算，直播模式會越落越多（且第 9 項的 backpressure 會讓延遲單調累積）。
**觸發／重現：** 在 M3 Max 上 `python -m monitor --file replay.m4a --max-seconds 600`，比較總時間與「段數 × 每段固定開銷」；或分別量測 1 段 15 秒與 1 段 3 秒的 transcribe 時間，若兩者差不到比例即為固定開銷。（本環境無 mlx_whisper，需在 M3 Max 驗證）
**建議修法：** `__init__` 內 `self._model = mlx_whisper.load_models(self.model)`，transcribe 改傳 `model=self._model`；並考慮把「抓音訊」與「轉錄」拆成兩個 thread/queue，避免 pipe backpressure 造成延遲累積。

---

**9. 嚴重度：medium**
**位置：** `monitor/pipeline.py:215-224`（`run_text_file` 的 `partition(" ")` + `isdigit()`）
**症狀：** 時間戳前綴解析過度天真且失敗時**靜默**：(a) 正文以數字開頭（立法院非常常見：「116 年度數位產業署單位預算」）會被吃掉當時間戳，正文少字且時間點錯到 01:56；(b) 用 tab 或全形空格分隔時前綴不被識別，整行（含「300」）當正文，時間戳改用 `auto_time`（前一行 +10 秒）， silently 偏移；(c) 負數/`1:02:03` 格式不支援。用 text-file 模式驗收分級時，時間點與去重合併全部失真。
**觸發／重現：**
```bash
printf '116 年度數位產業署單位預算\n300\t請數產署說明平台治理\n' > /tmp/x.txt
python -m monitor --text-file /tmp/x.txt --db /tmp/t.db   # → [01:56] 年度…  /  [02:06] 300<TAB>請數產署…
```
**建議修法：** 改用明確分隔（`^\s*(\d+(?:\.\d+)?)\s+`，只接受半形空白且要求行首即數字＋至少一個空白），並支援 `HH:MM:SS`；解析不出前綴時印 warning 而非默默套 auto_time。

---

**10. 嚴重度：medium**
**位置：** `monitor/keywords.py:135-146`（`AlertDeduper.should_alert`，`at_seconds` 假設單調遞增）
**症狀：** 冷卻判斷用 `at_seconds - prev_at < cooldown`，未防時間戳非單調。text-file 模式行序可任意（或前綴解析錯誤，見第 9 項），只要後到的行時間戳較早，差值為負 → 一律小於 cooldown → **該則提醒被靜默吞掉**（含紅色）。
**觸發／重現：**
```python
from monitor.keywords import load_keywords, match_text, AlertDeduper
KW=load_keywords("keywords.yaml"); d=AlertDeduper(180)
m=match_text("請數位產業署說明平台治理進度",KW)
print(d.should_alert(m,300), d.should_alert(m,100))   # True False（t=100 被吞）
```
**建議修法：** 用 `abs(delta)` 或以「上次告警的單調時計」比較，並在 `at_seconds < prev_at` 時視為新事件（或記錄並警告時間戳亂序）。

---

**11. 嚴重度：medium**
**位置：** `monitor/pipeline.py:110-117`（OpenCC 缺失落時只印 stderr 警告後繼續）
**症狀：** OpenCC 未安裝/匯入失敗時只印一行警告，管線照常跑。whisper 若輸出簡體（`language="zh"` 不保證繁體），所有繁體關鍵詞都命不中 → **全場漏報**，而程式碼看起來「正常完成」。README 把「自訂校正字典」列為已實作，但 repo 內完全沒有校正/別名對照（`grep -rn "校正\|alias\|normali" monitor/` 無結果），常見誤聽（數展署、數位產業處、資產署）也无人接住。
**觸發／重現：** 在不裝 opencc 的環境跑 `--file`（或 mock `_load_opencc` 回 None），餵簡體文字「数字产业署预算冻结」→ level=none。
**建議修法：** OpenCC 缺失時改為明確失敗（或至少每 N 段重複警告＋在 session 記錄 `opencc=off`）；實作 README 承諾的校正字典（轉錄後先套用 regex 別名對照再送 `match_text`）。

---

**12. 嚴重度：medium**
**位置：** `monitor/segment.py:120-145`（`segment_audio_silero`）
**症狀：** silero 路徑完全沒有 `min_seconds` 過濾、沒有 pre-roll、也沒有把相鄰 speech timestamp 合併。`get_speech_timestamps` 常回傳 0.2–0.5 秒的碎片，這些碎片被直接送 whisper → 高幻聽率（短音訊＋initial_prompt 關鍵詞表，最容易吐出「數位產業署」這類詞）→ 誤報；同時一句話被切成多碎片又造成第 4 項的跨段漏報。energy 路徑有 `min_seconds=0.4`，silero 路徑沒有，兩條路徑行為不一致。
**觸發／重現：** 需 torch/silero-vad 環境：對含多處短停頓的質詢音訊跑 `--vad silero --no-asr`，檢查 DB 中 `end_sec-start_sec < 0.5` 的段數。
**建議修法：** 傳 `min_speech_duration_ms`/`min_silence_ms`/`speech_pad_ms` 給 `get_speech_timestamps`，並在 Python 端合併間隔 < 0.5 秒的相鄰段、丟棄 < 0.4 秒的碎片（與 energy 路徑一致）。

---

**13. 嚴重度：low**
**位置：** `monitor/pipeline.py:43-50`（無 finally）、`monitor/pipeline.py:66-75`（`terminate()` 後未 `wait()`）
**症狀：** `--max-seconds` 提前 break 或 Ctrl+C 時，檔案模式的 ffmpeg 子程序沒有任何清理（generator 關閉後進程可能殘留）；URL 模式雖有 `terminate()` 但沒有 `wait()`，留下 zombie，且 yt-dlp 自己 fork 的子程序不一定被收掉。長時間重複測試會堆積進程。
**觸發／重現：** `python -m monitor --file big.m4a --max-seconds 10 --no-asr & sleep 12; pgrep -fl ffmpeg`
**建議修法：** 檔案模式加 `try/finally` 做 `terminate()+wait()`（與 URL 模式一致），URL 模式 terminate 後 `wait(timeout=...)` 再 `kill`。

---

**14. 嚴重度：low**
**位置：** `monitor/notify.py:31-41`（`youtube_timestamp_link` 對任意 URL 都加 `t=`）
**症狀：** `--url` 未驗證是否為 YouTube。若使用者貼立法院 ivod 或其他平台連結（yt-dlp generic extractor 可能可下載），產生的「回到原時間點」連結會掛上無效的 `?t=Ns`，點了跳到錯誤位置——時間點錯誤但看起來像有連結。
**觸發／重現：** `youtube_timestamp_link("https://ivod.ly.gov.tw/xxx", 125)` → 回傳帶 `t=125s` 的 ivod 連結。
**建議修法：** 只在 netloc 属于 youtube.com/youtu.be 時產生連結，其他來源改成「來源 + 秒數」文字或回傳 None。

---

**15. 嚴重度：low**
**位置：** `monitor/cli.py:41-42, 55-57`
**症狀：** `--max-seconds`、`--vad`、`--no-asr` 在 `--text-file` 模式被静默忽略（`run_text_file` 沒有這些參數），使用者以為只測前 10 分鐘文字，實際跑了全檔；`--no-asr` 也沒有任何作用提示。
**觸發／重現：** `python -m monitor --text-file tests/sample_transcript.txt --max-seconds 60` → 5 行全跑。
**建議修法：** text-file 模式支援 `--max-seconds`（以行時間戳過濾），並對被忽略的旗標印 warning。

---

**16. 嚴重度：low**
**位置：** `monitor/pipeline.py:226`（`add_segment(..., start, start + 10.0, ...)`）、`monitor/keywords.py:110-117`
**症狀：** text-file 模式的 `end_sec` 一律硬寫 +10 秒，行距小於 10 秒時 DB 裡段落互相重疊，會後統計「發言秒數/重疊」失真。另外 `divisions` 只要命中任一 budget 詞就固定貼「政策規劃組（管考）」，即使 level 是 green 或該段與管考無關，分派建議會誤導。
**觸發／重現：** `match_text("這個計畫的KPI與驗收標準", KW).divisions` → `['政策規劃組（管考）']`（level 卻是 green）。
**建議修法：** end 用下一行的 start（或 start+min(10, 下一行間距)）；divisions 只在 level 為 red/yellow 時計算，且 budget_kpi 對應組別改為「需人工判定」。

---

## 對既有 7 項發現的裁決

1. **同意** — `cli.py:26-30` 三者互斥，`run_text_file` 的 `source_url=args.url` 恆為 None，text-file 模式 `alerts.youtube_link` 必定 NULL；但影響僅限測試模式（無法驗證連結正確性），非線上漏報。
2. **同意，且比原述更嚴重** — `keywords.py:138` 用 `frozenset(all_hits)` 當「同議題」，除了多命中一詞就重報（誤報），反方向更危險：不同委員在 3 分鐘內提出**不同承諾**但關鍵詞集合相同時，第二則被静默吞掉（漏報，已實測 `True/False`）。簽名應改為「議題類別＋（可選）委員」而非詞條集合。
3. **同意** — `keywords.yaml` 的「數位發展部」只出現在 `hotwords_for_asr`，tier1/2/3 皆無，實測 `match_text("數位發展部請就整體政策說明")` → `none`；部級質詢若未说出「數產署」三字即全場漏報。
4. **同意，但定位為規則式初篩的固有缺陷（medium）** — 實測「跟數產署無關，這是資安署的業務」→ yellow。README 已註明無 LLM 上下文層；可先加廉價 negation/澄清詞過濾（無關、並非、不是、沒有、澄清、誤解）降級為 green，不必等 LLM。
5. **部分同意** — 「丟棄靜音」是 VAD 的正確設計，不是缺陷；真正的缺陷是 (a) `end_sec` 扣掉 0.6 秒尾靜音但 `samples` 沒扣，兩者不一致（第 7 項，已實測 2.34s vs 2.94s）；(b) 時間點只用段首、丟棄 whisper 逐句 offset，導致連結誤差可達 15 秒（第 6 項）；(c) 絕對門檻 0.01 在低音量時把「有聲」也全丟（第 3 項）。
6. **部分同意** — 音訊保留率確實 100%（實測 639,840/640,000，僅 flush 時最後 <30ms 的 partial frame 被丟），無重複也無缺口；但「無缺陷」不成立：硬切**沒有 README 要求的前後重疊**，切點落在詞中間會讓 whisper 兩邊都聽錯，且是第 4 項「紅色跨段降級」的直接成因。
7. **同意，且嚴重度應上調** — buffer 無上限屬實（`pipeline.py:178-184`），但更嚴重的是：整檔 buffer 完才 handle，直播模式**一則提醒都不會即時出現**、Ctrl+C 時 DB 完全沒有資料（`cli.py:70-72`），且 CLI 未阻擋 `--url --vad silero`。initial_prompt 每段重套確有誘導幻覺風險，尤其在第 12 項的 silero 碎片段（<0.5 秒）上最明顯；建議只在含 tier1/tier2 候選詞的上下文段使用，或改用 `condition_on_previous_text=False` 並過濾幻覺重複。

## 你認為但不確定、需要人判斷的點

1. **每段重新載入 whisper 權重的實際開銷**（第 8 項）：本環境無 mlx_whisper，無法量測。需在 M3 Max 上比較「1 段 15 秒」與「1 段 3 秒」的 transcribe _wall time；若差值遠小於比例，即證實有固定載入開銷，`load_models()` 預載可省下可觀時間（直接影響 TESTING 第 9 項 ≤ 即時）。
2. **`threshold=0.01` 對立法院實際直播音量是否安全**（第 3 項）：需要用 11/19 重播量測 RMS 分佈（例如 speech 段的中位數 RMS 與 1% 分位）。若實際 speech RMS 常落在 0.01–0.03，則門檻過高，漏報風險是真實的而非理論上的。
3. **budget_kpi 詞表是否過度寬鬆**：「書面報告」「執行率」「驗收」在委員會質詢中幾乎每段都出現，配上任一 tier1 就升紅色，實戰可能紅色洗版（誤報），但也可能正是業務上想要的「寧可多報」。這需要政策規劃組依實際逐字稿決定：是把這三個詞移到較弱的 sub-tier，還是要求「預算刪減/凍結/主決議」等強詞才算紅色。
