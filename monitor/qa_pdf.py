"""逐字稿 PDF：每則提醒一份「委員發言 + 受質詢人回應」節錄（v7）。

- 來源：SQLite 的 segments / alerts（同一 session）。
- 切法：取提醒段落前後各 WINDOW 段，依 segment.member 標記「委員發言」，
  其餘標「受質詢人／機關說明」。委員姓名為 ASR 經名冊校正後的結果。
- 產出：HTML（Chrome headless 轉 PDF），不引入新套件。
"""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .notify import format_timestamp

WINDOW_BEFORE = 6
WINDOW_AFTER = 8

_CSS = """
body { font-family: "PingFang TC", "Noto Sans TC", sans-serif;
       margin: 28px 32px; color: #111; line-height: 1.55; font-size: 12pt; }
h1 { font-size: 18pt; margin: 0 0 4px 0; }
h2 { font-size: 13pt; margin: 18px 0 6px 0; border-left: 5px solid #D93025;
     padding-left: 8px; }
.meta { border: 1px solid #ddd; border-radius: 6px; padding: 10px 14px;
        margin: 10px 0 14px 0; font-size: 10.5pt; }
.meta div { margin: 2px 0; }
.role { font-weight: bold; }
.member { color: #D93025; }
.official { color: #1a73e8; }
.ts { color: #888; font-size: 9pt; margin-right: 6px; }
.line { margin: 6px 0; page-break-inside: avoid; }
.kw { background: #fff3cd; }
.foot { margin-top: 16px; color: #888; font-size: 9pt; }
"""


def _find_chrome() -> str | None:
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    for path in candidates:
        if Path(path).exists():
            return path
    return shutil.which("google-chrome") or shutil.which("chromium")


def html_to_pdf(html_text: str, out_path: Path) -> bool:
    """用 Chrome headless 把 HTML 轉 PDF；沒有 Chrome 就回 False。"""
    chrome = _find_chrome()
    if not chrome:
        return False
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "doc.html"
        src.write_text(html_text, encoding="utf-8")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [chrome, "--headless", "--disable-gpu", "--no-sandbox",
             f"--print-to-pdf={out_path}", "--no-pdf-header-footer",
             src.as_uri()],
            capture_output=True, timeout=90)
        return out_path.exists() and out_path.stat().st_size > 500


def _highlight(text: str, keywords: list[str]) -> str:
    out = html.escape(text or "")
    for kw in sorted({k for k in keywords if k}, key=len, reverse=True):
        out = out.replace(html.escape(kw),
                          f'<span class="kw">{html.escape(kw)}</span>')
    return out


_CHAIR_RE = re.compile(r"(接下來.{0,6}請|請.{0,12}委員.{0,2}(發言|質詢)|"
                       r"謝謝\s*.{0,4}委員(?!.{0,4}(指教|關心))|主席有請|"
                       r"宣讀|議事錄|出席委員|登記第)")
_OFFICIAL_RE = re.compile(r"(跟委員報告|報告委員|謝謝委員.{0,2}(指教|關心)|"
                          r"委員指教|本署|本部會|我們會|我們已經|我們現在|"
                          r"我們也|本席|署長報告|部長報告)")
_QUESTION_RE = re.compile(r"(請問|想請教|要請教|是不是|為什麼|有沒有|嗎[？?]|"
                          r"請教署長|請教部長|請問署長|請問部長)")


def _role_label(text: str, source: str | None, seg_member: str | None,
                member: str | None, prev_role: str = "") -> str:
    """角色判斷（僅依文字，無聲紋）：主席／受質詢人／委員。

    順序：主席句 → 機關自述 → 明確提問句 → 機關語氣詞 → 沿用前一段角色。"""
    t = text or ""
    if _CHAIR_RE.search(t):
        return "chair"
    if source == "agency_report" or _OFFICIAL_RE.search(t):
        return "official"
    if _QUESTION_RE.search(t):
        return "member"
    return "member" if (seg_member or member) else "unknown"


_ROLE_HTML = {
    "chair": "<span class='role' style='color:#5f6368'>主席／議事</span>",
    "official": "<span class='role official'>受質詢人／機關說明</span>",
    "member": None,   # 由呼叫端補上委員姓名
    "unknown": "<span class='role'>發言者未判定</span>",
}


def _role_html(role: str, seg_member: str | None, member: str | None) -> str:
    if role == "member":
        name = seg_member or member or ""
        return ("<span class='role member'>委員"
                f"{'（' + html.escape(name) + '）' if name else ''}</span>")
    return _ROLE_HTML.get(role, _ROLE_HTML["unknown"])


def _excerpt(store, session_id: int, start_sec: float) -> list[tuple]:
    rows = store.conn.execute(
        "SELECT start_sec, end_sec, text, source, member FROM segments"
        " WHERE session_id = ? AND text != '' ORDER BY start_sec",
        (session_id,)).fetchall()
    if not rows:
        return []
    idx = min(range(len(rows)),
              key=lambda i: abs(rows[i][0] - start_sec))
    lo = max(0, idx - WINDOW_BEFORE)
    hi = min(len(rows), idx + WINDOW_AFTER + 1)
    return rows[lo:hi]


def build_alert_html(alert_row: dict, segments: list[tuple], meeting: str) -> str:
    """alert_row: level/start_sec/keywords/divisions/text/youtube_link/member/
    request/deadline。segments: (start, end, text, source, member)"""
    member = alert_row.get("member") or ""
    keywords = alert_row.get("keywords") or []
    parts = [
        "<html><head><meta charset='utf-8'><style>", _CSS, "</style></head><body>",
        f"<h1>立法院直播監測 — 逐字稿節錄（{html.escape(alert_row['level'])}）</h1>",
        f"<div style='color:#666'>{html.escape(meeting)}</div>",
        "<div class='meta'>",
        f"<div><b>時間</b>　{format_timestamp(alert_row['start_sec'])}</div>",
        f"<div><b>委員</b>　{html.escape(member) or '待核對'}</div>",
        f"<div><b>議題</b>　{html.escape('、'.join(keywords))}</div>",
        f"<div><b>要求</b>　{html.escape(alert_row.get('request') or '—')}</div>",
        f"<div><b>期限</b>　{html.escape(alert_row.get('deadline') or '—')}</div>",
        f"<div><b>應分派</b>　{html.escape('、'.join(alert_row.get('divisions') or []) or '—')}</div>",
        f"<div><b>連結</b>　{html.escape(alert_row.get('youtube_link') or '—')}</div>",
        "</div>",
        "<h2>委員發言與受質詢人回應（逐字稿節錄）</h2>",
    ]
    if not segments:
        parts.append("<div class='line'>（此段沒有逐字稿）</div>")
    prev_role = ""
    for start, _end, text, source, seg_member in segments:
        role = _role_label(text, source, seg_member, member, prev_role)
        prev_role = role
        role = _role_html(role, seg_member, member)
        ctx = "（機關自述／報告段）" if source == "agency_report" else ""
        parts.append(
            f"<div class='line'><span class='ts'>"
            f"{format_timestamp(start)}</span>{role}{ctx}<br>"
            f"{_highlight(text, keywords)}</div>")
    parts.append(
        "<div class='foot'>節錄範圍：提醒段落前後各數段；委員姓名為 ASR "
        "經名冊校正，仍請人工核對。逐字稿原文保留 ASR 誤字。</div>")
    parts.append("</body></html>")
    return "".join(parts)


def generate_for_session(store, session_id: int, meeting: str,
                         out_dir: Path) -> list[Path]:
    """為該 session 的每則提醒產生一份 PDF，回傳產出路徑。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    alerts = store.conn.execute(
        "SELECT id, level, start_sec, keywords, divisions, text, youtube_link,"
        " member, request, deadline FROM alerts WHERE session_id = ?"
        " ORDER BY start_sec", (session_id,)).fetchall()
    made: list[Path] = []
    for (aid, level, start, kws, divs, text, link, member, request,
         deadline) in alerts:
        row = {"id": aid, "level": level, "start_sec": start,
               "keywords": json.loads(kws), "divisions": json.loads(divs),
               "text": text, "youtube_link": link, "member": member,
               "request": request, "deadline": deadline}
        segments = _excerpt(store, session_id, start)
        doc = build_alert_html(row, segments, meeting)
        name = f"alert-{int(start):06d}-{level}.pdf"
        path = out_dir / name
        if html_to_pdf(doc, path):
            made.append(path)
    return made


def build_alert_md(row: dict, segments: list[tuple], meeting: str) -> str:
    """同 PDF 內容的 Markdown 版（寄信用）。"""
    lines = [f"# 立法院直播監測 — 逐字稿節錄（{row['level']}）", "",
             f"{meeting}", "",
             f"- 時間：{format_timestamp(row['start_sec'])}",
             f"- 委員：{row.get('member') or '待核對'}",
             f"- 議題：{'、'.join(row.get('keywords') or [])}",
             f"- 摘要：{row.get('summary') or '—'}",
             f"- 要求：{row.get('request') or '—'}",
             f"- 期限：{row.get('deadline') or '—'}",
             f"- 應分派：{'、'.join(row.get('divisions') or []) or '—'}",
             f"- 連結：{row.get('youtube_link') or '—'}", "",
             "## 委員發言與受質詢人回應（逐字稿節錄）", ""]
    prev = ""
    for start, _end, text, source, seg_member in segments:
        role = _role_label(text, source, seg_member,
                           row.get("member"), prev)
        prev = role
        label = {"chair": "主席／議事", "official": "受質詢人／機關說明",
                 "member": f"委員（{seg_member or row.get('member') or ''}）",
                 "unknown": "發言者未判定"}.get(role, role)
        lines.append(f"- `{format_timestamp(start)}` **{label}**：{text}")
    lines += ["", "> 逐字稿為 ASR 原文（含誤字）；委員姓名經名冊校正；"
              "角色為文字規則判斷，請人工核對。"]
    return "\n".join(lines) + "\n"


def html_to_jpeg(html_text: str, out_path: Path,
                 window: str = "960,1500") -> bool:
    """Chrome headless 截圖 → sips 轉 JPEG（給 LINE 圖片訊息用）。"""
    chrome = _find_chrome()
    if not chrome:
        return False
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "doc.html"
        png = Path(tmp) / "shot.png"
        src.write_text(html_text, encoding="utf-8")
        subprocess.run(
            [chrome, "--headless", "--disable-gpu", "--no-sandbox",
             f"--window-size={window}", f"--screenshot={png}",
             src.as_uri()], capture_output=True, timeout=90)
        if not png.exists():
            return False
        out_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["sips", "-s", "format", "jpeg", "-s",
                        "formatOptions", "80", str(png),
                        "--out", str(out_path)], capture_output=True)
        return out_path.exists() and out_path.stat().st_size > 2000


def generate_all(store, session_id: int, meeting: str, out_dir: Path,
                 make_pdf: bool = True, make_jpeg: bool = True) -> dict:
    """每則提醒輸出 .pdf / .md / .jpg；回傳路徑清單。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = store.conn.execute(
        "SELECT id, level, start_sec, keywords, divisions, text, youtube_link,"
        " member, request, deadline, summary FROM alerts"
        " WHERE session_id = ? ORDER BY start_sec", (session_id,)).fetchall()
    out = {"pdf": [], "md": [], "jpeg": []}
    for (aid, level, start, kws, divs, text, link, member, request,
         deadline, summary) in rows:
        row = {"id": aid, "level": level, "start_sec": start,
               "keywords": json.loads(kws), "divisions": json.loads(divs),
               "text": text, "youtube_link": link, "member": member,
               "request": request, "deadline": deadline,
               "summary": summary}
        segments = _excerpt(store, session_id, start)
        stem = f"alert-{int(start):06d}-{level}"
        md_path = out_dir / f"{stem}.md"
        md_path.write_text(build_alert_md(row, segments, meeting),
                           encoding="utf-8")
        out["md"].append(md_path)
        doc = build_alert_html(row, segments, meeting)
        if make_pdf:
            pdf = out_dir / f"{stem}.pdf"
            if html_to_pdf(doc, pdf):
                out["pdf"].append(pdf)
        if make_jpeg:
            jpg = out_dir / f"{stem}.jpg"
            if html_to_jpeg(doc, jpg):
                out["jpeg"].append(jpg)
    return out
