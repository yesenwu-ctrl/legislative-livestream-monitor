"""影像截圖輔助辨識質詢者（接線 screen_id 進主流程）。

每 interval 秒從影片抽影格 OCR 發言登記表紅底列（screen_id.identify_at），
多數決平滑後與主席唱名（SpeakerTracker）仲裁：
- 一致 → 提高信心（note 標記畫面佐證）
- 衝突 → 連續截圖取證（2026-12-16 使用者裁決）：畫面訊號在
  1 分鐘內持續一致（規則見 confirmed_name）→ 依截圖修正歸屬；
  未達持續一致 → 保留唱名歸屬，標【待核對】記錄兩方證據
- 唱名缺失（未辨識/主席/空）→ 畫面訊號補位
- 無畫面訊號 → 行為與未接線時完全相同

答詢者：第一版以交接語（「請副署長說明」）+ 官員名冊辨識；
畫面官員名牌辨識列第二階段，需本機影格驗證名牌位置後再做（未完成）。

降級：缺 ffmpeg/tesseract、純音訊來源、OCR 失敗 → 停用並在 stderr
明示原因，不靜默失敗。
"""
from __future__ import annotations

import re
import shutil
import sys
from collections import Counter

UNKNOWN = ("", "主席", "委員（未辨識）", "未辨識")

# 連續截圖取證門檻（衝突時依截圖修正的條件）
CONFIRM_WINDOW = 60.0        # 取證窗（秒）
CONFIRM_MIN_READS = 16       # 窗內成功讀取最少格數（3 秒一格約 20 格）
CONFIRM_MIN_RATIO = 0.90     # 同一委員佔成功讀取比例下限
CONFIRM_MIN_SPAN = 54.0      # 首末成功讀取間隔下限（秒）


def arbitrate(voice_member: str, screen_name: str,
              confirmed_name: str = "") -> tuple[str, str]:
    """回傳 (member, note)。

    衝突時：confirmed_name（1 分鐘連續截圖持續一致的委員）與畫面
    一致 → 依截圖修正；否則保留唱名，note 帶【待核對】與兩方證據。
    """
    voice = (voice_member or "").strip()
    screen = (screen_name or "").strip()
    confirmed = (confirmed_name or "").strip()
    if not screen:
        return voice, ""
    if voice in UNKNOWN:
        return screen, f"畫面辨識補位：{screen}"
    if voice == screen:
        return voice, f"畫面佐證一致：{screen}"
    if confirmed and confirmed == screen:
        return screen, (f"畫面連續一致 60 秒，依截圖修正："
                        f"唱名{voice}→畫面{screen}")
    return voice, (f"【待核對】發言人衝突：唱名/歸屬={voice}，"
                   f"畫面顯示={screen}")


_HANDOVER_RE = re.compile(
    r"請\s*(?:([\u4e00-\u9fff]{2,3})\s*)?"
    r"(副署長|署長|副部長|部長|次長|司長|副司長|主任|局長|副局長)"
    r"\s*(?:來說明|說明|補充|回答|答覆)")


def detect_handover(text: str, officials: list[str] | None = None) -> str:
    """交接語辨識答詢者：回傳官員姓名（名冊可對到）或職稱；無交接回空。"""
    m = _HANDOVER_RE.search(text or "")
    if not m:
        return ""
    name, title = m.group(1) or "", m.group(2)
    for official in officials or []:
        if name and name in official:
            return official
        if title in official:
            return official
    return f"{name}{title}".strip()


class ScreenTracker:
    """定時截圖 OCR 的發言委員訊號流（identify_fn 可注入供測試 mock）。"""

    def __init__(self, video: str, roster=None, interval: float = 3.0,
                 identify_fn=None, enabled: bool = True):
        self.video = video
        self.roster = roster
        self.interval = max(0.5, float(interval))
        self.signals: list[tuple[float, str]] = []
        self._last_sample = -1e18
        self.enabled = enabled
        self.disabled_reason = ""
        if identify_fn is not None:
            self._identify = identify_fn
        else:
            from .screen_id import identify_at
            self._identify = identify_at
            if enabled:
                missing = [t for t in ("ffmpeg", "tesseract")
                           if not shutil.which(t)]
                if missing:
                    self.enabled = False
                    self.disabled_reason = (
                        "缺少 " + "/".join(missing) +
                        "（本機安裝：brew install tesseract tesseract-lang）")
        if not self.enabled and self.disabled_reason:
            print(f"[畫面辨識] 已停用：{self.disabled_reason}",
                  file=sys.stderr)

    def sample(self, t: float) -> str:
        """在時間 t（秒）取畫面訊號；未到間隔回最近平滑結果。"""
        if not self.enabled:
            return ""
        if t - self._last_sample >= self.interval:
            self._last_sample = t
            try:
                name, _banner = self._identify(self.video, t, self.roster)
            except Exception as exc:
                print(f"[畫面辨識] t={t:.0f}s 辨識失敗，跳過：{exc!r}",
                      file=sys.stderr)
                name = ""
            # 空讀（OCR 漏讀）也記錄，供連續一致取證計格
            self.signals.append((t, name or ""))
        return self.member_at(t)

    def advance_to(self, t: float) -> str:
        """主迴圈依媒體時間推進取樣（每 interval 秒補抽到 t）。"""
        return self.sample(t)

    def member_at(self, t: float) -> str:
        """t 附近最近 3 個成功訊號多數決平滑；無訊號回空。"""
        recent = [n for ts, n in self.signals
                  if n and ts <= t + self.interval][-3:]
        if not recent:
            return ""
        return Counter(recent).most_common(1)[0][0]

    def confirmed_name(self, t: float) -> str:
        """連續截圖取證：回傳 1 分鐘內持續一致的委員，否則空字串。

        規則（明定）：取 (t-60, t] 窗內成功讀取（空讀不計分母，
        但成功格數須達門檻）；同一委員須同時滿足——成功讀取
        ≥16 格、佔成功讀取 ≥90%、首末成功讀取間隔 ≥54 秒。
        委員更換後舊確認隨窗滑動失效，新委員須重新累積 1 分鐘。
        """
        reads = [(ts, n) for ts, n in self.signals
                 if n and t - CONFIRM_WINDOW < ts <= t]
        if len(reads) < CONFIRM_MIN_READS:
            return ""
        if reads[-1][0] - reads[0][0] < CONFIRM_MIN_SPAN:
            return ""
        name, count = Counter(n for _, n in reads).most_common(1)[0]
        if count / len(reads) < CONFIRM_MIN_RATIO:
            return ""
        return name

    def arbitrate_at(self, t: float,
                     voice_member: str) -> tuple[str, str]:
        """在時間 t 取樣並仲裁（含連續一致取證），回傳 (member, note)。"""
        screen = self.sample(t)
        return arbitrate(voice_member, screen, self.confirmed_name(t))
