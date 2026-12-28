"""整段質詢摘要（事件／問題／該做什麼）＋單一合併通報檔（v8）。

- 回合切法：以 segments.member 為主（會議發言回合：委員被唱名→致謝清空），
  同一委員連續的段落 + 其間受質詢人回應 = 一個回合。
- 摘要：呼叫本機 Ollama（預設 qwen3.5:9b-mlx）依回合全文輸出三行
  【事件】【問題】【應做什麼】；Ollama 不可用時退回規則式摘要。
- 合併通報：整場的提醒合併成「一份」md / html / jpg，避免每則各傳一張
  浪費 LINE 額度。
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

from .extract import summarize as rule_summarize
from .keywords import apply_corrections, load_keywords
from .qa_pdf import _CSS, html_to_jpeg, html_to_pdf
from .notify import format_timestamp
from .resources import local_inference_lock

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3.5:9b-mlx")
MAX_TURN_CHARS = 6000


def build_turns(segments: list[tuple]) -> list[dict]:
    """segments: (start, text, member)。回傳回合清單，每個含起迄與全文。"""
    turns: list[dict] = []
    current: dict | None = None
    for start, text, member in segments:
        if member:
            if current is None or current["member"] != member:
                current = {"member": member, "start": start, "end": start,
                           "parts": []}
                turns.append(current)
        if current is not None:
            current["end"] = start
            current["parts"].append(text)
    for turn in turns:
        turn["text"] = " ".join(turn["parts"])
    return turns


def _fix_names(text: str) -> str:
    """送 LLM 前先套近形詞校正（黃亞萍→黃雅萍、素禪署→數產署…）。"""
    try:
        from pathlib import Path
        path = Path(__file__).resolve().parent.parent / "keywords.yaml"
        if path.exists():
            return apply_corrections(text, load_keywords(path).corrections)
    except Exception:
        pass
    return text


def ollama_summary(text: str, keywords: list[str] | None = None) -> str:
    """本機 LLM 摘要；失敗回空字串由呼叫端 fallback。"""
    text = _fix_names(text)
    prompt = (
        "你是立法院質詢紀錄摘要員。以下是一位委員針對數位產業署的質詢"
        f"（含官員回應）逐字稿，關鍵詞：{'、'.join(keywords or [])}。\n"
        "請用繁體中文輸出三行，每行 20–45 字，每行必須有標點符號"
        "（，、。！？），不要加其他說明：\n"
        "【事件】發生什麼事或討論哪個案件\n"
        "【問題】委員指出的問題或疑慮\n"
        "【應做什麼】委員要求或建議機關做的事（沒有明確要求就寫「未提出明確要求」）\n\n"
        f"逐字稿：\n{text[:MAX_TURN_CHARS]}"
    )
    payload = json.dumps({"model": OLLAMA_MODEL, "prompt": prompt,
                          "stream": False, "think": False}).encode()
    request = urllib.request.Request(
        OLLAMA_URL, data=payload,
        headers={"Content-Type": "application/json"})
    try:
        with local_inference_lock("ollama_turn_summary"):
            with urllib.request.urlopen(request, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        return (data.get("response") or "").strip()
    except Exception:
        return ""


def summarize_turn(turn: dict, keywords: list[str] | None = None) -> str:
    text = turn.get("text") or ""
    if not text:
        return ""
    from .extract import flag_uncertain_units, mask_uncertain_units
    flags = flag_uncertain_units(text)
    unit_note = (f"\n【數字單位待核對：{'、'.join(flags)}】"
                 if flags else "")
    # 截斷量詞先遮蔽再送 LLM，避免模型自行補成「四千公頃」
    text = mask_uncertain_units(text)
    # 會後線步驟2/3/5：順稿＋字詞檢查＋事實差異回圈（上限2，超限退規則版）
    try:
        from .smoothing import verify_and_smooth
        text = verify_and_smooth(_fix_names(text))["text"] or text
    except Exception:
        pass
    from .smoothing import ensure_sentence_end
    out = ollama_summary(text, keywords)
    if out and "【" in out:
        out = "\n".join(ensure_sentence_end(line.strip())
                        for line in out.replace("\n\n", "\n").split("\n")
                        if line.strip())
        return out + unit_note
    return ensure_sentence_end(rule_summarize(text, keywords)) + unit_note


def update_alert_summaries(store, session_id: int,
                           window_before: float = 45.0,
                           window_after: float = 150.0) -> int:
    """為每則提醒產生「該質詢段落」的三行摘要。

    - 以提醒時間為中心，取同一委員回合內 ±秒 的逐字稿餵本機 LLM
      （同一委員但不同題目會拿到不同摘要，不會全部重複）。
    - 沒有委員（主席／決議段）→ 用規則式摘要，不呼叫 LLM。
    """
    seg_rows = store.conn.execute(
        "SELECT start_sec, text, member FROM segments"
        " WHERE session_id = ? ORDER BY start_sec", (session_id,)).fetchall()
    alerts = store.conn.execute(
        "SELECT id, start_sec, keywords, member, text FROM alerts"
        " WHERE session_id = ? ORDER BY start_sec", (session_id,)).fetchall()
    updated = 0
    for aid, start, kws, member, alert_text in alerts:
        keywords = json.loads(kws or "[]")
        # 摘要只依該卡自己的逐字稿段落（alerts.text）；沒有才退回時間窗，
        # 且時間窗只收同委員或未標段落，避免跨段／跨委員張冠李戴。
        own_text = _fix_names(str(alert_text or "").strip())
        if not member:
            from .extract import summarize as rule
            if own_text:
                text = own_text
            else:
                parts = [r[1] for r in seg_rows
                         if start - window_before <= r[0] <= start + window_after]
                text = _fix_names(" ".join(parts))
            store.conn.execute(
                "UPDATE alerts SET summary = ? WHERE id = ?",
                ("（主席／議事段）" + (rule(text, keywords) or "無委員質詢"),
                 aid))
            updated += 1
            continue
        if own_text:
            text = own_text
        else:
            parts = [r[1] for r in seg_rows
                     if start - window_before <= r[0] <= start + window_after
                     and (r[2] == member or not r[2])]
            text = _fix_names(" ".join(parts))
        summary = summarize_turn({"text": text, "member": member}, keywords)
        store.conn.execute("UPDATE alerts SET summary = ? WHERE id = ?",
                           (summary, aid))
        updated += 1
    store.conn.commit()
    return updated


def build_combined_md(alerts: list[dict], meeting: str) -> str:
    lines = [f"# 立法院直播監測 — 質詢重點彙整", "", meeting, "",
             f"共 {len(alerts)} 則提醒", ""]
    for i, a in enumerate(alerts, 1):
        lines.append(
            f"## {i}. {format_timestamp(a['start_sec'])}"
            f"｜{a.get('member') or '（未標記委員）'}"
            f"｜{'、'.join(a.get('keywords') or [])}")
        if a.get("divisions"):
            lines.append(f"- 應分派：{'、'.join(a['divisions'])}")
        if a.get("deadline"):
            lines.append(f"- 期限：{a['deadline']}")
        if a.get("request"):
            lines.append(f"- 要求：{a['request']}")
        if a.get("points") or a.get("responders"):
            from .alert_format import render_markdown
            lines.extend(render_markdown(
                {"points": a.get("points") or [],
                 "responders": a.get("responders") or [],
                 "fallback": False}))
        else:
            summary = a.get("summary") or "—"
            for line in summary.split("\n"):
                lines.append(f"- {line}")
        if a.get("youtube_link"):
            lines.append(f"- 連結：{a['youtube_link']}")
        lines.append("")
    lines.append("> 逐字稿為 ASR 原文（含誤字）；委員姓名經名冊校正；"
                 "摘要由本機 LLM 依整段質詢產生，請人工核對。")
    return "\n".join(lines) + "\n"


def build_combined_html(alerts: list[dict], meeting: str) -> str:
    parts = ["<html><head><meta charset='utf-8'><style>", _CSS,
             "h2 {font-size:12pt;margin:14px 0 4px 0;} ul{margin:2px 0 0 18px;}"
             "</style></head><body>",
             "<h1>立法院直播監測 — 質詢重點彙整</h1>",
             f"<div style='color:#666'>{html.escape(meeting)}　共 {len(alerts)} 則</div>"]
    for i, a in enumerate(alerts, 1):
        parts.append(
            "<h2>{}. {}｜{}｜{}</h2>".format(
                i, format_timestamp(a["start_sec"]),
                html.escape(a.get("member") or "（未標記委員）"),
                html.escape("、".join(a.get("keywords") or []))))
        parts.append("<ul>")
        if a.get("divisions"):
            parts.append(f"<li>應分派：{html.escape('、'.join(a['divisions']))}</li>")
        if a.get("deadline"):
            parts.append(f"<li>期限：{html.escape(a['deadline'])}</li>")
        if a.get("request"):
            parts.append(f"<li>要求：{html.escape(a['request'])}</li>")
        if a.get("points") or a.get("responders"):
            from .alert_format import render_markdown
            for line in render_markdown(
                    {"points": a.get("points") or [],
                     "responders": a.get("responders") or [],
                     "fallback": False}):
                parts.append(f"<li>{html.escape(line.lstrip('- '))}</li>")
        else:
            for line in (a.get("summary") or "—").split("\n"):
                parts.append(f"<li>{html.escape(line)}</li>")
        if a.get("youtube_link"):
            parts.append(f"<li>連結：{html.escape(a['youtube_link'])}</li>")
        parts.append("</ul>")
    parts.append("<div class='foot'>逐字稿為 ASR 原文；摘要由本機 LLM 依整段"
                 "質詢產生，請人工核對。</div></body></html>")
    return "".join(parts)


def load_alert_rows(store, session_id: int) -> list[dict]:
    rows = store.conn.execute(
        "SELECT level, start_sec, keywords, divisions, text, youtube_link,"
        " member, request, deadline, summary, points, responders FROM alerts"
        " WHERE session_id = ? ORDER BY start_sec", (session_id,)).fetchall()
    def _load(v):
        if isinstance(v, str):
            try:
                return json.loads(v or "[]")
            except Exception:
                return []
        return v or []
    return [{"level": r[0], "start_sec": r[1], "keywords": json.loads(r[2]),
             "divisions": json.loads(r[3]), "text": r[4], "youtube_link": r[5],
             "member": r[6], "request": r[7], "deadline": r[8],
             "summary": r[9], "points": _load(r[10]),
             "responders": _load(r[11])} for r in rows]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="monitor.turn_summary",
        description="整段質詢摘要＋合併通報檔（一份 md / jpg）")
    parser.add_argument("--db", required=True)
    parser.add_argument("--session", type=int, default=1)
    parser.add_argument("--meeting", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--no-llm", action="store_true",
                        help="不呼叫 Ollama，用規則式摘要")
    args = parser.parse_args(argv)
    from .storage import Store
    store = Store(args.db)
    if args.no_llm:
        global ollama_summary
        ollama_summary = lambda *a, **k: ""   # noqa: E731
    updated = update_alert_summaries(store, args.session)
    alerts = load_alert_rows(store, args.session)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    md = out / "質詢重點彙整.md"
    md.write_text(build_combined_md(alerts, args.meeting), encoding="utf-8")
    doc = build_combined_html(alerts, args.meeting)
    jpg = out / "質詢重點彙整.jpg"
    ok_jpg = html_to_jpeg(doc, jpg, window="960,2000")
    pdf = out / "質詢重點彙整.pdf"
    html_to_pdf(doc, pdf)
    print(f"摘要更新 {updated} 則；輸出：{md} / {jpg if ok_jpg else 'jpg 失敗'}"
          f" / {pdf}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
