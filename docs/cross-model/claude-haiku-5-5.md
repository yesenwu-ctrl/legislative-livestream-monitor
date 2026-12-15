### 缺陷（依嚴重度排序）

**1. 靜默失效：ffmpeg／yt-dlp 失敗時回傳成功、0 段**
- 嚴重度：high
- 位置：`monitor/pipeline.py:78-86`（`_read_pcm` 只 `proc.wait()`，不檢查 returncode）；`pipeline.py:60` 的 yt-dlp 以 `-q --no-warnings` 壓掉錯誤
- 症狀：檔案不存在或下載失敗時，程式印出「完成：0 個語音段、0 則提醒」，exit code 為 0。看起來像「影片裡沒人講話」，實際上整段沒有處理。
- 重現：`~/mlx-env/bin/python -m monitor --file /nonexistent/x.m4a --no-asr --db :memory:`（已實測：ffmpeg 報錯後仍 `exit=0`）
- 建議修法：`_read_pcm` 結束後檢查 `proc.returncode`，非 0 就 raise RuntimeError；yt-dlp 不要加 `-q`，把 stderr 導出。

**2. 靜默失效：沒有 OpenCC 時，簡體輸出完全匹配不到繁體關鍵詞**
- 嚴重度：high（條件性：取決於 Whisper 輸出是否為簡體，見「不確定」第 1 點）
- 位置：`monitor/pipeline.py:109-118`（OpenCC 失敗只印一行警告並設為 None）；`pipeline.py:121-132`（轉錄後未轉換就直接回傳）；`monitor/keywords.py:94`（`_hits` 是字串子字串比對）
- 症狀：轉錄文字為簡體時，所有關鍵詞都不命中，既無提醒也無錯誤；只有啟動時一行警告，之後 `match_text` 全部回 `none`。目前 `~/mlx-env` 沒有 `opencc`（已確認 `ModuleNotFoundError`）。
- 重現：`match_text("数位产业署预算冻结，请提书面报告", KW).level` → `none`（同一句繁體版為 `red`）
- 建議修法：比對前統一把兩邊正規化成同一種字形（例如關鍵詞也轉簡體後比對）；或在 OpenCC 缺席時直接拒絕執行，不要只警告。

**3. 硬切無重疊，與 README 承諾不符；跨切點的「同段」規則失效**
- 嚴重度：medium
- 位置：`monitor/segment.py:100-105`（超過 `max_seconds` 直接切，只保留 0.3s pre-roll，沒有後置重疊）；`README.md:61` 承諾「前後保留重疊」；`pipeline.py:156-157` 每段獨立轉錄、獨立比對
- 症狀：關鍵詞若剛好跨越第 15 秒切點（例如「數產署」在段尾、「預算凍結」在下段），兩段都不命中，紅色提醒就漏掉。
- 重現：`segment_audio(tone(40.0))` → `[(0.0,15.0), (15.0,30.0), (30.0,39.99)]`，段與段之間無重疊。
- 建議修法：強制切分時在下一段開頭保留 2–3 秒重疊，並在比對時去除重複的提醒（可依 start 時間去重）。

**4. 時間戳只到段首，且段首可能早於關鍵詞最多 15 秒**
- 嚴重度：medium
- 位置：`monitor/segment.py:41`（`max_seconds=15.0`）；`pipeline.py:124-130`（只取 `result["text"]`，丟棄 mlx-whisper 的 segment 時間戳）；`pipeline.py:157-171`（提醒時間與 YouTube 連結都用 `segment.start`）
- 症狀：提醒與「回到原時間點」連結可能比實際關鍵詞早 0–15 秒，點進去對不到該句。
- 重現：程式碼層面即可確認（`transcribe` 未請求也未使用段內時間）。需在有 mlx-whisper 的環境實測其回傳的 `segments` 格式（此環境沒有 mlx_whisper，未能驗證）。
- 建議修法：使用 mlx-whisper 回傳的段內 `start`（需開啟 word timestamps），以關鍵詞所在的詞時間作為提醒時間。

**5. 固定絕對門檻 RMS=0.01，低音量語音整段被當靜音丟棄**
- 嚴重度：medium
- 位置：`monitor/segment.py:38`（`threshold: float = 0.01`）；`segment.py:110-112` 的判斷；ffmpeg 解碼（`pipeline.py:45-47`）沒有做音量正規化
- 症狀：音量偏低的發言人（遠離麥克風、音量差大的場次）會被整段吃掉，0 段、無錯誤、無提醒。
- 重現：`segment_audio(np.concatenate([tone(2.0, amp=0.01), silence(2.0)]))` → 0 段（RMS≈0.0071）；amp=0.02（RMS≈0.0141）則能切出 1 段。
- 建議修法：先做 loudness 正規化（ffmpeg `loudnorm`）或改用自適應噪底；至少在整段都沒切出語音時發出警告。

**6. 含空白的關鍵詞只能匹配到含空白的文字**
- 嚴重度：medium（條件性，見「不確定」第 1 點）
- 位置：`keywords.yaml:20-24`（`AI 產品評測`、`AI 系統評測`、`AI 人才培育`、`主權 AI`）；`monitor/keywords.py:94`
- 症狀：ASR 若輸出 `AI產品評測`（無空白），這些關鍵詞永遠不命中。
- 重現：`match_text("AI產品評測結果出爐", KW).level` → `none`；`match_text("AI 產品評測結果出爐", KW).level` → `yellow`。
- 建議修法：比對前去除兩邊的空白，或在 YAML 中同時列出有無空白的寫法。

**7. 同段語音很長時，轉錄段的 samples 與 end 不一致（含尾端靜音）**
- 嚴重度：low
- 位置：`monitor/segment.py:63`（`samples = concatenate(self._speech)`，含尾端 0.6s 靜音）與 `segment.py:65`（`end` 扣掉靜音）
- 症狀：`end` 比 samples 短約 0.6s；送入 Whisper 的音訊包含尾端靜音，會增加幻聽風險（見「不確定」第 3 點）。
- 重現：`segment_audio(np.concatenate([tone(1.0), zeros(2s)]))` → `end=1.02`，但 `len(samples)/16000 = 1.62`。
- 建議修法：`_emit` 時把 samples 裁到 `end` 對應的長度。

**8. 文字檔數字前綴誤判（測試路徑）**
- 嚴重度：low
- 位置：`monitor/pipeline.py:220`（`head.replace(".", "", 1).isdigit()`）
- 症狀：無時間戳的行若以數字開頭加空白，數字會被當成秒數吃掉。
- 重現：`"5 億元預算凍結，請提書面報告"` → start=5、text 變成 `"億元預算凍結，請提書面報告"`；`"2026 數產署預算凍結"` → start=2026 秒。
- 建議修法：只接受明確的時間格式（如 `mm:ss`、`\d+(\.\d+)?` 且後面跟 tab 分隔），或要求以 `@` 等前綴標記時間。

**9. 子字串比對造成誤報**
- 嚴重度：low
- 位置：`monitor/keywords.py:89-90`（`w in text`）；`keywords.yaml:42`（`管考`）
- 症狀：「主管考核」命中「管考」→ yellow。`KPI` 區分大小寫，ASR 若輸出小寫 `kpi` 會漏掉。
- 重現：`match_text("主管考核制度要檢討", KW).level` → `yellow`。
- 建議修法：對關鍵詞加上詞邊界判斷（中文可用 jieba 等斷詞），並對英文做大小寫不敏感比對。

### 對既有 7 項發現的裁決
1. **同意**：`cli.py:27-30` 把 `--text-file` 放進互斥群組，`--url` + `--text-file` 會直接被 argparse 拒絕（已實測）；`--text-file` 永遠沒有 `source_url`，所以 youtube_link 為 NULL。
2. **同意**：`keywords.py:138` 以 `frozenset(all_hits)` 為簽章，「數產署預算凍結」於 t=0 與「…＋網路詐騙通報查詢網」於 t=30 會各提醒一次（已實測）。另外「數位產業署」與「數產署」也會各提醒一次。
3. **同意**：`數位發展部` 只在 `keywords.yaml:59` 的 `hotwords_for_asr`，不在任何 tier。實測 `數位發展部預算凍結，請提書面報告` 只得 `green`，不會提醒。
4. **同意**：`match_text` 沒有任何否定判斷。實測「跟數產署無關，我只是順便提一下」為 `yellow`。
5. **部分同意**：靜音被丟棄本身不是缺陷，段時間戳是以累計 frame 計算的絕對時間，與影片時間軸一致。真正的問題是時間粒度只到段首，且段首可能早於關鍵詞最多 15 秒（見新缺陷 4）。
6. **部分同意**：音訊確實沒有丟失（40s 切成 0–15、15–30、30–39.99 段，全覆蓋）。但硬切沒有重疊，與 README 承諾不符，跨切點的關鍵詞會漏（見新缺陷 3），不能判定為「無缺陷」。
7. **部分同意**：`pipeline.py:175-184` 的 silero 分支確實會把整個輸入緩衝到 `max_seconds`，而 `--max-seconds` 預設是 None，所以無上限，且此分支沒有任何測試。但「每段套 initial_prompt 誘導幻聽」不是 silero 特有的問題，而是 `pipeline.py:124` 在兩種模式下都會發生，此環境無法驗證其影響。

### 你認為但不確定、需要人判斷的點
1. **Whisper 的 zh 輸出是簡體還是繁體、是否保留 `AI 產品評測` 的空白**：這決定新缺陷 2 與 6 的嚴重度。需在有 mlx-whisper 的 M3 上跑 `--max-seconds 600` 實測，並檢查 `monitor.db` 的 `segments.text`。
2. **實際直播／重播的音量分布與推論速度**：`threshold=0.01` 是否會漏掉低音量發言人，以及 `pipeline.py:155-157` 的轉錄是同步阻塞讀取迴圈內執行的，若 RTF 大於 1，會造成 pipe 反壓與延遲累積。需要在真實音訊上量測。
3. **`initial_prompt` 是否會讓靜音或音樂段產生 hotwords 回聲**：若 Whisper 把提示詞原樣吐出來，`tier1` 或 `budget_kpi` 會被誤命中，直接產生誤報。需用純靜音、純音樂的片段實測，且應在 `transcribe` 中加上 `condition_on_previous_text=False` 等防護再比較。
