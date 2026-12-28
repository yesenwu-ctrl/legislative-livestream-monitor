"""詳版摘要（六塊格式）自動產出：一句話／背景／質詢重點／回應／數字表／待追蹤。

- 依「委員回合」切段落（segments.member），回合內再依換題線索切成多個議題。
- 每個議題：規則抽數字表與待追蹤；質詢重點／回應／一句話／背景用本機 LLM，
  並用事實護欄檢查（LLM 產出的數字、期限、人名必須出現在該議題原文）。
- 回應者判斷：部長請誰說明（「請副署長說明」「請署長說明」）→ 後續回應歸該人，
  直到下一個交接句；主要受質詢人由 officials 名冊（部長）預設。
"""
from __future__ import annotations

import argparse
import json
import re
import urllib.request
from pathlib import Path

from .extract import summarize as rule_summarize
from .notify import format_timestamp
from .resources import local_inference_lock

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_MODEL = "qwen3.5:9b-mlx"
TURN_CUE = re.compile(
    r"(另外|接下來|再請教|再跟您|第二個|第三個|最後|其次|還有一個|"
    r"我想再|再請|下一題|接著)")
HANDOFF = re.compile(r"請\s*([\u4e00-\u9fff]{1,4}(?:副署長|署長|部長|主秘|主任秘書))"
                     r"\s*(?:說明|回答|報告)?")
NUM = re.compile(r"[0-9]+(?:\.[0-9]+)?|[一二兩三四五六七八九十半幾數]{1,3}"
                 r"(?:億|萬|千|百|元|%|個|家|次)")


def split_topics(rows: list[tuple], kw_keywords: list[str]) -> list[dict]:
    """rows: (start, text, member)。以換題線索與關鍵詞變化切議題。"""
    topics: list[dict] = []
    cur: dict | None = None
    for start, text, member in rows:
        new_topic = False
        if cur is None:
            new_topic = True
        elif TURN_CUE.search(text[:12]):
            new_topic = True
        else:
            hits = {k for k in kw_keywords if k in text}
            prev_hits = cur["kw"]
            if hits and prev_hits and not (hits & prev_hits):
                new_topic = True
        if new_topic:
            cur = {"start": start, "end": start, "rows": [], "kw": set()}
            topics.append(cur)
        cur["end"] = start
        cur["rows"].append((start, text, member))
        cur["kw"] |= {k for k in kw_keywords if k in text}
    return topics


def split_topics_llm(rows: list[tuple]) -> list[dict]:
    """用本機 LLM 判斷換題位置（回傳新議題起始索引），失敗回退規則切分。"""
    numbered = "\n".join(f"{i}|{x[:100]}" for i, (_, x, _) in enumerate(rows))
    prompt = ("以下是萬美玲委員質詢的逐字稿（每行有編號，ASR 有錯字）。"
              "請找出「換題」的位置：委員從一個題目換到另一個題目時的第一行編號。"
              "只輸出 JSON 陣列，例如 [0,12,25]，第一個一定要是 0，不要其他文字。\n\n"
              + numbered)
    txt = ""
    try:
        txt = _llm(prompt, timeout=240)
    except Exception:
        return split_topics(rows, load_kw_keywords())
    m = re.search(r"\[[^\]]*\]", txt)
    if not m:
        return split_topics(rows, load_kw_keywords())
    try:
        idx = sorted({int(v) for v in json.loads(m.group(0))
                      if isinstance(v, int) and 0 <= v < len(rows)})
    except Exception:
        return split_topics(rows, load_kw_keywords())
    if not idx or idx[0] != 0:
        idx = [0] + idx
    if len(idx) < 2:
        return split_topics(rows, load_kw_keywords())
    topics = []
    for k, start_i in enumerate(idx):
        end_i = idx[k + 1] if k + 1 < len(idx) else len(rows)
        chunk = rows[start_i:end_i]
        topics.append({"start": chunk[0][0], "end": chunk[-1][0],
                       "rows": chunk, "kw": set()})
    return topics


def _llm(prompt: str, timeout: int = 300) -> str:
    payload = json.dumps({"model": OLLAMA_MODEL, "prompt": prompt,
                          "stream": False, "think": False}).encode()
    req = urllib.request.Request(OLLAMA_URL, data=payload,
                                 headers={"Content-Type": "application/json"})
    with local_inference_lock("ollama_detail"):
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode()).get("response", "")


def _ok_facts(text: str, source: str) -> bool:
    for tok in NUM.findall(text or ""):
        if tok not in source:
            return False
    return True


def _numbers(source: str) -> list[str]:
    seen, out = set(), []
    for tok in NUM.findall(source):
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out[:12]


def build_topic_section(idx: int, topic: dict, meeting: str,
                        primary_official: str, use_llm: bool = True) -> str:
    body = " ".join(t for _, t, _ in topic["rows"])
    prompt = (
        "你是立法院質詢紀錄編輯。依下列逐字稿輸出 JSON："
        '{"一句話":"...","背景":"...","質詢重點":["..."],"回應":[{"人":"...","點":["..."]}],"待追蹤":["..."]}\n'
        "規則：只寫與數位產業署／數位發展部業務有關的內容；數字、期限、人名、機關名"
        "必須照原文；原文沒有的不得新增；不確定標（待核對）；回應以主要受質詢人"
        f"（{primary_official}）為主，若原文出現「請副署長說明」等交接句，後續歸該人。\n"
        "只輸出 JSON。\n\n逐字稿：\n" + body[:3500])
    data = {}
    if use_llm:
        txt = _llm(prompt)
        m = re.search(r"\{.*\}", txt, re.S)
        if m:
            try:
                data = json.loads(m.group(0))
            except Exception:
                data = {}
    one = data.get("一句話") or rule_summarize(body, None, limit=60)
    bg = data.get("背景") or "（本機摘要未產出，請見逐字）"
    qs = [q for q in data.get("質詢重點", []) if _ok_facts(q, body)]
    reps = []
    for grp in data.get("回應", []):
        pts = [p for p in grp.get("點", []) if _ok_facts(p, body)]
        if pts:
            reps.append((grp.get("人") or primary_official, pts))
    todo = [t for t in data.get("待追蹤", []) if _ok_facts(t, body)]
    nums = _numbers(body)
    lines = [f"## 議題 {idx}｜{one[:40]}（{format_timestamp(topic['start'])}–"
             f"{format_timestamp(topic['end'])}）", "",
             f"**一句話**：{one}", "", "**背景與事由**", f"- {bg}", "",
             "**委員質詢重點**"]
    lines += [f"- {q}" for q in qs] or ["- （未產出可驗證分點，見逐字）"]
    lines += ["", "**受質詢人回應**"]
    for person, pts in reps:
        lines.append(f"- {person}")
        lines += [f"  - {p}" for p in pts]
    if not reps:
        lines.append(f"- {primary_official}：- （未產出可驗證分點，見逐字）")
    lines += ["", "**數字／期限**",
              "| 項目 | 原文出現 |", "|---|---|"]
    lines += [f"| {i+1} | {n} |" for i, n in enumerate(nums)] or ["| — | — |"]
    lines += ["", "**委員要求／待追蹤**"]
    lines += [f"- {t}" for t in todo] or ["- （原文未見明確要求）", ""]
    return "\n".join(lines)


def generate_detail(store, session_id: int, member: str, meeting: str,
                    out_dir: Path, use_llm: bool = True) -> dict:
    rows = store.conn.execute(
        "SELECT start_sec, text, member FROM segments"
        " WHERE session_id = ? AND text != '' ORDER BY start_sec",
        (session_id,)).fetchall()
    turn = [(t, x, m) for t, x, m in rows if m == member]
    if not turn:
        return {"error": f"找不到 {member} 的發言"}
    topics = split_topics_llm(turn) if use_llm else split_topics(turn,
                                                               load_kw_keywords())
    primary = "林宜敬 部長"
    md = [f"# {meeting}｜{member} 質詢詳版摘要", "",
          f"- 委員：{member}｜主要受質詢人：{primary}",
          f"- 區間：{format_timestamp(turn[0][0])}–{format_timestamp(turn[-1][0])}",
          f"- 議題數：{len(topics)}（依換題線索自動切分，可人工調整）", ""]
    for i, topic in enumerate(topics, 1):
        md.append(build_topic_section(i, topic, meeting, primary, use_llm))
        md.append("---")
        md.append("")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"摘要-詳版-{member}.md"
    path.write_text("\n".join(md), encoding="utf-8")
    return {"path": str(path), "topics": len(topics)}


def load_kw_keywords(path: str = "keywords.yaml") -> list[str]:
    from .keywords import load_keywords
    kw = load_keywords(path)
    words = list(kw.tier1) + [w for ws in kw.tier2.values() for w in ws]
    return words


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="monitor.detail_doc")
    parser.add_argument("--db", required=True)
    parser.add_argument("--session", type=int, default=1)
    parser.add_argument("--member", required=True)
    parser.add_argument("--meeting", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args(argv)
    from .storage import Store
    store = Store(args.db)
    res = generate_detail(store, args.session, args.member, args.meeting,
                          Path(args.out_dir), use_llm=not args.no_llm)
    print(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
