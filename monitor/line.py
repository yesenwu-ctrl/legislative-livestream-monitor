"""LINE Messaging API push (v5).

Design fixed by README "LINE 推播設計（2026-12-12 使用者選定）":

- 紅色提醒 → 群組（groupId），即時推播。
- 黃色 → 使用者個人，彙整為每小時一則（`--line-digest-minutes`）。
- 綠色 → 不推播。
- token 來源優先序：`--line-token-command` > `LINE_CHANNEL_ACCESS_TOKEN`
  > 專案 `.env` > macOS Keychain（`security find-generic-password`）。
  token 絕不出現在輸出、例外訊息或 SQLite。
- 免費額度 200 則/月，推到群組會依人數倍增：`line_quota` 表累計，
  達 `--line-quota-warn` 時在 stderr 提醒。
- 訊息為 Flex Message 卡片（分級／時間／命中／應分派組別／引句／
  回原時間點按鈕）。只推公開會議事實，內部註記不經 LINE。
- 無 webhook：push 不需要；groupId 由暫時 webhook 取得後寫入設定。

不使用 `requests`（requirements 沒列）：只用標準庫 urllib。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .notify import Alert, format_timestamp
from .smoothing import ensure_sentence_end

DEFAULT_ENDPOINT = "https://api.line.me/v2/bot/message/push"
DEFAULT_KEYCHAIN_SERVICE = "pi-line-channel-token"
LEVEL_COLOR = {"red": "#D93025", "yellow": "#F9AB00", "green": "#188038"}
LEVEL_LABEL = {"red": "🔴 紅色", "yellow": "🟡 黃色", "green": "🟢 綠色"}
MAX_TEXT = 900          # 引句截斷長度，避免超出 LINE 單訊息上限


class LineConfigError(RuntimeError):
    """設定缺失或非法；訊息不含 token。"""


@dataclass
class LineConfig:
    group_id: str = ""            # 紅色 → 群組
    user_id: str = ""             # 黃色彙整 → 個人
    check_quota: bool = True      # LINE-SETUP.md §4-4 推播前查額度
    stage1: bool = False          # 三階段規格：不分級即時通報（LINE 版公開事實）
    degrade_to_personal_at: float = 0.9   # 月用量達 90% → LINE 只推個人
    token: str = field(default="", repr=False)
    endpoint: str = DEFAULT_ENDPOINT
    digest_minutes: float = 60.0
    quota_warn: int = 150         # 每月提醒門檻（免費 200）
    dry_run: bool = False
    timeout: float = 10.0
    retries: int = 2

    def target_for(self, level: str) -> str:
        # 2026-12-15 使用者決定：紅與黃都推「立院直播通報」群組；
        # 未設定 group_id 時才退回個人（user_id）。
        if level in ("red", "yellow"):
            return self.group_id or self.user_id
        return ""

    @property
    def enabled(self) -> bool:
        return bool(self.token or self.dry_run) and bool(
            self.group_id or self.user_id)


def load_token(command: str | None = None, env_file: Path | None = None,
               keychain_service: str = DEFAULT_KEYCHAIN_SERVICE) -> str:
    """Resolve the channel access token. Never logs or returns it via
    exceptions."""
    if command:
        try:
            out = subprocess.run(command, shell=True, capture_output=True,
                                 text=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as exc:
            raise LineConfigError(
                f"token 指令執行失敗（{type(exc).__name__}）") from None
        token = (out.stdout or "").strip()
        if not token:
            raise LineConfigError("token 指令沒有輸出")
        return token
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    if token:
        return token
    path = env_file or Path.cwd() / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("LINE_CHANNEL_ACCESS_TOKEN="):
                value = line.split("=", 1)[1].strip().strip('"').strip("'")
                if value:
                    return value
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", keychain_service, "-w"],
            capture_output=True, text=True, timeout=10)
        token = (out.stdout or "").strip()
        if out.returncode == 0 and token:
            return token
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def build_card(alert: Alert, *, meeting: str = "", stage1: bool = False) -> dict:
    """Flex Message bubble for one alert — public facts only.

    stage1=True（2026-12-15 三階段規格）：第 1 階段不分紅黃，標題改中性色
    「立法院提醒」；LINE 版只留公開事實（委員、議題、時間、引句、連結），
    不放「應分派」「摘要」等內部判斷（那些只進 Google Chat）。
    """
    from .extract import excerpt
    text = excerpt(alert.text.strip(), alert.keywords)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "…"
    hits = "、".join(alert.keywords) or "—"
    divisions = "、".join(alert.divisions) or "（待人工判定）"
    header_color = ("#1a73e8" if stage1
                    else LEVEL_COLOR.get(alert.level, "#666666"))
    header_title = ("立法院提醒（即時）" if stage1
                    else f"{LEVEL_LABEL.get(alert.level, alert.level)} 立法院提醒")
    def _row(label: str, value: str) -> dict:
        return {"type": "text", "text": f"{label} {value or '待核對'}",
                "size": "sm", "color": "#666666", "wrap": True}

    body_contents: list[dict] = []
    if not stage1:
        body_contents.append(_row("分級", LEVEL_LABEL.get(alert.level,
                                                          alert.level)))
    body_contents += [
        _row("時間", format_timestamp(alert.start_sec)),
        _row("質詢委員", "程序宣讀" if alert.member == "主席" else (alert.member or "（未辨識）")),
        _row("被質詢人", "（程序宣讀，無回應者）" if alert.member == "主席" else (alert.official or "（待核對）")),
        _row("議題", hits),
        _row("要求", alert.request or "無"),
        _row("期限", alert.deadline or "無"),
    ]
    if not stage1:
        body_contents += [
            _row("應分派", divisions),
            *([_row("摘要", ensure_sentence_end(alert.summary[:90]))]
              if alert.summary else []),
        ]
    structured = getattr(alert, 'structured', None)
    if structured:
        from .alert_format import render_flex_body
        body_contents += render_flex_body(structured)
    body_contents += [
        {"type": "separator", "margin": "md"},
        {"type": "text", "text": text, "size": "sm", "wrap": True,
         "margin": "md"},
    ]
    if alert.source == "agency_report":
        body_contents.append(
            {"type": "text", "text": "來源：機關自述／報告段",
             "size": "xs", "color": "#999999", "margin": "sm"})
    bubble = {
        "type": "bubble",
        "header": {
            "type": "box", "layout": "vertical",
            "backgroundColor": header_color,
            "contents": [
                {"type": "text", "text": header_title,
                 "color": "#FFFFFF", "weight": "bold", "size": "md"},
            ] + ([{"type": "text", "text": meeting, "color": "#FFFFFF",
                   "size": "xs", "margin": "sm"}] if meeting else []),
        },
        "body": {"type": "box", "layout": "vertical",
                 "contents": body_contents},
    }
    if alert.youtube_link:
        bubble["footer"] = {
            "type": "box", "layout": "vertical", "contents": [{
                "type": "button", "style": "primary", "color": header_color,
                "action": {"type": "uri", "label": "回到原時間點",
                           "uri": alert.youtube_link},
            }],
        }
    alt_level = ("提醒" if stage1
                 else LEVEL_LABEL.get(alert.level, alert.level))
    return {"type": "flex", "altText": (
        f"{alt_level} {format_timestamp(alert.start_sec)} {hits[:40]}"),
        "contents": bubble}


def build_digest(alerts: list[Alert], *, meeting: str = "") -> dict:
    """One text message summarising buffered yellow alerts."""
    lines = [f"🟡 黃色彙整（{len(alerts)} 則）" + (f"｜{meeting}" if meeting else "")]
    for alert in alerts[-15:]:
        hits = "、".join(alert.keywords)
        who = f"{alert.member}｜" if alert.member else ""
        lines.append(f"・{format_timestamp(alert.start_sec)} {who}{hits}")
        if alert.summary:
            lines.append(f"  摘要：{alert.summary[:70]}")
        if alert.divisions:
            lines.append(f"  分派：{'、'.join(alert.divisions)}")
        if alert.youtube_link:
            lines.append(f"  {alert.youtube_link}")
    text = "\n".join(lines)
    if len(text) > 4900:
        text = text[:4900] + "…"
    return {"type": "text", "text": text}


class LineClient:
    """Minimal Messaging API client (stdlib only)."""

    def __init__(self, config: LineConfig):
        self.config = config
        self.sent = 0
        self.failed = 0
        self.last_error = ""

    # -- read-only endpoints (quota / members) ------------------------
    def _api_base(self) -> str:
        """https://api.line.me from the push endpoint (mock-friendly)."""
        endpoint = self.config.endpoint
        marker = "/v2/bot/"
        return endpoint.split(marker, 1)[0] if marker in endpoint \
            else "https://api.line.me"

    def _get(self, path: str) -> dict | None:
        request = urllib.request.Request(
            self._api_base() + path, method="GET",
            headers={"Authorization": f"Bearer {self.config.token}"})
        try:
            with urllib.request.urlopen(
                    request, timeout=self.config.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            self.last_error = f"GET {path} HTTP {exc.code}"
            return None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            self.last_error = f"GET {path} {type(exc).__name__}"
            return None

    def quota(self) -> dict:
        """{"limit": int|None, "used": int|None, "remaining": int|None}.

        limit None 表示方案無上限（type=none）。查不到時全部 None,
        呼叫端應以「未知」處理（保守：不阻擋但記錄）。"""
        limit_info = self._get("/v2/bot/message/quota")
        usage_info = self._get("/v2/bot/message/quota/consumption")
        limit = None
        if (isinstance(limit_info, dict)
                and limit_info.get("type") == "limited"
                and limit_info.get("value") is not None):
            limit = int(limit_info["value"])
        elif isinstance(limit_info, dict) and limit_info.get("type") == "none":
            limit = None
        used = None
        if isinstance(usage_info, dict) and "totalUsage" in usage_info:
            used = int(usage_info["totalUsage"])
        remaining = None if limit is None or used is None else max(0, limit - used)
        return {"limit": limit, "used": used, "remaining": remaining}

    def group_member_count(self, group_id: str) -> int | None:
        data = self._get(f"/v2/bot/group/{group_id}/members/count")
        if isinstance(data, dict) and "count" in data:
            try:
                return int(data["count"])
            except (TypeError, ValueError):
                return None
        return None

    def push(self, to: str, messages: list[dict]) -> bool:
        if not to:
            self.last_error = "缺少收件對象（group_id/user_id 未設定）"
            self.failed += 1
            return False
        payload = json.dumps({"to": to, "messages": messages},
                             ensure_ascii=False).encode("utf-8")
        if self.config.dry_run:
            print("[LINE dry-run] " + json.dumps(
                {"to": to, "messages": messages}, ensure_ascii=False)[:400],
                file=sys.stderr)
            self.sent += 1
            return True
        for attempt in range(self.config.retries + 1):
            request = urllib.request.Request(
                self.config.endpoint, data=payload, method="POST",
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {self.config.token}"})
            try:
                with urllib.request.urlopen(
                        request, timeout=self.config.timeout) as response:
                    response.read()
                self.sent += 1
                return True
            except urllib.error.HTTPError as exc:
                # Never surface the Authorization header in the message.
                detail = exc.read()[:200].decode("utf-8", "replace")
                self.last_error = f"HTTP {exc.code}: {detail}"
                if exc.code == 429 or 500 <= exc.code < 600:
                    time.sleep(min(2 ** attempt, 5))
                    continue
                self.failed += 1
                return False
            except (urllib.error.URLError, OSError) as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                time.sleep(min(2 ** attempt, 5))
        self.failed += 1
        return False


class LineNotifier:
    """Notifier for the pipeline: red pushes now, yellow buffers a digest.

    `store` (optional) records each push for quota accounting and
    idempotency; `alert_id` is passed through `notify(alert, alert_id)`.
    """

    def __init__(self, config: LineConfig, client: LineClient | None = None,
                 store=None, meeting: str = ""):
        self.config = config
        self.client = client or LineClient(config)
        self.store = store
        self.meeting = meeting
        self._digest: list[Alert] = []
        self._last_flush = time.monotonic()
        self.skipped = 0
        self.degraded = 0
        self.skipped_quota = 0
        self.duplicates = 0
        self._quota: dict | None = None
        self._group_cost: int | None = None
        self.quota_warnings: list[int] = []

    # -- pipeline interface -------------------------------------------
    def notify(self, alert: Alert, alert_id: int | None = None) -> None:
        if not self.config.enabled:
            self.skipped += 1
            return
        if self.config.stage1:
            # 第 1 階段：不分級，一律即時推（內容只公開事實）
            self._send(alert, alert_id,
                       build_card(alert, meeting=self.meeting, stage1=True))
            return
        if alert.level == "red":
            self._send(alert, alert_id, build_card(alert, meeting=self.meeting))
        elif alert.level == "yellow":
            self._digest.append(alert)
            if self._digest_due():
                self.flush()
        else:
            self.skipped += 1

    def _digest_due(self) -> bool:
        return (time.monotonic() - self._last_flush
                >= self.config.digest_minutes * 60)

    def notify_text(self, text: str) -> None:
        """會後彙整完成通知（第2階段）。"""
        if not self.config.enabled:
            return
        target = self.config.group_id or self.config.user_id
        if target:
            self.client.push(target, [{"type": "text", "text": text}])

    def notify_followup(self, follow) -> None:
        """後續「被質詢人回應」訊息（文字，同一群組）。"""
        if not self.config.enabled or not follow.lines:
            return
        from .notify import format_timestamp
        alert = follow.alert
        head = (f"↳ 後續回應｜{format_timestamp(follow.at_seconds)}｜"
                f"{alert.member or '委員（未辨識）'} → "
                f"{alert.official or '被質詢人'}")
        body = "\n".join(f"・{l}" for l in follow.lines[:6])
        msg = {"type": "text", "text": f"{head}\n{body}"[:4900]}
        target = self.config.target_for(alert.level)
        ok = self.client.push(target, [msg])
        self._record(alert, None, target, "sent" if ok else "failed", 1,
                     None if ok else self.client.last_error)

    def flush(self) -> bool:
        if not self._digest:
            self._last_flush = time.monotonic()
            return True
        batch, self._digest = self._digest, []
        self._last_flush = time.monotonic()
        message = build_digest(batch, meeting=self.meeting)
        return self._send(batch[-1], None, message, count=1)

    # -- internals ----------------------------------------------------
    def _remaining(self) -> int | None:
        """本月剩餘則數；None = 未知（方案無上限或查詢失敗）。"""
        if not self.config.check_quota or self.config.dry_run:
            return None
        if self._quota is None:
            self._quota = self.client.quota()
        return self._quota.get("remaining")

    def _cost(self, target: str) -> int:
        """LINE 計費＝請求次數 × 收件人數（群組有幾人扣幾則）。"""
        if target and target == self.config.group_id:
            if self._group_cost is None:
                self._group_cost = (self.client.group_member_count(target)
                                    or 1)
            return self._group_cost
        return 1

    def _check_quota_warnings(self) -> None:
        """月用量達 50%、80% 各推一則提醒（每門檻一次；80% 時只推 80% 那則）；
        達 90% 只影響黃色（已是合併彙整、不即時），紅色照常。"""
        if self.config.dry_run or self._quota is None:
            return
        limit = self._quota.get("limit")
        used = self._quota.get("used")
        if not limit or used is None:
            return
        used_now = used + getattr(self, "_session_cost", 0)
        ratio = used_now / limit
        threshold = 80 if ratio >= 0.8 else 50 if ratio >= 0.5 else None
        if threshold is None:
            return
        warned = getattr(self, "_warned", set())
        if threshold in warned:
            return
        if self.store is not None and self.store.line_quota_flag(threshold):
            return
        self._warned = warned | {threshold}
        if self.store is not None:
            self.store.mark_line_quota_flag(threshold)
        target = self.config.group_id or self.config.user_id
        msg = {"type": "text", "text": (
            f"⚠️ LINE 推播額度提醒：本月已用 {used_now}/{limit} 則"
            f"（{ratio*100:.0f}%）。紅色提醒照常；達 90% 時黃色只做合併彙整。")}
        if self.client.push(target, [msg]):
            self.quota_warnings.append(threshold)
            self._session_cost = getattr(self, "_session_cost", 0) + 1

    def _record(self, alert: Alert, alert_id: int | None, target: str,
                status: str, cost: int = 0, error: str | None = None) -> None:
        if self.store is None:
            return
        try:
            self.store.add_line_push(
                alert_id=alert_id, level=alert.level, target=target,
                status=status, error=error, messages=cost)
            if status == "sent":
                used = self.store.line_quota_count()
                if used >= self.config.quota_warn:
                    print(f"注意：本月 LINE 推播已達 {used} 則"
                          f"（免費額度 200，群組會依人數倍增）",
                          file=sys.stderr)
        except Exception:  # never break the pipeline on bookkeeping
            pass

    def _send(self, alert: Alert, alert_id: int | None, message: dict,
              count: int = 1) -> bool:
        # 冪等：同一則 alert 已推過就不再推（重試/重跑安全）
        if self.store is not None and self.store.line_push_exists(
                alert_id, alert.level):
            self.duplicates += 1
            return True
        target = self.config.target_for(alert.level)
        remaining = self._remaining()
        # 三階段規格（2026-12-15）：LINE 月用量達 90% → 只推使用者個人
        if (remaining is not None and self.config.user_id
                and target != self.config.user_id and self._quota):
            limit = self._quota.get("limit") or 0
            used = self._quota.get("used")
            if (limit and used is not None
                    and used / limit >= self.config.degrade_to_personal_at):
                print(f"LINE 額度已用 {used}/{limit}（≥90%）→ 改推個人",
                      file=sys.stderr)
                target = self.config.user_id
        cost = self._cost(target) if target else 0
        group_cost = cost
        if remaining is not None and cost > remaining:
            # 額度不足：紅色先降級為個人（1 則），仍不足才跳過並記錄
            fallback = self.config.user_id if alert.level == "red" else ""
            if fallback and fallback != target and remaining >= 1:
                target, cost = fallback, 1
                self.degraded += 1
                print(f"LINE 額度剩 {remaining} 則（群組需 {group_cost} 則）→ "
                      f"紅色降級推個人", file=sys.stderr)
            else:
                self.skipped_quota += 1
                self._record(alert, alert_id, target, "skipped_quota", 0,
                             f"remaining={remaining} cost={cost}")
                print(f"LINE 額度不足（剩 {remaining or 0} 則，需 {cost} 則）："
                      f"本則不推播，已記錄本機", file=sys.stderr)
                return False
        self._check_quota_warnings()
        ok = self.client.push(target, [message])
        if ok:
            self._record(alert, alert_id, target,
                         "dry_run" if self.config.dry_run else "sent", cost)
            if self._quota is not None and self._quota.get("remaining") is not None:
                self._quota["remaining"] = max(
                    0, self._quota["remaining"] - cost)
            if self._quota is not None and self._quota.get("used") is not None:
                self._quota["used"] += cost
        else:
            self._record(alert, alert_id, target, "failed", 0,
                         self.client.last_error[:300] or "unknown")
            print(f"LINE 推播失敗（{alert.level}）：{self.client.last_error}",
                  file=sys.stderr)
        return ok
