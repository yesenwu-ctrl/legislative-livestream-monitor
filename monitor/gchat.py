"""Google Chat 推播（三階段通報的主通道；2026-12-15 規格）。

- webhook URL 只從環境變數 GCHAT_WEBHOOK_URL 或 macOS Keychain
  （服務名稱 gchat-webhook-url）讀取；不寫檔、不進 log。
- 訊息格式：Google Chat incoming webhook 的文字（markdown）payload；
  可用 threadKey 讓同議題串在同一 thread（「第 1 階段」用）。
- 內容邊界（規格第 4 點）：內部判斷（應分派組別、應做什麼）只在
  Google Chat；LINE 版由 line.build_card(stage1=True) 自動移除。
- 若 webhook 尚未設定（Workspace 管理員未開放），`GChatClient` 為
  no-op 並在 stderr 記一次警告，不影響其他通道。
"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request

from .notify import Alert, format_timestamp
from .smoothing import ensure_sentence_end

KEYCHAIN_SERVICE = "gchat-webhook-url"
ENV_NAME = "GCHAT_WEBHOOK_URL"


def _clean_url(url: str) -> str:
    """去空白與外層角括號（貼文件範例 `-w '<URL>'` 常把 <> 一起存進來）。"""
    u = (url or "").strip()
    while len(u) >= 2 and u[0] == "<" and u[-1] == ">":
        u = u[1:-1].strip()
    return u


def load_webhook_url(service: str = KEYCHAIN_SERVICE) -> str:
    import os
    url = _clean_url(os.environ.get(ENV_NAME, ""))
    if url:
        return url
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-w"],
            capture_output=True, text=True, timeout=10,
            errors="replace")
        if out.returncode == 0:
            return _clean_url(out.stdout or "")
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


class GChatClient:
    """Google Chat incoming webhook 客戶端（只有標準庫）。"""

    def __init__(self, webhook_url: str, dry_run: bool = False,
                 timeout: float = 10.0):
        self.webhook_url = webhook_url
        self.dry_run = dry_run
        self.timeout = timeout
        self.sent = 0
        self.failed = 0
        self.last_error = ""
        self._warned = False

    @property
    def enabled(self) -> bool:
        return bool(self.webhook_url) or self.dry_run

    def send(self, text: str, thread_key: str | None = None) -> bool:
        if not self.enabled:
            if not self._warned:
                print("Google Chat webhook 尚未設定（略過 Google Chat 推播）",
                      file=sys.stderr)
                self._warned = True
            return False
        payload: dict = {"text": text[:3900]}
        if thread_key:
            # 實測（2026-12-15, 真 webhook）：incoming webhook 不接受
            # messageReplyOption → HTTP 400 Unknown name；只帶 threadKey 可行。
            payload["thread"] = {"threadKey": thread_key}
        blob = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if self.dry_run:
            print("[Google Chat dry-run] " + json.dumps(
                payload, ensure_ascii=False)[:500], file=sys.stderr)
            self.sent += 1
            return True
        request = urllib.request.Request(
            self.webhook_url, data=blob, method="POST",
            headers={"Content-Type": "application/json; charset=UTF-8"})
        try:
            with urllib.request.urlopen(
                    request, timeout=self.timeout) as response:
                response.read()
            self.sent += 1
            return True
        except urllib.error.HTTPError as exc:
            self.last_error = f"HTTP {exc.code}"
        except (urllib.error.URLError, OSError) as exc:
            self.last_error = type(exc).__name__
        self.failed += 1
        print(f"Google Chat 推播失敗：{self.last_error}", file=sys.stderr)
        return False


def build_stage1_text(alert: Alert, meeting: str,
                      include_internal: bool = True) -> str:
    """第 1 階段即時通報文字（Google Chat 版含內部判斷）。"""
    lines = [f"*{meeting}*", ""]
    who = alert.member or "委員（未辨識）"
    lines.append(f"時間：{format_timestamp(alert.start_sec)}｜委員：{who}")
    lines.append(f"議題：{'、'.join(alert.keywords) or '—'}")
    if alert.request:
        lines.append(f"委員要求：{ensure_sentence_end(alert.request)}")
    if alert.deadline:
        lines.append(f"期限：{alert.deadline}")
    if include_internal and alert.divisions:
        lines.append(f"應分派（初步判斷）：{'、'.join(alert.divisions)}")
    if alert.structured:
        from .alert_format import render_text
        lines.append(render_text(alert.structured))
    if include_internal and alert.summary:
        lines.append("摘要：")
        lines.extend(f"　{ensure_sentence_end(l)}"
                     for l in alert.summary.split("\n")[:4] if l.strip())
    if alert.youtube_link:
        lines.append(f"<{alert.youtube_link}|回到原時間點>")
    return "\n".join(lines)


def send_correction(client: GChatClient, thread_key: str, original: str,
                    corrected: str, note: str = "") -> bool:
    """第 3 階段更正訊息（在原 thread 回覆「更正：原通報 X，應為 Y」）。"""
    text = f"*更正*：原通報「{original}」，應為「{corrected}」"
    if note:
        text += f"\n說明：{note}"
    return client.send(text, thread_key=thread_key)


class GChatNotifier:
    """Pipeline notifier：把每則提醒即時推到 Google Chat（主通道）。

    thread_key 用「委員／首個命中詞」讓同議題串在同一 thread；
    內容含內部判斷（應分派、摘要），依規格只出現在 Google Chat。
    """

    def __init__(self, client: GChatClient, meeting: str = "",
                 store=None):
        self.client = client
        self.meeting = meeting
        self.store = store
        self.skipped = 0

    def notify(self, alert: Alert, alert_id: int | None = None) -> None:
        if not self.client.enabled:
            self.skipped += 1
            return
        topic = alert.keywords[0] if alert.keywords else str(alert_id or "x")
        thread_key = f"{alert.member or '未辨識'}:{topic}"
        text = build_stage1_text(alert, self.meeting, include_internal=True)
        ok = self.client.send(text, thread_key=thread_key)
        if self.store is not None:
            try:
                self.store.add_gchat_push(
                    alert_id=alert_id, status="sent" if ok else "failed",
                    error=None if ok else (self.client.last_error or "unknown"))
            except Exception:
                pass

    def notify_followup(self, follow) -> None:
        alert = follow.alert
        topic = alert.keywords[0] if alert.keywords else ""
        thread_key = f"{alert.member or '未辨識'}:{topic}"
        text = (f"↳ 後續回應（{format_timestamp(follow.at_seconds)}）"
                f"｜{alert.official or '被質詢人'}\n"
                + "\n".join(f"・{l}" for l in follow.lines[:8]))
        self.client.send(text, thread_key=thread_key)

    def flush(self) -> None:
        pass
