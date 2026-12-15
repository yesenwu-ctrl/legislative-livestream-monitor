"""Structured alert excerpt (2026-12-15 format)."""
from __future__ import annotations
import json, os, urllib.request
from .extract import excerpt

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3.5:9b-mlx")
PROMPT = (
    "你是立法院質詢紀錄摘要員。以下逐字稿含委員質詢與受質詢人回應（ASR原文，可能有同音誤字）。\n"
    "只輸出JSON：{\"points\":[\"質詢重點每點一句3-5點\"],"
    "\"responders\":[{\"role\":\"主要或輔助\",\"name\":\"姓名\",\"title\":\"職稱\","
    "\"note\":\"輔助接手時間與原因，主要留空\",\"points\":[\"回應要點\"]}]}\n"
    "規則：數字一律用阿拉伯數字（年度、重量、金額、百分比、數量、日期），不得國字與阿拉伯數字混用；人名照抄原文，不得補出原文沒有的事實；質詢重點依序事件事實、影響範圍、"
    "委員要求、委員追問，無明確要求不硬湊；主要為首先答詢者，輔助為被點名接手者並註時間與原話；"
    "去贅詞，每點完整一句無斷尾。\n逐字稿：\n"
)

def llm_structure(text, timeout=180):
    payload = json.dumps({"model": OLLAMA_MODEL, "prompt": PROMPT + text[:8000],
                          "stream": False, "think": False, "format": "json"}).encode()
    req = urllib.request.Request(OLLAMA_URL, data=payload,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        out = json.loads(data.get("response") or "{}")
    except Exception:
        return None
    if not isinstance(out.get("points"), list) or not out["points"]:
        return None
    out.setdefault("responders", [])
    return out

_CONVERTER = None


def _tw(text):
    """簡→繁（LLM 常回簡體，例如「合并简列 950 万」）。缺 OpenCC 時原樣。"""
    if not isinstance(text, str) or not text:
        return text or ""
    global _CONVERTER
    if _CONVERTER is None:
        try:
            from opencc import OpenCC
            _CONVERTER = OpenCC("s2twp")
        except Exception:
            _CONVERTER = False
    return _CONVERTER.convert(text) if _CONVERTER else text


def _clean_structure(out):
    """簡→繁、去空殼 responder（模型會回{"role":"主要或輔助","name":""}）。"""
    points = [_tw(str(p)).strip() for p in (out.get("points") or [])]
    points = [p for p in points if p]
    responders = []
    for r in out.get("responders") or []:
        if not isinstance(r, dict):
            continue
        item = {
            "role": _tw(str(r.get("role") or "")).strip() or "主要",
            "name": _tw(str(r.get("name") or "")).strip(),
            "title": _tw(str(r.get("title") or "")).strip(),
            "note": _tw(str(r.get("note") or "")).strip(),
            "points": [p for p in (_tw(str(x)).strip()
                                   for x in (r.get("points") or [])) if p],
        }
        if not (item["name"] or item["title"] or item["points"]):
            continue
        if item["role"] not in ("主要", "輔助"):
            item["role"] = "主要"
        responders.append(item)
    return {"points": points, "responders": responders}


def filter_responders(out, officials=None):
    """受質詢人只能是官員名冊內的人。

    模型實測會把委員、主席甚至「趙偉 立法院院長」編成受質詢人
    （115/12/09 W2：委員誤掛主要 responder）。規則：名字為空、
    名字/職稱含「委員」、或名字不在 officials 名冊 → 丟掉。
    """
    if not out:
        return out
    pool = [o for o in (officials or []) if o]
    keep = []
    for r in out.get("responders") or []:
        name = (r.get("name") or "").strip()
        title = (r.get("title") or "").strip()
        if not name or "委員" in name or "委員" in title:
            continue
        if pool and not any(name in o or o in name for o in pool):
            continue
        keep.append(r)
    out["responders"] = keep
    return out


def structure(text, keywords=None, timeout=180):
    out = llm_structure(text, timeout=timeout)
    if out:
        cleaned = _clean_structure(out)
        if cleaned["points"]:
            cleaned["fallback"] = False
            return cleaned
    return {"points": [excerpt(text, keywords)], "responders": [], "fallback": True}

def render_text(s):
    lines = ["【質詢重點】"] + ["- " + p for p in s.get("points", [])]
    if s.get("responders"):
        lines.append("【受質詢人回應】")
        for r in s["responders"]:
            head = "- %s：%s %s" % (r.get("role", "主要"), r.get("name", ""), r.get("title", ""))
            if r.get("note"):
                head += "（" + r["note"] + "）"
            lines.append(head.rstrip())
            lines += ["  - " + p for p in r.get("points", [])]
    if s.get("fallback"):
        lines.append("（規則式摘錄）")
    return "\n".join(lines)

def render_flex_body(s):
    def title(t):
        return {"type": "text", "text": t, "weight": "bold", "color": "#1a73e8", "size": "md", "margin": "md"}
    def bullet(t, indent=False, bold=False):
        return {"type": "text", "text": ("　- " if indent else "- ") + t, "size": "sm",
                "wrap": True, "weight": "bold" if bold else "regular"}
    contents = [title("【質詢重點】")] + [bullet(p) for p in s.get("points", [])]
    if s.get("responders"):
        contents.append(title("【受質詢人回應】"))
        for r in s["responders"]:
            head = "%s：%s %s" % (r.get("role", "主要"), r.get("name", ""), r.get("title", ""))
            if r.get("note"):
                head += "（" + r["note"] + "）"
            contents.append(bullet(head.rstrip(), bold=True))
            contents += [bullet(p, indent=True) for p in r.get("points", [])]
    if s.get("fallback"):
        contents.append({"type": "text", "text": "（規則式摘錄）", "size": "xs", "color": "#999999"})
    return contents
