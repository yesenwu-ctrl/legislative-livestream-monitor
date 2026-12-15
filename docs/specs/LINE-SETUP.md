# 立法院直播監測 — LINE 推播設定規格（v4 通過後執行）

版本：2026-12-14
對象：使用者本人（官方帳號申請步驟）＋本機 agent（webhook 暫時接收與驗證）
前置條件：**v4 B2 回歸通過後才執行**（查詢網 fuzzy 命中、3 則非質詢提醒降綠、
32:42 無回聲）。v4 未通過前不要邀請官方帳號進正式群組，避免雜訊洗版。

已選定的設計（2026-12-12）：
- 用使用者自己的測試 LINE 官方帳號，**不用署的官方帳號**。
- 紅色提醒即時推群組；黃色彙整、會後摘要、管考到期提醒推使用者個人；綠色不推。
- 只推公開會議的事實內容；內部註記與輿情判斷留在本機，不經 LINE。
- LINE Notify 已於 2025-03-31 結束服務，改用官方帳號 + Messaging API push。

---

## 1. 額度先算清楚（最容易踩的坑）

台灣輕用量方案：月費 0 元、每月 200 則免費訊息、不可加購（2026-11-01 起）。
關鍵：**推播則數 = 請求次數 × 收件人數**，不是按「一則訊息」算。
推到群組時，群組有幾個人就扣幾則；同一次請求附多個 message object 不另計。

換算範例（每月 200 則上限）：
- 群組 5 人 → 紅色提醒最多約 40 則/月（還要扣個人黃色彙整）
- 群組 10 人 → 紅色提醒最多約 20 則/月
- 群組 20 人 → 紅色提醒最多約 10 則/月

因此上線順序建議：
1. 先用**自己＋官方帳號的小測試群組**驗證流程（2–3 人）。
2. 用一場真實會議估算紅色提醒則數，再決定正式群組人數是否需要中用量方案
   （月費 1,000 元未稅、3,000 則）或把紅色改推個人、群組只收會後摘要。
3. 程式端要做額度感知：推播前查本月已用量，接近上限時紅色降級為個人推播並記錄。

## 2. 使用者本人要做的步驟（agent 不能代辦）

- [ ] 建立 LINE 官方帳號（Business ID 註冊），名稱用測試性質命名，
      不要讓人誤認為機關官方帳號。
- [ ] 在 LINE Official Account Manager 後台「啟用 Messaging API」。
      注意：啟用時選的 provider **之後不能更改**，選之前先確認。
- [ ] 到 LINE Developers Console 取得 Channel secret，並在 Messaging API
      分頁發行（Issue）Channel access token。
- [ ] 兩把金鑰只存本機：macOS Keychain 或專案 `.env`（已在 .gitignore 內）。
      **不要貼到聊天室、不要 commit、不要寫進任何回報文件。**
      重新發行 token 後舊 token 會失效。
- [ ] 用自己的 LINE 加官方帳號好友。
- [ ] 在 Developers Console 的 Messaging API 分頁開啟
      「Allow bot to join group chats（允許加入群組聊天）」。

## 3. 取得 userId 與 groupId（本機 agent 協助）

userId / groupId 都來自 webhook 事件的 `source` 欄位，需要一個暫時的
公開 HTTPS webhook 接收端（本機 localhost 驗證不過）：

- [ ] 用 Cloudflare Tunnel 或 ngrok 把本機接收端暴露為 HTTPS 網址，
      填入 Developers Console 的 Webhook URL 並按 Verify、開啟 Use webhook。
- [ ] 接收端必須用 Channel secret 驗證 webhook 簽章，驗證失敗的請求直接拒絕；
      只記錄 `source.type`、`source.userId`、`source.groupId`，
      不記錄訊息內容以外的個資、不記錄 token。
- [ ] 使用者傳一則訊息給官方帳號 → 取得個人 `userId`。
- [ ] 把官方帳號邀請進小測試群組，在群組傳一則訊息 → 取得 `groupId`。
- [ ] 兩個 ID 存入本機 `.env`（`LINE_USER_ID`、`LINE_GROUP_ID`）後，
      **關閉 tunnel 並停用 webhook**——日常推播不需要 webhook，
      不要長期暴露接收端。

## 4. 推播驗證標準（通過 / 不通過）

| # | 項目 | 通過標準 |
|---|------|----------|
| 1 | 個人推播 | 用 push API 推一則測試訊息到 userId，手機收到；本月用量 +1 |
| 2 | 群組推播 | 推一則到測試群組 groupId，全員收到；用量增加 = 群組人數 |
| 3 | Flex 卡片 | 紅色卡片含分級、委員、議題、要求、期限、應分派組別，  按鈕連回 YouTube 正確時間點（誤差 ±15 秒） |
| 4 | 額度查詢 | 程式能查本月已用量與上限，推播前判斷是否足夠；不足時不推播、改記錄本機並提示 |
| 5 | 失敗處理 | token 錯誤、429（額度/速率）、網路失敗時明確報錯，不靜默失敗、不重複推播同一則提醒 |
| 6 | 內容邊界 | 推播內容只有公開會議事實；內部註記、輿情判斷、分派理由不出現 |
| 7 | 金鑰衛生 | token/secret 不在 git、不在 log、不在回報文件；webhook 驗證完即關閉 |

## 5. 回報資訊（請逐項提供，缺項寫「未測」）

- 官方帳號是否建立、Messaging API 是否啟用（**不要附 token/secret**）
- userId / groupId 是否取得（只回報「已取得」，不要貼完整 ID 以外的金鑰）
- 測試群組人數、個人與群組測試推播是否收到、本月用量變化數字
- 一場真實會議（或 B2 重播模擬）估算的紅色提醒則數，換算正式群組月用量
- 任何錯誤訊息（HTTP 狀態碼與 LINE 回傳的 message，去除金鑰後貼上）

## 6. 不要做的事

- 不要用署的官方帳號或任何未經核准的機關名義發訊。
- 不要把 token、secret 貼到聊天室或任何文件；回報時一律遮蔽。
- v4 回歸未通過前，不要邀請官方帳號進正式組內群組。
- 不要長期開著 tunnel/webhook；取得 ID 後即關閉。
- 不要為了測試額度而大量推播；200 則/月扣完當月就不能再推。

## 參考

- LINE Developers：Sending messages（推播與則數計算）
  https://developers.line.biz/en/docs/messaging-api/sending-messages/
- LINE Developers：Messaging API pricing
  https://developers.line.biz/en/docs/messaging-api/pricing
- LINE Developers：Group chats and multi-person chats（groupId 取得方式）
  https://developers.line.biz/en/docs/messaging-api/group-chats/
