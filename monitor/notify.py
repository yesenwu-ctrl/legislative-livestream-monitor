"""Alert notification.

v2 ships a console notifier only. LINE push is a designed-but-not-built
next step (see README "LINE 推播設計"): implement LineNotifier against
the same interface later; do not wire it up until the user sets up their
own test LINE Official Account.
"""
from __future__ import annotations

import inspect
import re
import sys
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


@dataclass
class Alert:
    level: str  # red | yellow
    start_sec: float
    text: str
    keywords: list[str]
    divisions: list[str]
    youtube_link: str | None = None
    source: str = "unknown"  # unknown | agency_report | questioning
    reason: str = ""
    # LINE-SETUP.md §4-3 卡片欄位；ASR 無法可靠取得者留空 → 卡片標「待核對」
    summary: str = ""     # 1–2 句質詢重點摘錄
    official: str = ""    # 被質詢人（部長/署長…）
    member: str = ""      # 委員
    request: str = ""     # 具體要求
    deadline: str = ""    # 期限
    structured: dict | None = None  # alert_format.structure() 定版格式（質詢重點/回應）


def format_timestamp(seconds: float) -> str:
    """統一 HH:MM:SS（卡片／報告同一格式）。"""
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def format_keywords(keywords) -> str:
    """人讀關鍵詞列：數發部、電子商務（禁止 Python list 字面）。"""
    if isinstance(keywords, str):
        return keywords
    return "、".join(str(k) for k in (keywords or []) if str(k)) or "—"


_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com",
                  "music.youtube.com", "youtu.be", "www.youtu.be"}


def youtube_timestamp_link(url: str, seconds: float) -> str:
    """YouTube URL with t=<seconds>s. Non-YouTube URLs (e.g. IVOD)
    are returned unchanged — never invent a t= parameter for them."""
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if host not in _YOUTUBE_HOSTS:
        return url
    t = f"{int(seconds)}s"
    if host.endswith("youtu.be"):
        video_id = parsed.path.strip("/")
        return f"https://www.youtube.com/watch?v={video_id}&t={t}"
    query = dict(parse_qsl(parsed.query))
    query["t"] = t
    return urlunparse(parsed._replace(query=urlencode(query)))


_LEVEL_LABEL = {"red": "🔴 紅色", "yellow": "🟡 黃色", "green": "🟢 綠色"}


class ConsoleNotifier:
    def notify(self, alert: Alert) -> None:
        label = _LEVEL_LABEL.get(alert.level, alert.level)
        print(f"\n{label} [{format_timestamp(alert.start_sec)}] "
              f"命中：{'、'.join(alert.keywords)}")
        if alert.source == "agency_report":
            print("  來源：機關自述/報告段（紅維持紅；黃已降綠彙整不即時提醒）")
        if alert.divisions:
            print(f"  應分派（建議，待核對）：{'、'.join(alert.divisions)}")
        if alert.member:
            print(f"  委員：{alert.member}（ASR，待核對）")
        if alert.request:
            print(f"  要求：{alert.request}（節錄，待核對）")
        if alert.deadline:
            print(f"  期限：{alert.deadline}")
        print(f"  「{alert.text}」")
        if alert.youtube_link:
            print(f"  回到原時間點：{alert.youtube_link}")

    def notify_followup(self, follow: FollowUp) -> None:
        print(f"\n↳ 後續（{format_timestamp(follow.at_seconds)}）"
              f"被質詢人回應：")
        for line in follow.lines:
            print(f"   - {line}")


def _accepts_alert_id(notifier) -> bool:
    """True when the notifier's notify() takes an alert_id keyword."""
    try:
        params = inspect.signature(notifier.notify).parameters
    except (TypeError, ValueError):
        return False
    return "alert_id" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


class FollowUp:
    """某則提醒的「被質詢人回應」後續訊息（1–2 分鐘內彙整）。"""
    def __init__(self, alert, lines, at_seconds):
        self.alert = alert
        self.lines = lines
        self.at_seconds = at_seconds


class FanoutNotifier:
    """Send the same alert to several notifiers (console + LINE).

    A failing notifier never stops the others: the pipeline must keep
    transcribing even when LINE is down or out of quota.
    """

    def __init__(self, *notifiers):
        self.notifiers = [n for n in notifiers if n is not None]

    def notify(self, alert: Alert, alert_id: int | None = None) -> None:
        for notifier in self.notifiers:
            try:
                if _accepts_alert_id(notifier):
                    notifier.notify(alert, alert_id=alert_id)
                else:
                    notifier.notify(alert)
            except Exception as exc:  # keep the stream alive
                print(f"提醒發送失敗（{type(notifier).__name__}）："
                      f"{type(exc).__name__}: {exc}", file=sys.stderr)

    def notify_followup(self, follow: FollowUp) -> None:
        for notifier in self.notifiers:
            fn = getattr(notifier, "notify_followup", None)
            if callable(fn):
                try:
                    fn(follow)
                except Exception as exc:
                    print(f"後續訊息發送失敗（{type(notifier).__name__}）："
                          f"{type(exc).__name__}: {exc}", file=sys.stderr)

    def flush(self) -> None:
        for notifier in self.notifiers:
            flush = getattr(notifier, "flush", None)
            if callable(flush):
                flush()
