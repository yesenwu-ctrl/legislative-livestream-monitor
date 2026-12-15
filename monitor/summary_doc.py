"""第 2 階段：會議結束摘要文件（完整優先；2026-12-15 三階段規格）。

固定欄位（缺項寫「無」不留白）：
  會議名稱、日期、起訖時間、YouTube 連結；
  每則議題：編號、委員、議題、委員要求、期限、官員回應重點、應分派組別、
  時間戳連結；結尾：議題總數、有期限者、待核對數。
產出：本機 MD + PDF 備份；Drive 上傳與連結分享待 Google 認證後補。
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from .notify import format_timestamp
from .qa_pdf import html_to_pdf


_READING_MARK = re.compile(
    r"(?:\d{1,2}\s*[、.．]?\s*)?決議[0-9一二三四五六七八九十]+"
    r"|第[一二三四五六]幕|\d{1,2}\s*減送|宣讀完畢")


def punctuate_reading(text: str) -> str:
    """案件宣讀的 ASR 原文補上標點（決議、幕次、減送、宣讀完畢前加「；」）。"""
    t = re.sub(r"\s+", " ", (text or "").strip())
    if not t:
        return ""
    t = _READING_MARK.sub(lambda m: "；" + m.group(0), t)
    t = re.sub(r"；{2,}", "；", t).lstrip("；")
    # 預算術語是「第X目」不是「第X幕」（ASR 常誤聽）
    t = re.sub(r"第([一二三四五六])幕", r"第\1目", t)
    return t.strip()


def clean_text(text: str) -> str:
    """摘要欄位共用：校正名冊錯字 + 法律用語（第X幕→第X目、條項款目）。"""
    from .turn_summary import _fix_names
    t = _fix_names(text or "")
    # 法律慣用語「條、項、款、目」：預算/AI 的「幕」是 ASR 誤聽，一律改「目」
    t = re.sub(r"第([一二三四五六七八九十0-9]+)\s*幕", r"第\1目", t)
    t = re.sub(r"第([一二三四五六七八九十0-9]+)\s*節", r"第\1目", t)
    return t


def _looks_official(text: str) -> bool:
    return bool(re.search(r"跟委員報告|報告委員|謝謝委員|委員指教|本署|本部|"
                          r"我們會|我們已經|我們現在|我們的|我想|我們有", text))


def qa_parts(store, session_id: int, alert, window_before: float = 60.0,
             window_after: float = 150.0) -> tuple[str, str]:
    """從逐字稿切出「委員說明」與「受質詢者回應」兩段（近逐字摘要）。"""
    from .extract import summarize as rule_summarize
    from .turn_summary import _fix_names
    aid, level, start, kws, divs, text, link, member, req, dl, summ = alert
    rows = store.conn.execute(
        "SELECT start_sec, text, member, source FROM segments"
        " WHERE session_id = ? AND text != '' AND start_sec BETWEEN ? AND ?"
        " ORDER BY start_sec",
        (session_id, start - window_before, start + window_after)).fetchall()
    member_lines, official_lines = [], []
    for t, x, m, src in rows:
        x = _fix_names(x)
        if src == "agency_report" or _looks_official(x):
            official_lines.append(x)
        elif member and m == member:
            member_lines.append(x)
        elif m and m not in ("主席", "委員（未辨識）") and member                 and m == member:
            member_lines.append(x)
    kw = json.loads(kws or "[]")
    mtext = clean_text(rule_summarize(" ".join(member_lines), kw, limit=180)) \
        if member_lines else ""
    otext = clean_text(rule_summarize(" ".join(official_lines), kw, limit=180)) \
        if official_lines else ""
    return mtext, otext


def _ts(sec: float) -> str:
    return format_timestamp(sec)


def _dash(v) -> str:
    return v if v else "無"


def build_summary_md(store, session_id: int, meeting: str,
                     video_url: str = "", date: str = "") -> str:
    rows = store.conn.execute(
        "SELECT id, level, start_sec, keywords, divisions, text, youtube_link,"
        " member, request, deadline, summary FROM alerts"
        " WHERE session_id = ? ORDER BY start_sec", (session_id,)).fetchall()
    segs = store.conn.execute(
        "SELECT MIN(start_sec), MAX(end_sec) FROM segments"
        " WHERE session_id = ?", (session_id,)).fetchone()
    start_s = segs[0] if segs and segs[0] is not None else 0
    end_s = segs[1] if segs and segs[1] is not None else 0
    lines = ["# 會議摘要（第 2 階段・完整版）", "",
             f"- 會議名稱：{meeting or '無'}",
             f"- 日期：{date or _dash(None)}",
             f"- 時間：{_ts(start_s)}–{_ts(end_s)}",
             f"- YouTube 連結：{video_url or '無'}", "",
             "## 議題清單", ""]
    with_deadline = 0
    pending_check = 0
    for i, (aid, level, start, kws, divs, text, link, member, req, dl,
            summary) in enumerate(rows, 1):
        if dl:
            with_deadline += 1
        pending_check += (summary or "").count("待核對")
        req_show = _dash(clean_text(punctuate_reading(req)) if req else None)
        summ_show = _dash(clean_text(punctuate_reading(summary)) if summary
                          else None)
        mtext, otext = qa_parts(store, session_id,
                                (aid, level, start, kws, divs, text, link,
                                 member, req, dl, summary))
        lines += [
            f"### {i}. {_ts(start)}｜{_dash(member)}｜{'、'.join(json.loads(kws))}",
            f"- 委員：{_dash(member)}",
            f"- 議題：{'、'.join(json.loads(kws)) or '無'}",
            f"- 委員要求：{req_show}",
            f"- 期限：{_dash(dl)}",
            f"- 委員說明：{_dash(mtext)}",
            f"- 受質詢者回應：{_dash(otext)}",
            f"- 摘要（系統）：{summ_show}",
            f"- 應分派組別：{'、'.join(json.loads(divs)) or '無'}",
            f"- 時間戳連結：{_dash(link)}",
            ""]
    suspects = (store.suspect_segments(session_id)
                if hasattr(store, "suspect_segments") else [])
    if suspects:
        lines += ["## 待核對（疑似 ASR 幻聽段，請音檔交叉核對）", ""]
        for st, txt in suspects:
            lines.append(f"- {_ts(st)}｜{clean_text(txt)}")
        lines.append("")
    lines += ["## 本場統計", "",
              f"- 議題總數：{len(rows)}",
              f"- 有期限者：{with_deadline}",
              f"- 待核對處：{pending_check}",
              f"- 疑似幻聽段：{len(suspects)}",
              ""]
    return "\n".join(lines)


def _md_to_html(md: str) -> str:
    import html as _html
    out = ["<html><head><meta charset='utf-8'><style>",
           "body{font-family:'PingFang TC',sans-serif;font-size:11pt;line-height:1.5;margin:28px}",
           "h1{font-size:16pt}h2{font-size:13pt;border-left:5px solid #1a73e8;padding-left:8px}",
           "h3{font-size:11.5pt;margin:14px 0 4px}","</style></head><body>"]
    for line in md.splitlines():
        if line.startswith("### "):
            out.append(f"<h3>{_html.escape(line[4:])}</h3>")
        elif line.startswith("## "):
            out.append(f"<h2>{_html.escape(line[3:])}</h2>")
        elif line.startswith("# "):
            out.append(f"<h1>{_html.escape(line[2:])}</h1>")
        elif line.startswith("- "):
            out.append(f"<div>• {_html.escape(line[2:])}</div>")
        elif line.strip():
            out.append(f"<p>{_html.escape(line)}</p>")
    out.append("</body></html>")
    return "".join(out)


def generate_summary(store, session_id: int, meeting: str, out_dir: Path,
                     video_url: str = "", date: str = "") -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md = build_summary_md(store, session_id, meeting, video_url, date)
    md_path = out_dir / "會議摘要.md"
    md_path.write_text(md, encoding="utf-8")
    pdf_path = out_dir / "會議摘要.pdf"
    made_pdf = html_to_pdf(_md_to_html(md), pdf_path)
    n = store.conn.execute("SELECT COUNT(*) FROM alerts WHERE session_id=?",
                           (session_id,)).fetchone()[0]
    return {"md": str(md_path),
            "pdf": str(pdf_path) if made_pdf else None,
            "topics": n}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="monitor.summary_doc")
    parser.add_argument("--db", required=True)
    parser.add_argument("--session", type=int, default=1)
    parser.add_argument("--meeting", required=True)
    parser.add_argument("--video-url", default="")
    parser.add_argument("--date", default="")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)
    from .storage import Store
    store = Store(args.db)
    res = generate_summary(store, args.session, args.meeting,
                           Path(args.out_dir), args.video_url, args.date)
    print(f"摘要已產出：{res['md']}（PDF：{res['pdf']}，議題 {res['topics']} 則）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
