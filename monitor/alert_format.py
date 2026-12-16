"""Structured alert excerpt (2026-12-15 format).

即時摘錄順序（2026-12-16 裁決）：Gemini Flash（Google AI Studio
API key，環境變數 GEMINI_API_KEY，本機由 Keychain 注入，不寫死、
不進 git）為首選，只送公開質詢原文；失敗退回本地 Ollama 9B；
再失敗退回規則式摘錄並標 fallback。內部判斷不走雲端。
"""
from __future__ import annotations
import json, os, subprocess, sys, urllib.error, urllib.request
from .extract import excerpt

GEMINI_KEYCHAIN_SERVICE = "gemini-api-key"
_warned_no_key = False


def _clean_key(key: str) -> str:
    """去空白與外層引號/角括號（貼 Keychain 指令時常把 < > 一起存進來）。"""
    k = (key or "").strip()
    while len(k) >= 2 and ((k[0] == "<" and k[-1] == ">")
                           or (k[0] == '"' and k[-1] == '"')
                           or (k[0] == "'" and k[-1] == "'")):
        k = k[1:-1].strip()
    return k


def load_gemini_api_key(service: str = GEMINI_KEYCHAIN_SERVICE) -> str:
    """GEMINI_API_KEY 環境變數優先；沒有就從 macOS Keychain（gemini-api-key）讀。

    Keychain 指令：
      security add-generic-password -s gemini-api-key -a "$USER" -w '<key>'
    """
    key = _clean_key(os.environ.get("GEMINI_API_KEY") or "")
    if key:
        return key
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-w"],
            capture_output=True, text=True, timeout=10, errors="replace")
        if out.returncode == 0:
            return _clean_key(out.stdout or "")
    except (OSError, subprocess.SubprocessError):
        pass
    return ""

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3.5:9b-mlx")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
GEMINI_URL = ("https://generativelanguage.googleapis.com/v1beta/models/"
              "{model}:generateContent")
PROMPT = (
    "你是立法院質詢紀錄摘要員。以下逐字稿含委員質詢與受質詢人回應（ASR原文，可能有同音誤字）。\n"
    "只輸出JSON：{\"points\":[\"質詢重點每點一句3-5點\"],"
    "\"responders\":[{\"role\":\"主要或輔助\",\"name\":\"姓名\",\"title\":\"職稱\","
    "\"note\":\"輔助接手時間與原因，主要留空\",\"points\":[\"回應要點\"]}]}\n"
    "規則：數字一律用阿拉伯數字（年度、重量、金額、百分比、數量、日期），不得國字與阿拉伯數字混用；人名照抄原文，不得補出原文沒有的事實；質詢重點依序事件事實、影響範圍、"
    "委員要求、委員追問，無明確要求不硬湊；主要為首先答詢者，輔助為被點名接手者並註時間與原話；"
    "去贅詞，每點完整一句無斷尾。\n逐字稿：\n"
)

def _log_llm(msg: str) -> None:
    """LLM 來源／失敗原因記錄（stderr；不含金鑰）。"""
    print(f"[LLM] {msg}", file=sys.stderr)


def _http_reason(exc: "urllib.error.HTTPError") -> str:
    """把 HTTPError 轉成單行可讀原因（狀態碼＋Google 錯誤訊息摘要）。"""
    detail = ""
    try:
        raw = exc.read().decode("utf-8", "replace")
        try:
            obj = json.loads(raw)
            err = obj.get("error") or {}
            status = err.get("status") or ""
            message = (err.get("message") or "").splitlines()[0]
            detail = f"{status} {message}".strip()
            # 抓 429 配額細節
            for d in err.get("details") or []:
                for v in d.get("violations") or []:
                    qid = v.get("quotaId") or v.get("quotaMetric")
                    qval = v.get("quotaValue")
                    desc = v.get("description") or ""
                    if qid:
                        detail += f"（{qid} limit={qval} {desc[:80]}）"
        except Exception:
            detail = " ".join(raw.split())[:200]
    except Exception:
        pass
    reason = f"HTTP {exc.code}"
    if detail:
        reason += f" {detail[:260]}"
    return reason.replace("\n", " ")


def gemini_structure(text, timeout=60):
    """Gemini Flash structured excerpt. No key -> None (fall back).

    實測（2026-12-16）：
    - gemini-flash-latest 預設會「思考」→ 單次 42–60 秒甚至 timeout；
      關掉思考（thinkingConfig.thinkingBudget=0）後 2.5–3 秒。
    - 偶發 503（high demand）→ 簡短重試一次；400/401/403（key 無效）不重試。
    失敗原因一律寫 stderr（[LLM] Gemini 失敗：…），不再靜默退回。
    """
    global _warned_no_key
    api_key = load_gemini_api_key()
    if not api_key:
        if not _warned_no_key:
            _warned_no_key = True
            print("[警告] GEMINI_API_KEY 未設定（環境變數與 Keychain "
                  f"{GEMINI_KEYCHAIN_SERVICE} 皆無）→ 即時摘錄退回本機 "
                  "Ollama／規則式。設定方式：security add-generic-password "
                  f"-s {GEMINI_KEYCHAIN_SERVICE} -a \"$USER\" -w '<key>'",
                  file=sys.stderr)
        return None
    payload = json.dumps({
        "contents": [{"parts": [{"text": PROMPT + text[:8000]}]}],
        "generationConfig": {"temperature": 0.2,
                             "responseMimeType": "application/json",
                             "thinkingConfig": {"thinkingBudget": 0}},
    }).encode()
    req = urllib.request.Request(
        GEMINI_URL.format(model=GEMINI_MODEL), data=payload,
        headers={"Content-Type": "application/json",
                 "x-goog-api-key": api_key})
    data = None
    last_reason = ""
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            reason = _http_reason(exc)
            if len(reason) > len(last_reason):
                last_reason = reason
            if exc.code in (400, 401, 403, 429):
                _log_llm(f"Gemini 失敗（不重試）：{last_reason} → 退回 Ollama")
                return None          # key/請求無效或配額用盡，不用重試
            if attempt == 0:
                import time as _t
                _t.sleep(0.8)
                continue
            break
        except Exception as exc:
            reason = f"{type(exc).__name__}: {str(exc)[:160]}"
            if len(reason) > len(last_reason):
                last_reason = reason
            if attempt == 0:
                continue
            break
    if not data:
        _log_llm(f"Gemini 失敗：{last_reason or '無回應'}（model={GEMINI_MODEL}）→ 退回 Ollama")
        return None
    try:
        raw = data["candidates"][0]["content"]["parts"][0]["text"]
        out = json.loads(raw)
    except Exception as exc:
        _log_llm(f"Gemini 回傳格式無效：{type(exc).__name__}: {str(exc)[:120]} → 退回 Ollama")
        return None
    if not isinstance(out.get("points"), list) or not out["points"]:
        _log_llm("Gemini 回傳無 points → 退回 Ollama")
        return None
    out.setdefault("responders", [])
    return out

def llm_structure(text, timeout=180):
    payload = json.dumps({"model": OLLAMA_MODEL, "prompt": PROMPT + text[:8000],
                          "stream": False, "think": False, "format": "json"}).encode()
    req = urllib.request.Request(OLLAMA_URL, data=payload,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        out = json.loads(data.get("response") or "{}")
    except Exception as exc:
        _log_llm(f"Ollama 失敗：{type(exc).__name__}: {str(exc)[:160]}（model={OLLAMA_MODEL}）")
        return None
    if not isinstance(out.get("points"), list) or not out["points"]:
        _log_llm("Ollama 回傳無 points")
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
    for source, fn in (("gemini", gemini_structure),
                       ("ollama", llm_structure)):
        out = fn(text, timeout=timeout)
        if out:
            cleaned = _clean_structure(out)
            if cleaned["points"]:
                cleaned["fallback"] = False
                cleaned["source"] = source
                _log_llm(f"摘錄來源：{source}")
                return cleaned
    _log_llm("摘錄來源：rule（Gemini／Ollama 皆失敗，退回規則式）")
    return {"points": [excerpt(text, keywords)], "responders": [],
            "fallback": True, "source": "rule"}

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
