"""IVOD 直播發言名單結構化訊號（v14 主訊號，直播限定）。

來源依據（2026-12-16 查證 https://ivod.ly.gov.tw/index）：
- 最新實況 /Live、會議預報 /Forecast、會議隨選 /Demand。
- 單一會議頁 /Live/Single/{comtid}/{meetid}/live/{HH:MM} 有
  「會議狀態及發言名單（每分鐘更新一次）」：發言名單含
  發言中/發言完畢/不在場狀態、出席/列席委員發言時間。
- 頁面 JS（scripts/live_single.js）每 60 秒 POST /Live/Status
  （參數 comtid/order/meetid/mettyp，CSRF token header＋_token
  欄位，值取自頁面 setStatusParm），回 JSON：
  speech: [{order_, ch_nam, stausa}]，stausa 3=發言中、
  2=發言完畢、1=待發言（頁面未標示，依序推定）、0=不在場/
  不發言；menu: [{meetid, status, speech_time, extend_time,
  guest_speech_time, guest_extend_time, ...}]。
- 委員會清單 POST /Live/FetchCommInfo（type=all）回 HTML
  fragment（scripts/live.js，同樣 60 秒輪詢）。
- 會議隨選 /Demand：以委員查詢（委員發言片段，含發言起訖
  時間）、以主辦單位查詢、進階查詢；完整影片頁含公報連結、
  會議相關資料、發言紀錄（人工作業，未出現表示處理中）。

精度限制：每分鐘更新，輪次交界誤差最長約 60 秒＋人工登錄
延遲（未實測）；交界 ±60 秒內不單獨依此修正歸屬，與唱名/
姓名條交叉。回放無此即時資料（隨選只有事後發言片段起訖）。

仲裁優先序（質詢者鎖定）：IVOD 發言名單（結構化）>
YouTube 姓名條（60 秒持續一致）> 主席唱名；備詢者仍靠
YT 姓名條右側＋交接語。衝突一律標【待核對】記錄證據。
"""
from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

IVOD_BASE = "https://ivod.ly.gov.tw"
STATUS_ENDPOINT = "/Live/Status"          # POST JSON，每 60 秒
COMM_INFO_ENDPOINT = "/Live/FetchCommInfo"  # POST HTML fragment
POLL_INTERVAL = 60.0
BOUNDARY_GUARD = 60.0  # 每分鐘更新，交界保護帶 ±60 秒

STAUSA = {"3": "發言中", "2": "發言完畢", "1": "待發言", "0": "不在場/不發言"}


@dataclass
class SpeechEntry:
    order: str
    name: str
    status: str  # stausa 原始碼


@dataclass
class SpeechList:
    entries: list = field(default_factory=list)
    meet_status: str = ""
    speech_time: str = ""
    guest_speech_time: str = ""
    fetched_at: float = 0.0

    @property
    def speaking(self) -> str:
        """目前發言中委員（stausa=3）；無則空。"""
        for e in self.entries:
            if e.status == "3":
                return e.name
        return ""

    @property
    def next_up(self) -> str:
        for e in self.entries:
            if e.status == "1":
                return e.name
        return ""


def parse_status_response(data, meetid: str = "",
                          fetched_at: float = 0.0) -> SpeechList:
    """解析 /Live/Status JSON（dict 或 JSON 字串）→ SpeechList。"""
    if isinstance(data, (str, bytes)):
        data = json.loads(data)
    entries = [SpeechEntry(order=str(x.get("order_", "")),
                           name=str(x.get("ch_nam", "")).strip(),
                           status=str(x.get("stausa", "")))
               for x in (data.get("speech") or [])]
    result = SpeechList(entries=entries, fetched_at=fetched_at)
    for item in data.get("menu") or []:
        if not meetid or str(item.get("meetid", "")) == str(meetid):
            result.meet_status = str(item.get("status", ""))
            result.speech_time = str(item.get("speech_time", ""))
            result.guest_speech_time = str(
                item.get("guest_speech_time", ""))
            break
    return result


def parse_set_status_parm(html: str) -> dict:
    """從 Single 頁 HTML 取 setStatusParm(comtid, order, meetid,
    rstion, mettyp) 與 CSRF token（不記錄 token 值於 log）。"""
    m = re.search(r'setStatusParm\("([^"]*)",\s*"([^"]*)",\s*"([^"]*)",'
                  r'\s*"([^"]*)",\s*"([^"]*)"\)', html or "")
    token = re.search(r'csrf-token" content="([^"]+)"', html or "")
    if not m:
        return {}
    return {"comtid": m.group(1), "order": m.group(2),
            "meetid": m.group(3), "rstion": m.group(4),
            "mettyp": m.group(5),
            "csrf_token": token.group(1) if token else ""}


class IvodSpeechClient:
    """輪詢 /Live/Status 的客戶端介面（fetch_fn 可注入 mock）。

    直播限定；回放無此資料，呼叫端須降級姓名條/唱名並明示。
    """

    def __init__(self, params: dict | None = None, fetch_fn=None,
                 poll_interval: float = POLL_INTERVAL):
        self.params = params or {}
        self.poll_interval = max(10.0, float(poll_interval))
        self._fetch_fn = fetch_fn or self._http_fetch
        self.latest: SpeechList | None = None
        self.history: list[tuple[float, str]] = []  # (t, speaking)

    def _http_fetch(self, params: dict):
        body = urllib.parse.urlencode({
            "comtid": params.get("comtid", ""),
            "order": params.get("order", ""),
            "meetid": params.get("meetid", ""),
            "mettyp": params.get("mettyp", ""),
            "_token": params.get("csrf_token", ""),
        }).encode()
        req = urllib.request.Request(
            IVOD_BASE + STATUS_ENDPOINT, data=body, method="POST",
            headers={"X-CSRF-TOKEN": params.get("csrf_token", ""),
                     "X-Requested-With": "XMLHttpRequest",
                     "Referer": IVOD_BASE + "/Live"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    def poll(self, t: float) -> SpeechList | None:
        try:
            data = self._fetch_fn(self.params)
        except Exception as exc:
            print(f"[IVOD發言名單] 輪詢失敗，沿用舊訊號：{exc!r}",
                  file=sys.stderr)
            return self.latest
        self.latest = parse_status_response(
            data, meetid=self.params.get("meetid", ""), fetched_at=t)
        if self.latest.speaking:
            if not self.history or self.history[-1][1] != self.latest.speaking:
                self.history.append((t, self.latest.speaking))
        return self.latest

    def speaking_at(self, t: float) -> str:
        """t 時點發言中委員（最近一次輪詢結果，精度 ±60 秒）。"""
        name = ""
        for ts, speaker in self.history:
            if ts <= t:
                name = speaker
        return name

    def boundary_near(self, t: float) -> bool:
        return any(abs(t - ts) <= BOUNDARY_GUARD
                   for ts, _ in self.history[1:])


def arbitrate_priority(ivod_speaking: str, strip_confirmed: str,
                       voice_member: str,
                       boundary: bool = False) -> tuple[str, str]:
    """質詢者仲裁優先序：IVOD 名單 > 姓名條持續一致 > 唱名。

    019 錯標防護：姓名條與 IVOD 名單同時存在且不一致時，不硬選其中一方，
    回傳空身分並標【待核對】保留兩方證據；交界保護帶內 IVOD 亦不單獨修正。
    """
    voice = (voice_member or "").strip()
    ivod = (ivod_speaking or "").strip()
    strip = (strip_confirmed or "").strip()
    if ivod and strip and ivod != strip:
        return "", (f"【待核對】姓名條與IVOD名單不一致：IVOD={ivod}／"
                    f"姓名條={strip}（唱名={voice or '—'}，不硬標）")
    if ivod and not boundary:
        if voice and voice != ivod:
            return ivod, (
                f"IVOD發言名單修正：唱名{voice}→發言中{ivod}")
        return ivod, f"IVOD發言名單佐證：{ivod}發言中"
    if strip:
        if voice and voice != strip:
            return strip, (
                f"姓名條連續一致修正：唱名{voice}→畫面{strip}")
        return strip, f"姓名條佐證一致：{strip}"
    if ivod and boundary and voice and voice != ivod:
        return voice, (f"【待核對】輪次交界：唱名={voice}，"
                       f"IVOD發言中={ivod}（每分鐘更新，待下一輪確認）")
    return voice, ""

def make_ivod_client_from_page(page_url: str, poll_interval: float = POLL_INTERVAL,
                               fetch_html_fn=None, **client_kwargs):
    """從 IVOD /Live/Single/… 頁面建立 IvodSpeechClient。

    這是 CLI 正式接線入口：抓頁面 → parse_set_status_parm（含 CSRF）
    → 建 client；頁面解析不到或網路失敗時回 None，由呼叫端明示降級。
    ``fetch_html_fn`` 可注入 mock（單元測試不需網路）。
    """
    try:
        if fetch_html_fn is not None:
            html = fetch_html_fn(page_url)
        else:
            req = urllib.request.Request(
                page_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                html = resp.read().decode("utf-8", "replace")
    except Exception as exc:
        print(f"[IVOD發言名單] 初始化失敗，降級姓名條／唱名：{exc!r}",
              file=sys.stderr)
        return None
    params = parse_set_status_parm(html or "")
    if not params:
        print("[IVOD發言名單] 頁面解析不到 setStatusParm，"
              "降級姓名條／唱名", file=sys.stderr)
        return None
    return IvodSpeechClient(params=params, poll_interval=poll_interval,
                            **client_kwargs)

