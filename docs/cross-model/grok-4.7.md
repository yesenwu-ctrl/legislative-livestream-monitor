單元測試 20 項通過。以下只列有程式或實測證據的問題。76.7% 那個數字我重算過，結論與前一位相反，見裁決第 5 項。

### 缺陷（依嚴重度排序）

- 嚴重度：high
- 位置：monitor/pipeline.py:80-87（呼叫端 monitor/cli.py:64-84）
- 症狀：音訊根本沒抓到，程式仍以結束碼 0 印出「完成：0 個語音段、0 則提醒」。全程沒有提醒、也沒有例外，像是這段會議沒人點名。
- 觸發／重現：`pcm_chunks_from_file("/tmp/does-not-exist-lvproj.wav")` 不丟例外、得到 0 個 chunk；ffmpeg 結束碼 254 只出現在 stderr。`_read_pcm` 只 `wait()`，不看 `returncode`。`--url` 失敗時 yt-dlp 還加了 `-q --no-warnings`，CLI 又只接 `RuntimeError`。
- 建議修法：解碼或下載非 0 就拋 `RuntimeError`，不要把空結果當成功。`--url` 兩條程序都要檢查；live 中途斷線至少要明確失敗，而不是靜靜結束。

- 嚴重度：high
- 位置：monitor/keywords.py:146-156
- 症狀：同一質詢只要多一個或少一個詞，3 分鐘內會再響一次。升紅邏輯實際上走不到。
- 觸發／重現：`AlertDeduper(180)` 先送「請數位產業署說明」（會報），30 秒後送「請數位產業署說明平台治理」仍會報。先送較長的那句、再送只剩「數位產業署」也會再報。`signature = frozenset(match.all_hits)` 與等級一一對應，`escalated` 分支是死碼。`test_repeat_suppressed_then_escalation_allowed` 測的是冷卻過期，不是升級。
- 建議修法：簽名改成議題或機關（tier1／tier2 類別），不要用完整命中集合。同議題只在等級升高，或出現新的預算／期限事實時才再報。

- 嚴重度：high
- 位置：monitor/keywords.py:104-105、keywords.yaml:38
- 症狀：委員在談「主管考核」「列管考核」也會黃燈，並標成政策規劃組。立法院質詢幾乎必出現這類字，會連續誤報。
- 觸發／重現：`match_text("主管考核請說明", KW).level == "yellow"`，命中 `["管考"]`；「列管考核」同樣。原因是 `w in text`，二字詞沒有邊界。
- 建議修法：二字詞改整詞比對（前後不可再接構成更長詞的字），或把「管考」限縮成「施政計畫管考」這類較長詞。否定句不要升黃／紅。

- 嚴重度：high
- 位置：monitor/segment.py:104-111、monitor/keywords.py:116-117
- 症狀：連續發言超過 15 秒、中間沒有 0.6 秒靜音時，會在幀邊界硬切，且沒有重疊。紅燈條件是「同段同時命中」；詞被切到兩段就只會黃燈或綠燈，點名被切成兩半則變成 `none`。這是漏報，不是時間軸平移。
- 觸發／重現：`match_text("請數產署就本案")` 為 yellow，`match_text("預算凍結提出書面報告")` 為 green，拼回同一句才是 red。「數位產」「業署」各自都是 none。強制切分後下一段從 `frame_index + 1` 空緩衝開始，沒有把上一段尾端拷進去。Silero 路徑 `segment.py:138-144` 同樣是 `start = cut`，沒有 padding。
- 建議修法：硬切時保留約 1–2 秒重疊，或對相鄰段做一次合併再分級。切點不要落在可能的詞中間卻完全不回看。

- 嚴重度：medium
- 位置：monitor/keywords.py:104-123、keywords.yaml:26-33
- 症狀：否定句仍即時提醒；「驗收／執行率／KPI」只要和點名同段就升紅。一般進度說明會被當成預算刪凍。
- 觸發／重現：`跟數產署無關`、`不是數位產業署的業務` 為 yellow；`數產署沒有預算凍結`、`並未要求數產署提出書面報告` 為 red；`這個計畫驗收，請數位產業署說明` 為 red。README 的紅色是刪減／凍結／主決議／限期書面報告，與 yaml 的 `budget_kpi` 不一致。
- 建議修法：紅燈先限縮到刪減、凍結、主決議、書面報告。否定（沒有、並未、無關、不是）先降級或不報，上下文判斷留給後續 LLM。

- 嚴重度：medium
- 位置：keywords.yaml:50-55（對照 tier3：keywords.yaml:42-49）、monitor/keywords.py:120-123
- 症狀：只講「數位發展部」的質詢是 `none`，不會進綠色摘要，也不會因為部級點名而提醒。hotwords 只影響辨識，不參與分級。
- 觸發／重現：`match_text("請數位發展部說明")` 為 none；`match_text("數位發展部今天質詢預算凍結")` 只因「預算凍結」成為 green，部名本身沒有命中。
- 建議修法：依 yaml 註解把「數位發展部」放進 `tier3_summary_only`。若業務上部級質詢也要即時看，應另訂規則，不要只放在 `hotwords_for_asr`。

- 嚴重度：medium
- 位置：monitor/cli.py:20-23 與 monitor/cli.py:64
- 症狀：`--text-file` 產出的提醒 `youtube_link` 永遠是 NULL，無法用文件模式驗證「回到原時間點」。
- 觸發／重現：`build_parser().parse_args(["--text-file","a.txt","--url","https://youtu.be/abc"])` 直接退出（argparse 互斥）。`run_text_file(..., source_url=args.url)` 的 `args.url` 在這條路徑必為 None。
- 建議修法：`--text-file` 不要和 `--url` 放在同一個互斥群組；改為來源互斥，但允許另給 `--source-url` 只用於組連結。

- 嚴重度：medium
- 位置：monitor/pipeline.py:163-174
- 症狀：`--vad silero` 會把整段 PCM 放進 `buffer` 後才開始切段與提醒。直播或超長重播記憶體無上限；OOM 發生在 `handle()` 之前，資料庫一筆段都沒有。檔案模式也要等整個檔讀完才出現第一則提醒。
- 觸發／重現：CLI 允許 `--url ... --vad silero`（說明寫僅適合檔案，但沒有拒絕）。`buffer.append(chunk)` 沒有位元組上限，`segment_audio_silero` 在迴圈結束後才呼叫。
- 建議修法：silero 僅允許 `--file`，並設緩衝上限。直播仍走能量 VAD，或改成串流切段，避免整段累積完才提醒。

- 嚴重度：medium
- 位置：monitor/segment.py:39 與 monitor/segment.py:87-88
- 症狀：音量偏低的發言整段被丟掉，沒有逐字稿、沒有提醒，程式仍正常結束。
- 觸發／重現：門檻是絕對 RMS `0.01`，沒有正規化。合成正弦 RMS ≤ 0.007（約 -40 dBFS）得到 0 段；約 -35 dBFS 才開始有段。安靜麥克風或壓低的詢答會直接消失。
- 建議修法：進 VAD 前做響度正規化，或改用相對於噪聲底的門檻。低於門檻的長片段至少要記 log，避免看起來像「沒人說話」。

- 嚴重度：medium
- 位置：keywords.yaml:16、monitor/keywords.py:104-105
- 症狀：ASR 少一個空格、大小寫不同，或用全形字母，就對不到詞。預算詞對不到就不會升紅。
- 觸發／重現：`AI產品評測`、`ＡＩ 產品評測` 為 none；`AI 產品評測` 才是 yellow。`kpi太低請數產署說明` 只黃燈（漏了 KPI）；`KPI` 大寫才紅燈。
- 建議修法：比對前去掉空白並做大小寫折疊；含空格的詞同時收錄無空格形式。

- 嚴重度：low
- 位置：monitor/pipeline.py:201-206
- 症狀：文字檔行首若是年度或編號，會被當成秒數，YouTube `t=` 指到錯誤時間。
- 觸發／重現：行 `116 年度數產署預算凍結` 存成 start=116、連結 `t=116s`；`2026 數位產業署說明` 存成 2026 秒。`01:05 數產署` 反而不當時間，落到自動 +10 秒。
- 建議修法：只接受明確時間前綴（例如 `t=125` 或 `HH:MM:SS`），不要把任何「數字加空白」都當秒數。

### 對既有 7 項發現的裁決

1. 同意：`--text-file` 與 `--url` 互斥，`run_text_file` 的 `source_url=args.url` 永遠是 None，提醒連結恆為 NULL。
2. 同意：簽名是 `frozenset(all_hits)`，同議題多一個或少一個詞都會再報；同簽名不可能改變等級，升級分支是死碼。
3. 部分同意：「數位發展部」確實不在任何 tier，單獨出現是 `none`，綠色摘要會漏；但依 README 它不該因此變黃／紅，不算即時漏報。
4. 同意：「跟數產署無關」「沒有預算凍結」等否定句仍因子字串命中而黃／紅。
5. 不同意：單元測試那條音檔保留的是 76.714%（`kept=0.76714`），丟掉的約 23.3% 才是段間靜音。時間戳用絕對 `speech_start_frame`，丟靜音不會把後段往前移；該音檔段首 0.18／3.69 仍對得上約 0.5／4.0 秒的語音起點（含 pre-roll）。
6. 同意：40 秒連續音切成 0–15、15–30、30–39.99，切點無空隙也無重疊。尾端少 160 samples 是不足一幀的殘量，不是強制切分漏音。
7. 部分同意：silero 批次緩衝無上限，且要等整段收完才切，這點成立。每段都傳 `initial_prompt` 也成立，但此環境沒有 mlx-whisper，幻聽沒有實測，不能當成已證誤報。

### 你認為但不確定、需要人判斷的點

- `initial_prompt` 每段都餵「數位發展部、數位產業署…」，再疊加段尾多收的 0.6 秒靜音，有機會讓 Whisper 把 hotword 聽進去再被關鍵詞層報出去；未跑模型，不能當已證缺陷。
- `youtube_timestamp_link` 對 `/live/ID?t=` 的組法被單元測試鎖定，但直播中與轉檔後 YouTube 是否真的會 seek，要用人點開連結才知道。
- README 寫黃燈應 10–15 分鐘彙整，程式與 TESTING.md 卻要求即時黃燈。這是規格衝突，不是單看程式就能定的缺陷。
