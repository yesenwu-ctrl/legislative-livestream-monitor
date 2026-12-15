你是獨立審查者。對象：/tmp/lvproj/legislative-livestream-monitor（Python 原型，約 960 行；立法院直播轉錄＋關鍵詞提醒）。

請以唯讀方式審查（可以跑 `~/mlx-env/bin/python -m unittest discover -s tests -v`，該 python 有 numpy/yaml；**不得修改、新增、刪除任何檔案**，也不得安裝任何套件）。

任務：找出會造成「漏報、誤報、時間點錯誤、效能不達標、靜默失效」的具體缺陷。

另一名審查者已測出下列 7 項，請逐項標記 同意／部分同意／不同意 並補上你自己找到的新缺陷：
1. `--text-file` 與 `--url` 互斥，導致 text-file 模式 youtube_link 永遠是 NULL。
2. `AlertDeduper` 的 signature 用 frozenset(all_hits)，同議題多命中一個關鍵詞就會重新提醒。
3. 「數位發展部」只在 hotwords_for_asr，不在任何 tier，部級質詢 level=none（漏報）。
4. 否定語句（例：「跟數產署無關」）仍被判 yellow。
5. VAD 丟棄約 76.7% 音訊（靜音），時間戳只靠段首，影響與影片時間對齊。
6. 長語音強制切分保留 100% 音訊（無缺陷）。
7. `--vad silero` 批次模式 buffer 無上限；每段都套 initial_prompt 可能誘導幻聽。

輸出格式（繁體中文，嚴格遵守）：
### 缺陷（依嚴重度排序）
每項：
- 嚴重度：high／medium／low
- 位置：file:line
- 症狀：（會看到什麼錯）
- 觸發／重現：（最少步驟，可貼指令或 Python 片段）
- 建議修法：（1-3 句）
### 對既有 7 項發現的裁決
一句話一項：同意／部分同意／不同意 + 理由
### 你認為但不確定、需要人判斷的點
最多 3 條
