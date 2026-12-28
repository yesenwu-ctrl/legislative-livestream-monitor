"""Structured alert excerpt (2026-12-15 format).

即時摘錄順序（2026-12-16 裁決）：Gemini Flash（Google AI Studio
API key，環境變數 GEMINI_API_KEY，本機由 Keychain 注入，不寫死、
不進 git）為首選，只送公開質詢原文；失敗退回本地 Ollama 9B；
再失敗退回規則式摘錄並標 fallback。內部判斷不走雲端。
"""
from __future__ import annotations
import json, os, re, subprocess, sys, urllib.error, urllib.request
from .excerpt_config import CONFIG as EXCERPT_CONFIG
from .extract import excerpt
from .smoothing import ensure_sentence_end
from .resources import local_inference_lock

GEMINI_KEYCHAIN_SERVICE = "gemini-api-key"
_warned_no_key = False
_last_gemini_fail = ""
_last_ollama_fail = ""
_POINT_PLACEHOLDER_RE = re.compile(r"[（(]原文要點不足[）)]")
_NO_PRIMARY_RESPONSE = "主要受質詢人未回應"
_OLD_NO_PRIMARY_RESPONSE = "（本輪無主要受質詢人回應句）"
_STRUCTURE_DUMP_RE = re.compile(r"^\s*[\{\[]\s*['\"]role['\"]\s*:")


def _is_structure_dump_point(text) -> bool:
    """LLM 誤把 responder dict 當成一個 point 字串回傳時視為無效回應句。"""
    return bool(_STRUCTURE_DUMP_RE.search(str(text or "")))


def _strip_point_placeholder(text) -> str:
    """移除「（原文要點不足）」佔位字樣；只剩空殼者回空字串。"""
    s = _POINT_PLACEHOLDER_RE.sub("", str(text or "")).strip()
    s = re.sub(r"^[，,；;、\s]+|[，,；;、\s]+$", "", s)
    return s if s and s not in "。！？!?）)" else ""


def _sanitize_point_placeholders(out: dict) -> dict:
    """卡片不得出現「（原文要點不足）」佔位句（含回應與摘要）。"""
    if not out:
        return out
    pts = []
    for p in out.get("points") or []:
        if _is_structure_dump_point(p):
            continue
        t = _strip_point_placeholder(p)
        if t:
            pts.append(t)
    out["points"] = pts
    for r in out.get("responders") or []:
        r["points"] = [t for t in (_strip_point_placeholder(p)
                                   for p in (r.get("points") or [])
                                   if not _is_structure_dump_point(p)) if t]
        if r.get("note"):
            r["note"] = _POINT_PLACEHOLDER_RE.sub("", str(r["note"])).strip()
    if out.get("summary"):
        out["summary"] = _POINT_PLACEHOLDER_RE.sub(
            "", str(out["summary"])).strip()
    return out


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
# 逾時值與依據統一寫在專案根目錄 excerpt-config.yaml（由 excerpt_config 載入，
# 環境變數 MONITOR_GEMINI_TIMEOUT／MONITOR_OLLAMA_TIMEOUT／
# MONITOR_STRUCTURED_BUDGET 可覆寫）：
# 本機實測 qwen3.5:9b-mlx 單次 83.9 秒（load 3.8s + prompt 3267 tokens +
# eval 538 tokens 約 66s），舊 55 秒必定逾時 → 單次 180 秒（約 2.15 倍），
# 逾時重試一次；總預算 420 秒涵蓋 Gemini 45s + 本機 180s x 2。
GEMINI_EXCERPT_TIMEOUT = float(EXCERPT_CONFIG["gemini_timeout_sec"])
GEMINI_EXCERPT_MAX_ATTEMPTS = int(EXCERPT_CONFIG["gemini_max_attempts"])
GEMINI_RETRY_SLEEP_SEC = float(EXCERPT_CONFIG["gemini_retry_sleep_sec"])
LOCAL_EXCERPT_TIMEOUT = float(EXCERPT_CONFIG["local_timeout_sec"])
LOCAL_EXCERPT_MAX_ATTEMPTS = int(EXCERPT_CONFIG["local_max_attempts"])
STRUCTURED_BUDGET = float(EXCERPT_CONFIG["structured_budget_sec"])
PROMPT = (
    "你是立法院質詢紀錄摘要員。以下逐字稿含委員質詢與受質詢人回應（ASR原文，可能有同音誤字）。\n"
    "只輸出JSON：{\"summary\":\"完整摘要2-3句\","
    "\"points\":[\"質詢重點每點一句3-5點\"],"
    "\"responders\":[{\"role\":\"主要或輔助\",\"name\":\"姓名\",\"title\":\"職稱\","
    "\"note\":\"輔助接手時間與原因，主要留空\",\"points\":[\"回應要點\"]}]}\n"
    "規則：數字一律用阿拉伯數字（年度、重量、金額、百分比、數量、日期），不得國字與阿拉伯數字混用；人名照抄原文，不得補出原文沒有的事實；質詢重點依序事件事實、影響範圍、"
    "委員要求、委員追問，無明確要求不硬湊；主要為首先答詢者，輔助為被點名接手者並註時間與原話；"
    "去贅詞，每點完整一句無斷尾；每點與每條回應必須有標點符號（，、。！？），"
    "不得輸出整段無逗號句號的長句或只有句尾句號。"
    "summary 必須讀完整段逐字稿後「濃縮」成 2–3 句連貫完整的摘要，涵蓋委員主要在講什麼、關鍵數字/要求與官員回應；"
    "不得照抄原文某一句片段、不得用「…」中斷、不得寫到一半就停、不得只寫開場白，每句都要有標點。"
    "受質詢人只能是官員名冊內的官員；委員、主席不得列為受質詢人；部長/官員的回答不得寫成委員的質詢重點。"
    "受質詢人的 points 只能寫該官員實際說出的實質回答，不得抄委員的提問句、不得寫「來請說明」「你有說明的也沒說明」這類無內容短句；"
    "若該官員沒有實質回答，points 必須是空陣列；同一句不得同時出現在質詢重點與回應。"
    "質詢重點每點不得超過80字，不得把多段原文用分號串成一點；每點必須是改寫後的完整句並有標點。"
    "responders points 也必須改寫成不超過80字的完整句，不得直接照抄逐字稿原文長段。"
    "質詢重點必含原文所有關鍵數字與日期：品牌數、受影響人數、每日攻擊/入侵次數、金額、期限、公告日；不可省略。"
    "若逐字稿只出現職稱（例如「請副署長說明」），用官員名冊對應姓名與職稱。"
    "responders 只能有一位 role=主要（首先答詢者），其餘皆為輔助；輔助 note 必須用逐字稿行首 [HH:MM:SS] 標出交接時間並引原話，"
    "例如「02:01:06 部長說『請副署長說明』後接手」。"
    "質詢重點 3–5 點，必含原文出現的事件日期（公告日/調查日等）與關鍵數字（品牌數、受影響人數、金額、期限），不得省略。"
    "逐字稿為 ASR 連續段落，同一段可能先委員問、後官員答；回應只能歸給實際說話的官員："
    "家中『部長』說的歸部長、『署長』說的歸署長，不得把署長的話歸給部長，也不得把委員問句或官員回答抄成委員質詢重點。"
    "若委員開場直接請教署長且整段沒有部長發言，主要受質詢人就是該署長；有『請署長／請副署長說明』才列為輔助。"
    "禁止照抄逐字稿口語碎句：凡無標點長串、含『你看喔』『我跟你講』『好那』『夭折』等口語、"
    "或以『是。』『喔。』『對。』『然後。』收尾、語意未完的句子都不得輸出；必須改寫成主詞清楚、有標點、約80字內完整句，"
    "或直接不列該點。同一主題（例如同為72小時義務、同為後量子密碼、同為處罰情節）的回應只留資訊量最高的1點，不得重複。"
    "專有名詞照名冊與原文校正：91APP 不得寫成 9EAPP/9APP；Anthropic、OpenAI、Google、Microsoft 之間要有頓號。"
    "官員名冊：{officials}\n逐字稿：\n"
)

def _log_llm(msg: str) -> None:
    """LLM 來源／失敗原因記錄（stderr；不含金鑰）。"""
    print(f"[LLM] {msg}", file=sys.stderr)


_INTERNAL_LINE_RE = re.compile(
    r"^\s*(?:【[^】]*(?:待核對|不一致|內部|身分|規則式)[^】]*】|"
    r"\[(?:身分|LLM|內部|待核對|規則式))")
_INTERNAL_TAG_RE = re.compile(
    r"【[^】]*(?:待核對|不一致|內部|身分|規則式)[^】]*】")


def public_cloud_text(text) -> str:
    """只保留可送雲端的公開質詢逐字稿；剔除內部判斷/待核對註記。"""
    lines = []
    for line in str(text or "").splitlines():
        if _INTERNAL_LINE_RE.search(line):
            continue
        line = _INTERNAL_TAG_RE.sub("", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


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


def short_fallback_reason(reason: str) -> str:
    """卡片只顯示一行短標記；完整錯誤只放報告／log。"""
    r = str(reason or "").strip()
    if not r:
        return ""
    low = r.lower()
    if "429" in r or "resource_exhausted" in low:
        return "Gemini 429→Ollama"
    if "超時" in r or "timeout" in low or "timed out" in low:
        return "structured 超時→規則式"
    if "gemini" in low and "ollama" in low:
        return "Gemini 失敗→Ollama"
    if "ollama" in low:
        return "Ollama 失敗→規則式"
    if "規則式" in r:
        return "規則式 fallback"
    return (r[:24] + "…") if len(r) > 24 else r


def gemini_structure(text, timeout=None, officials=None, deadline=None):
    """Gemini Flash structured excerpt. No key -> None (fall back).

    實測（2026-12-16）：
    - gemini-flash-latest 預設會「思考」→ 單次 42–60 秒甚至 timeout；
      關掉思考（thinkingConfig.thinkingBudget=0）後 2.5–3 秒。
    - 偶發 503（high demand）→ 簡短重試一次；400/401/403（key 無效）不重試。
    失敗原因一律寫 stderr（[LLM] Gemini 失敗：…），不再靜默退回。
    """
    global _warned_no_key, _last_gemini_fail
    timeout = float(timeout or GEMINI_EXCERPT_TIMEOUT)
    api_key = load_gemini_api_key()
    if not api_key:
        _last_gemini_fail = "GEMINI_API_KEY 未設定（環境變數與 Keychain 皆無）"
        if not _warned_no_key:
            _warned_no_key = True
            print("[警告] GEMINI_API_KEY 未設定（環境變數與 Keychain "
                  f"{GEMINI_KEYCHAIN_SERVICE} 皆無）→ 即時摘錄退回本機 "
                  "Ollama／規則式。設定方式：security add-generic-password "
                  f"-s {GEMINI_KEYCHAIN_SERVICE} -a \"$USER\" -w '<key>'",
                  file=sys.stderr)
        return None
    prompt = PROMPT.replace("{officials}", _format_officials(officials))
    cloud_text = public_cloud_text(text)[:8000]
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt + cloud_text}]}],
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
    for attempt in range(max(1, GEMINI_EXCERPT_MAX_ATTEMPTS)):
        if deadline is not None:
            import time as _t
            remaining = deadline - _t.monotonic()
            if remaining <= 1.0:
                last_reason = "structured 超過時間預算"
                break
            timeout = min(timeout, max(1.0, remaining))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            reason = _http_reason(exc)
            if len(reason) > len(last_reason):
                last_reason = reason
            if exc.code in (400, 401, 403, 429):
                _last_gemini_fail = last_reason
                _log_llm(f"Gemini 失敗（不重試）：{last_reason} → 退回 Ollama")
                return None          # key/請求無效或配額用盡，不用重試
            if attempt + 1 < GEMINI_EXCERPT_MAX_ATTEMPTS:
                import time as _t
                if deadline is None or deadline - _t.monotonic() > 3.0:
                    _t.sleep(GEMINI_RETRY_SLEEP_SEC)
                    continue
            break
        except Exception as exc:
            reason = f"{type(exc).__name__}: {str(exc)[:160]}"
            if len(reason) > len(last_reason):
                last_reason = reason
            if attempt + 1 < GEMINI_EXCERPT_MAX_ATTEMPTS:
                continue
            break
    if not data:
        _last_gemini_fail = last_reason or "無回應"
        _log_llm(f"Gemini 失敗：{last_reason or '無回應'}（model={GEMINI_MODEL}）→ 退回 Ollama")
        return None
    try:
        raw = data["candidates"][0]["content"]["parts"][0]["text"]
        out = json.loads(raw)
    except Exception as exc:
        _last_gemini_fail = f"回傳格式無效：{type(exc).__name__}: {str(exc)[:120]}"
        _log_llm(f"Gemini 回傳格式無效：{type(exc).__name__}: {str(exc)[:120]} → 退回 Ollama")
        return None
    if not isinstance(out.get("points"), list) or not out["points"]:
        _last_gemini_fail = "回傳無 points"
        _log_llm("Gemini 回傳無 points → 退回 Ollama")
        return None
    _last_gemini_fail = ""
    out.setdefault("responders", [])
    return out

def llm_structure(text, timeout=None, officials=None, deadline=None):
    """本機 qwen3.5:9b-mlx 摘錄：串行排隊、逾時拉長並重試一次。"""
    global _last_ollama_fail
    import time as _t
    base_timeout = float(timeout or LOCAL_EXCERPT_TIMEOUT)
    prompt = PROMPT.replace("{officials}", _format_officials(officials))
    payload = json.dumps({"model": OLLAMA_MODEL, "prompt": prompt + text[:8000],
                          "stream": False, "think": False, "format": "json"}).encode()
    req = urllib.request.Request(OLLAMA_URL, data=payload,
                                 headers={"Content-Type": "application/json"})
    out = None
    last_err = ""
    # 與 ASR/OCR 及其他本機摘錄共用同一把鎖：一次只跑一個，避免搶資源。
    with local_inference_lock("ollama_structure"):
        for attempt in range(LOCAL_EXCERPT_MAX_ATTEMPTS):
            attempt_timeout = base_timeout
            if deadline is not None:
                remaining = deadline - _t.monotonic()
                if remaining <= 1.0:
                    last_err = "structured 超過時間預算"
                    break
                attempt_timeout = min(base_timeout, max(1.0, remaining))
            try:
                with urllib.request.urlopen(req, timeout=attempt_timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                out = json.loads(data.get("response") or "{}")
                if isinstance(out.get("points"), list) and out["points"]:
                    last_err = ""
                    break
                last_err = "回傳無 points"
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {str(exc)[:160]}"
                out = None
                low = f"{type(exc).__name__}: {exc}".lower()
                if "timeout" in low or "timed out" in low:
                    # 逾時才明確記錄重試（初次 + 重試一次）
                    if attempt + 1 < LOCAL_EXCERPT_MAX_ATTEMPTS:
                        _log_llm(
                            f"Ollama 逾時（第 {attempt + 1}/"
                            f"{LOCAL_EXCERPT_MAX_ATTEMPTS} 次，"
                            f"timeout={attempt_timeout:.0f}s）→重試一次")
                    else:
                        _log_llm(
                            f"Ollama 逾時（第 {attempt + 1}/"
                            f"{LOCAL_EXCERPT_MAX_ATTEMPTS} 次，"
                            f"timeout={attempt_timeout:.0f}s）→仍逾時")
            if deadline is not None and deadline - _t.monotonic() <= 1.0:
                break
        if not out or not isinstance(out.get("points"), list) or not out["points"]:
            _last_ollama_fail = last_err or "回傳無 points"
            _log_llm(f"Ollama 失敗：{_last_ollama_fail}（model={OLLAMA_MODEL}）")
            return None
    _last_ollama_fail = ""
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


_ZH_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3,
              "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_ZH_UNITS = {"十": 10, "百": 100, "千": 1000}
_ZH_BIG = {"萬": 10000, "萬": 10000, "億": 100000000}


def _zh_num_value(tok: str):
    """把中文數字（一千三百二十九／四百八十萬）轉整數；無法解析回 None。"""
    tok = str(tok or "").strip()
    if not tok or any(c not in _ZH_DIGITS and c not in _ZH_UNITS
                      and c not in "萬億" for c in tok):
        return None
    # 兩位數並列（例「五六」）是概數，不轉，避免改變原意
    if len(tok) >= 2 and all(c in _ZH_DIGITS for c in tok):
        return None
    total, section, number = 0, 0, 0
    for c in tok:
        if c in _ZH_DIGITS:
            number = _ZH_DIGITS[c]
        elif c in _ZH_UNITS:
            section += (number or 1) * _ZH_UNITS[c]
            number = 0
        elif c == "萬":
            section += number
            total += (section or 1) * 10000
            section, number = 0, 0
        elif c == "億":
            section += number
            total += (section or 1) * 100000000
            section, number = 0, 0
    return total + section + number


def normalize_zh_numerals(text):
    """LLM 摘錄若把原文阿拉伯數字改寫成國字，還原成阿拉伯數字以便事實核對。

    只轉有單位／日期／月份／百分比等可判定的中文數字，概數（五六家）不轉。
    """
    s = str(text or "")
    if not s:
        return s

    def repl(m):
        tok = m.group("num")
        val = _zh_num_value(tok)
        return str(val) + (m.group("unit") or "") if val is not None else m.group(0)

    # 日期：十一月四日 → 11月4日（月日用阿拉伯數字）
    def date_repl(m):
        mv = _zh_num_value(m.group("m"))
        dv = _zh_num_value(m.group("d"))
        if mv is None or dv is None:
            return m.group(0)
        return f"{mv}月{dv}{m.group('suf') or ''}"

    s = re.sub(r"(?P<m>[一二三四五六七八九十]{1,3})月"
               r"(?P<d>[一二三四五六七八九十]{1,4})(?P<suf>[日號]?)",
               date_repl, s)
    # 概數（五六家、三四個）→ 約5至6家（保留約數語意，改阿拉伯數字）
    def approx_repl(m):
        a = _ZH_DIGITS.get(m.group("a"))
        b = _ZH_DIGITS.get(m.group("b"))
        if a is None or b is None:
            return m.group(0)
        prefix = "" if "約" in s[max(0, m.start() - 2):m.start()] else "約"
        return f"{prefix}{a}至{b}{m.group('unit')}"
    s = re.sub(r"(?P<a>[二三四五六七八九])(?P<b>[二三四五六七八九])"
               r"(?P<unit>家|個|人|年|次|天|週|周|月|成|筆|件|間|案|品牌|層級|萬|億)",
               approx_repl, s)
    # 單獨月份（十月 → 10月；日期已在上面處理）
    def month_repl(m):
        mv = _zh_num_value(m.group("m"))
        if mv is None:
            return m.group(0)
        return f"{mv}月"
    s = re.sub(r"(?P<m>[一二三四五六七八九十]{1,3})月", month_repl, s)
    # 數字＋單位（含英文百分比與中文量詞；一個/一次維持中文見下方還原）
    s = re.sub(r"(?P<num>[零〇一二兩三四五六七八九十百千]+)"
               r"(?P<unit>萬|億|%|％|元|個|家|人|次|筆|件|間|項|年|天|成|週|周|案|品牌|層級|輛|台)",
               repl, s)
    # 通用量詞「一個／一次」保留中文（不動語意）
    s = s.replace("1個", "一個").replace("1次", "一次")
    s = s.replace("百分之百", "100%")
    # 專有名詞前的中文數字（例：九一 APP → 91 APP）
    def app_repl(m):
        num = m.group("num")
        val = _zh_num_value(num)
        if val is None and num and all(c in _ZH_DIGITS for c in num):
            val = int("".join(str(_ZH_DIGITS[c]) for c in num))
        return (str(val) + m.group("gap") + m.group("word")) \
            if val is not None else m.group(0)
    s = re.sub(r"(?P<num>[零〇一二兩三四五六七八九十百千萬億]+)"
               r"(?P<gap>\s*)(?P<word>APP|app|電子商務)", app_repl, s)
    return s


def _clean_structure(out):
    """簡→繁、去空殼 responder（模型會回{"role":"主要或輔助","name":""}）。"""
    points = [normalize_zh_numerals(_tw(str(p)).strip())
              for p in (out.get("points") or [])]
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
            "points": [p for p in (normalize_zh_numerals(_tw(str(x)).strip())
                                   for x in (r.get("points") or [])) if p],
        }
        if not (item["name"] or item["title"] or item["points"]):
            continue
        if item["role"] not in ("主要", "輔助"):
            item["role"] = "主要"
        responders.append(item)
    summary = normalize_zh_numerals(_tw(str(out.get("summary") or "")).strip())
    return {"summary": summary, "points": points, "responders": responders}


def _format_officials(officials=None, roster=None):
    """官員名冊文字（給 LLM 對職稱→姓名，或用於規則式）。"""
    if isinstance(officials, str) and roster is None:
        return officials or "（未提供）"
    recs = []
    if roster is not None:
        for ministry, title, name in getattr(roster, "official_roles", []) or []:
            if name:
                recs.append(f"{ministry}{title} {name}（{title}）")
    if not recs:
        vals = officials if isinstance(officials, (list, tuple, set)) else (
            [officials] if officials else [])
        for o in vals:
            if o:
                recs.append(str(o))
    return "、".join(dict.fromkeys(recs)) or "（未提供）"


def _official_records(officials=None, roster=None):
    """回傳 [{name,title,ministry,display}]，來源優先 roster.official_roles。"""
    out = []
    if roster is not None:
        for ministry, title, name in getattr(roster, "official_roles", []) or []:
            if name:
                out.append({"name": str(name), "title": str(title),
                            "ministry": str(ministry),
                            "display": f"{name} {title}".strip()})
    if out:
        return out
    pool = [str(o).strip() for o in (officials or []) if str(o).strip()]
    for o in pool:
        parts = o.split()
        name = parts[0] if parts else o
        title = " ".join(parts[1:]) if len(parts) > 1 else ""
        if not title and roster is not None:
            # officials 可能只有姓名，從 official_roles 找職稱
            for ministry, rtitle, rname in getattr(roster, "official_roles", []) or []:
                if rname == name:
                    title = rtitle
                    break
        out.append({"name": name, "title": title, "ministry": "",
                    "display": o})
    return out


_HANDOVER_RE = re.compile(
    r"(?:請|有請|麻煩|邀請|是不是請|責成)[^。；！？\n]{0,28}?"
    r"(?P<title>副部長|部長|政務次長|常務次長|次長|副署長|署長|副司長|司長|"
    r"副局長|局長|副主任委員|主任委員|副主委|主委|主任秘書|主秘|組長|主任)")
_TS_RE = re.compile(r"\[(\d{1,2}:\d{2}(?::\d{2})?)\]")

# 規則式回應句抽取（017）：逐字稿無標點時仍要能從官員回答抓到一句，
# 避免摘錄逾時退回規則式後主要回應變成假空「主要受質詢人未回應」。
_RESPONSE_STRONG_CUE_RE = re.compile(
    r"(?:跟委員報告|報告委員|"
    r"謝謝委員(?:的)?(?:提醒|指教|關心|質詢|建議|支持)?|委員指教|"
    r"本署|本部|本局|本會|我想跟委員|我來跟委員|向委員報告)")
_RESPONSE_MED_CUE_RE = re.compile(
    r"(?:我們會|我們已經|我們目前|我們希望|我們要求|我們都有|我們可以|"
    r"我們請|我請|事實上|的確(?:如此)?|如同我剛才講|我剛才講|沒問題|"
    r"OK[，,\s]?我們|是[，,\s]?(?:如同|我們|這個|沒錯)|"
    r"對[，,\s]?(?:我們|這個)|我們現在)")
_RESPONSE_STOP_RE = re.compile(
    r"(?:\[[0-9:]{4,8}\]|\n|請問|請教|本席|"
    r"委員(?:指出|要求|質疑|追問|關切)|好不好|可以嗎|對不對|有沒有|"
    r"是不是|為什麼|多少|我想要|我想請)")
_RESPONSE_BAD_START_RE = re.compile(
    r"^(?:請問|請教|本席|委員|我想要|我想問)")
_RESPONSE_THANKS_ONLY_RE = re.compile(
    r"^(?:謝謝委員(?:的)?(?:提醒|指教|關心)?|感謝委員|委員指教|沒問題|好)"
    r"[，,、\s]*(?:好)?[。.]?$")


def _response_candidates(text, cue_re):
    out = []
    for m in cue_re.finditer(text or ""):
        start = m.start()
        tail = text[start:start + 180]
        end = len(tail)
        for sm in _RESPONSE_STOP_RE.finditer(tail[12:]):
            pos = 12 + sm.start()
            if pos >= 14:
                end = pos
                break
        cand = tail[:end].strip(" ，,、；;。")
        cand = re.sub(r"^\[[0-9:]+\]\s*", "", cand)
        # 規則式回應句也走卡片守門：長度壓在 68 字內、空白轉標點，
        # 避免被「無標點長串／原文照抄長段」擋掉而變成假空。
        if len(cand) > 68:
            cut = max(cand.rfind("，", 0, 68),
                      cand.rfind(" ", 0, 68),
                      cand.rfind("、", 0, 68))
            cand = cand[:cut] if cut > 24 else cand[:68]
        cand = re.sub(r"\s+", "，", cand)
        cand = re.sub(r"，{2,}", "，", cand).strip("，,、；; ")
        # ASR 長句無標點：在常見話語轉折前補逗號，必要時每 26 字斷句，
        # 讓規則回應句通過卡片守門（不整段照抄無標點）。
        cand = re.sub(
            r"(?<=[\u4e00-\u9fff])(?=(?:但是|不過|因為|所以|然後|而且|"
            r"包括|就是|我們|第一個|第二個|如果|另外))", "，", cand)
        if len(cand) >= 40 and not re.search(r"[，,、；;：:]", cand):
            cand = "，".join(cand[i:i + 26]
                             for i in range(0, len(cand), 26))
        cand = re.sub(r"，{2,}", "，", cand).strip("，,、；; ")
        cand = re.sub(
            r"，(?:然後|就是|包括|因為|所以|但是|而且|以及|跟|和|與|對|"
            r"這個|那個|部分|方面)$", "", cand)
        if re.search(r"，[^，]{0,8}(?:是|喔|哦|啦|耶|對|好|然後|就是)$",
                     cand):
            cand = cand[:cand.rfind("，")].rstrip("，,、；; ")
        if len(cand) > 68:
            cut = max(cand.rfind("，", 0, 68), cand.rfind("、", 0, 68))
            cand = cand[:cut] if cut > 24 else cand[:68]
            cand = cand.rstrip("，,、；; ")
        if len(cand) < 14 or _RESPONSE_BAD_START_RE.search(cand):
            continue
        if _RESPONSE_THANKS_ONLY_RE.match(cand):
            continue
        out.append((start, cand))
    return out


def rule_response_sentences(text, max_points=2, focus_keywords=None):
    """從逐字稿抓官員「回應句」（純規則、原句不改寫）。抓不到回空 list。"""
    t = str(text or "")
    if not t.strip():
        return []
    kws = [str(k) for k in (focus_keywords or []) if str(k).strip()]
    strong = _response_candidates(t, _RESPONSE_STRONG_CUE_RE)
    pool = strong or _response_candidates(t, _RESPONSE_MED_CUE_RE)
    if kws and pool:
        kw_pool = [x for x in pool if any(k in x[1] for k in kws)]
        if kw_pool:
            pool = kw_pool
    scored = []
    for pos, cand in pool:
        score = 4.0 if _RESPONSE_STRONG_CUE_RE.match(cand) else 2.0
        score += 2.0 * sum(1 for k in kws if k in cand)
        score += 1.0 if re.search(r"\d", cand) else 0.0
        score += 1.0 if len(cand) >= 24 else 0.0
        score += 0.5 if len(cand) <= 100 else 0.0
        if re.search(r"我們|本署|本部|本局|本會", cand):
            score += 1.0
        scored.append((score, pos, cand))
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = []
    for _score, pos, cand in scored:
        key = re.sub(r"\W", "", cand)
        if any(key in re.sub(r"\W", "", p)
               or re.sub(r"\W", "", p) in key for _, p in picked):
            continue
        if any(abs(pos - ppos) < 20 for ppos, _ in picked):
            continue
        picked.append((pos, cand))
        if len(picked) >= max_points:
            break
    return [ensure_sentence_end(_fit_point_len(c))
            for _, c in sorted(picked)]


def _rule_responder_items(text, officials=None, questioner="", roster=None,
                          primary_official="", focus_keywords=None):
    t = text or ""
    recs = _official_records(officials, roster)
    forbidden = {str(questioner).strip()} if questioner else set()
    cookie = {"委員", "主席"}
    for x in list(getattr(roster, "committee_members", []) or []) + \
            list(getattr(roster, "all_members", []) or []):
        if x:
            forbidden.add(str(x))
    # 依出現順序找官員全名（僅名冊內官員）
    mentions = []
    for rec in recs:
        name = rec["name"]
        if not name or name in forbidden or any(c in name for c in cookie):
            continue
        idx = t.find(name)
        if idx >= 0:
            mentions.append((idx, rec))
    # 交接語（請副署長說明…）→ 對應官職名冊 -> 輔助
    handover = None
    hm = None
    _handover_candidates = []
    for _m in _HANDOVER_RE.finditer(t):
        title = _m.group("title")
        # 職稱越長越精確（副署長 > 署長；副部長 > 部長）
        cands = [r for r in recs if r["title"] == title]
        if not cands:
            cands = [r for r in recs if r["title"].endswith(title)
                     or title.endswith(r["title"])]
        # 同名職稱多人（例：署長）→ 用交接語前文出現的部會名消歧
        if len(cands) > 1:
            window = t[max(0, _m.start() - 30):_m.end() + 8]
            by_ministry = [r for r in cands
                           if r.get("ministry")
                           and (r["ministry"] in window
                                or any(alias in window for alias in (
                                    "數產署" if r["ministry"] == "數位產業署" else
                                    "數發部" if r["ministry"] == "數位發展部" else
                                    "資安署" if r["ministry"] == "資通安全署" else
                                    "__none__",)))]
            if by_ministry:
                cands = by_ministry
        if not cands and title in ("部長",) and primary_official:
            cands = [r for r in recs if r["name"] in primary_official]
        cands = [r for r in cands
                 if not (r.get("ministry") and r["ministry"] in
                         ("數位發展部", "數位產業署", "資通安全署")) or
                 not any(r["ministry"] in forbidden
                         for _ in [0])]
        if cands:
            rec = cands[0]
            if rec["name"] not in forbidden and "委員" not in rec["name"]:
                # 抓交接語前的最近時間戳
                pre = t[:_m.start()]
                tss = _TS_RE.findall(pre)
                ts = tss[-1] if tss else ""
                cue = _m.group(0)
                # 擷取較短原話
                short = ""
                for pat in (r"請[^。；！？，,]{0,16}?(?:副部長|副署長|副司長|副局長|副主委|主任秘書|主秘|次長|部長|署長|司長|局長|組長)[^。；！？，,]{0,8}?(?:說明|回答|報告|補充|答覆)?",
                            ):
                    mm = re.search(pat, cue)
                    if mm:
                        short = mm.group(0)
                reason = f"原文「{short or cue}」後接手（規則式）"
                note = (f"{ts} " if ts else "") + reason
                _handover_candidates.append((rec, note, _m.start()))
    out = []
    # 主要：primary_official（僅當本輪文本確實出現其姓名或職稱）/
    # 第一位被點到的官員 / 交接語官員 / 名冊部長
    main = None
    if primary_official:
        po = str(primary_official).strip()
        for rec in recs:
            if rec["name"] and rec["name"] in po:
                if rec["name"] in forbidden:
                    continue
                title = rec.get("title") or ""
                opening = t[:180]
                # 委員開場直接請教其他官員（例：「署長好，我想向您請教」）
                # 且全段未出現主要官員姓名/職稱 → 主要受質詢人改該官員
                direct_other = any(
                    other["title"] and other["title"] != title and (
                        f"{other['title']}好" in opening
                        or f"請教{other['title']}" in opening
                        or f"向{other['title']}" in opening
                        or f"向您請教" in opening and other["title"] in opening)
                    for other in recs)
                if rec["name"] in t or (title and title in t) \
                        or not direct_other:
                    main = rec
                break
    if main is None and mentions:
        main = sorted(mentions, key=lambda x: x[0])[0][1]
    if main is None and _handover_candidates:
        main = _handover_candidates[0][0]
    if main is None:
        for rec in recs:
            if rec["title"] in ("部長", "主任委員", "主委", "署長") and rec["name"] not in forbidden:
                main = rec
                break
    if main is not None:
        # 主要官員的回應句（純規則）：先抓官員回答線索，無標點長段也可用。
        pts = [p for p in rule_response_sentences(
                   t, max_points=2, focus_keywords=focus_keywords)
               if "請副署長" not in p and "請署長" not in p]
        out.append({"role": "主要", "name": main["name"],
                    "title": main["title"], "note": "", "points": pts})
    if _handover_candidates:
        # 優先挑非主要的官員（輔助接手）；同一職稱只留第一個
        chosen = None
        for item in _handover_candidates:
            if main is None or item[0]["name"] != main["name"]:
                chosen = item
                break
        if chosen is None and main is not None and any(
                item[0]["name"] != main["name"] for item in _handover_candidates):
            chosen = next(item for item in _handover_candidates
                          if item[0]["name"] != main["name"])
        chosen = chosen or _handover_candidates[0]
        rec, note, hm_start = chosen
        if main is None or rec["name"] != main["name"]:
            pts = []
            sents = [x.strip() for x in re.split(r"[。！？!?\n]+", t) if x.strip()]
            # 交接語之後的第一句回應
            after = t[hm_start:]
            for sent in re.split(r"[。！？!?\n]+", after):
                s2 = sent.strip()
                if re.search(r"本席|請問|請教|有沒有|是不是|為什麼|多少|嗎", s2):
                    continue
                if len(s2) >= 12 and ("說明" in s2 or "委員" in s2 or
                                      "我們" in s2 or "已經" in s2 or
                                      "檢測" in s2 or "報告" in s2):
                    pts.append(ensure_sentence_end(s2[:100]))
                    if len(pts) >= 2:
                        break
            if not pts:
                pts = rule_response_sentences(
                    after, max_points=2, focus_keywords=focus_keywords)
            out.append({"role": "輔助", "name": rec["name"],
                        "title": rec["title"], "note": note, "points": pts})
    return out


def rule_responders(text, officials=None, questioner="", roster=None,
                    primary_official="", focus_keywords=None):
    """規則式主要／輔助受質詢人：名冊官員姓名＋交接語對照職稱。"""
    return _rule_responder_items(text, officials, questioner, roster,
                                 primary_official,
                                 focus_keywords=focus_keywords)


def _official_names(officials=None, roster=None):
    names = set()
    for rec in _official_records(officials, roster):
        if rec["name"]:
            names.add(rec["name"])
    if not names:
        for o in officials or []:
            if o:
                names.add(str(o).split()[0])
    return names


def _looks_official_speech(point, official_names, questioner="", chair=""):
    """判斷一句是否其實是官員回答（不得列在委員質詢重點）。"""
    t = str(point or "").strip()
    if not t:
        return False
    # 第一人稱官員用語
    if re.search(r"跟委員報告|報告委員|謝謝委員(?:的)?指教|本署|本部|本局|本會|我們會|我們已經", t):
        if not re.search(r"要求|請問|質詢|委員指出|委員關切|委員質疑|委員要求", t):
            return True
    # 直接以官員姓名/職稱開頭陳述
    for nm in official_names:
        if nm and nm in t and re.search(nm + r".{0,8}(表示|說|指出|回應|說明|報告|強調|承諾)", t):
            return True
    if re.match(r"^(?:主要|輔助)?[：:]?(?:部長|署長|副署長|次長|司長|局長|主任委員|主委)[^，。]{0,6}(表示|說|指出|回應|說明|報告|強調)", t):
        return True
    if questioner and questioner in t and re.search(r"表示|說|指出|回應", t):
        return False
    return False


def filter_responders(out, officials=None, questioner="", committee_members=None,
                      chair="", roster=None):
    """受質詢人只能是名冊官員，且不得角色反轉。

    - 名字為空、含委員/主席、等於質詢委員/主席/委員會成員、或不在名冊 → 丟。
    - 部長回答被寫成委員質詢重點 → 從 points 移除（有對應官員則併入其回應）。
    """
    if not out:
        return out
    recs = _official_records(officials, roster)
    pool = [str(o) for o in (officials or []) if o]
    pool += [r["name"] for r in recs if r["name"]]
    pool += [r["display"] for r in recs if r["display"]]
    official_names = _official_names(officials, roster)
    forbidden = {str(x) for x in (committee_members or []) if x}
    forbidden |= {str(x) for x in (questioner, chair) if x}
    keep = []
    for r in out.get("responders") or []:
        name = (r.get("name") or "").strip()
        title = (r.get("title") or "").strip()
        if not name or "委員" in name or "委員" in title or "主席" in name:
            continue
        if name in forbidden:
            continue
        if pool and not any(name in o or o in name for o in pool):
            continue
        pts = []
        for pt in r.get("points") or []:
            t = str(pt)
            if any(x and x in t for x in (questioner, chair)):
                continue
            if "本席" in t or "委員質詢" in t:
                continue
            pts.append(t)
        if not pts and r.get("note"):
            pts = [r["note"]]
        r["points"] = pts
        keep.append(r)
    # 去除重複同人
    uniq, seen = [], set()
    for r in keep:
        key = (r.get("name", ""), r.get("role", ""))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(r)
    out["responders"] = uniq
    # 角色反轉護欄：頂層 points 內的官員回答移除
    pts = []
    moved = []
    for p in out.get("points") or []:
        if _looks_official_speech(p, official_names, questioner, chair):
            moved.append(p)
        else:
            pts.append(p)
    out["points"] = pts
    if moved:
        if out["responders"]:
            out["responders"][0].setdefault("points", [])
            out["responders"][0]["points"] += moved[:2]
        else:
            out["role_flags"] = ["official_answer_moved"]
    return out


_FRAGMENT_COLLOQUIAL_RE = re.compile(
    r"(?:你看喔|你看|我跟你講|夭壽|什麼的|這樣子|對啊|好那|那這個|"
    r"來請說明|你有說明的也沒說明|大部分的人都很聰明|夭壽喔|"
    r"就說|然後呢|是不是喔|對不對|據各自法|各自法的規定)")
_FRAGMENT_DANGLING_RE = re.compile(
    r"(?:[，,、\s](?:是|喔|哦|啦|耶|對|好|然後|就是)|"
    r"^(?:是|喔|哦|啦|耶|對|好|然後|就是))[。.!?]?$")
_FRAGMENT_TRAILING_CONJ_RE = re.compile(
    r"(?:，|,|、)?(?:然後|就是|包括|因為|所以|但是|而且|以及|跟|和|與|對|"
    r"這個|那個|部分|方面)[。.!?]?$")
_FRAGMENT_LEAD_RE = re.compile(
    r"^(?:好那|那|然後|所以說|欸|喂|OK|ok)(?:[，,、\s]|(?=[^\s]))")
_FRAGMENT_DANGLING_VERB_RE = re.compile(
    r"(?:我也|我們也|委員也|部長也|要求|爭取|說明|指出|表示)[。.!?]?$")


def fragment_reasons(point, source=""):
    """回傳該點不可出卡的原因（空 list 代表通過）。"""
    t = _strip_time_prefix(str(point or ""))
    if not t:
        return ["空白"]
    if "（原文要點不足）" in t:
        return ["佔位句"]
    if "（本輪無" in t or _NO_PRIMARY_RESPONSE in t:
        return []
    reasons = []
    if len(t) < 4:
        reasons.append("過短")
    core = t.rstrip("。！？!?.")
    if len(t) >= 40 and not re.search(r"[，,、；;：:。！？!?]", core):
        reasons.append("無標點長串")
    if _FRAGMENT_COLLOQUIAL_RE.search(t):
        reasons.append("口語碎句")
    if _FRAGMENT_DANGLING_RE.search(t):
        reasons.append("截斷收尾")
    if _FRAGMENT_TRAILING_CONJ_RE.search(t):
        reasons.append("語意未完")
    if len(t) <= 30 and _FRAGMENT_LEAD_RE.search(t):
        reasons.append("口語開頭短句")
    if len(t) <= 25 and _FRAGMENT_DANGLING_VERB_RE.search(t):
        reasons.append("語意未完（動詞收尾）")
    if source:
        q, src = _raw_norm(t), _raw_norm(source)
        if len(q) >= 22 and q in src and (
                not re.search(r"[，,、；;。！？!?]", core)
                or _FRAGMENT_COLLOQUIAL_RE.search(t)
                or len(t) > 70):
            reasons.append("原文照抄長段")
    return reasons


def gate_point_list(points, source="", label="point"):
    """出卡守門：移除碎句/無標點長串/截斷句，回傳 (保留清單, 攔截明細)。"""
    kept, blocked = [], []
    for p in points or []:
        t = str(p or "").strip()
        if not t:
            continue
        rs = fragment_reasons(t, source)
        if rs:
            blocked.append({"text": t, "reasons": rs, "where": label})
            continue
        kept.append(t)
    return kept, blocked


def _bigrams(text):
    t = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", str(text or ""))
    if len(t) < 2:
        return {t} if t else set()
    return {t[i:i + 2] for i in range(len(t) - 1)}


def semantic_similarity(a, b):
    """兩句語意重複度（字二元組重疊＋共同數字/專詞）。"""
    A, B = _bigrams(a), _bigrams(b)
    if not A or not B:
        return 0.0
    inter = len(A & B)
    overlap = inter / max(1, min(len(A), len(B)))
    jacc = inter / max(1, len(A | B))
    # 共同數字（72、1500、480）或專詞（後量子、處罰、密碼）加權
    da = set(re.findall(r"\d+(?:\.\d+)?", str(a or "")))
    db = set(re.findall(r"\d+(?:\.\d+)?", str(b or "")))
    bonus = 0.0
    sa, sb = str(a or ""), str(b or "")
    if da and db and (da & db):
        bonus += 0.16
    for term in ("後量子", "量子", "72小時", "處罰", "情節", "求償", "通報",
                 "漏洞", "最小化", "資安", "人才", "預算", "補助", "展會",
                 "合約", "風險", "調查", "外洩", "駭客", "平台", "平臺",
                 "定型化", "第三方", "支付", "監控", "掃描", "研議"):
        if term in sa and term in sb:
            bonus += 0.06
    # 明確同主題加權（118 規範、後量子密碼、處罰情節）
    if "72" in sa and "72" in sb:
        bonus += 0.25
    if "後量子" in sa and "後量子" in sb:
        bonus += 0.25
    if sum(1 for w in ("處罰", "情節", "疏失", "蓄意", "漏洞") if w in sa and w in sb) >= 2:
        bonus += 0.25
    return min(1.0, 0.65 * overlap + 0.35 * jacc + bonus)


def _info_score(p):
    t = str(p or "")
    digits = len(re.findall(r"\d", t))
    kws = sum(1 for w in ("要求", "表示", "說明", "指出", "強調", "應", "須",
                          "期限", "金額", "人數", "法律", "契約", "預算") if w in t)
    return digits * 4 + kws * 1.5 + min(len(t), 88) * 0.08


def dedupe_semantic_points(points, threshold=0.50):
    """同主題語意去重，保留資訊量最高一點；回傳 (保留清單, 去重明細)。"""
    pts = [str(p).strip() for p in (points or []) if str(p).strip()]
    if len(pts) <= 1:
        return pts, []
    scored = sorted(enumerate(pts), key=lambda x: (-_info_score(x[1]), x[0]))
    kept_idx = []
    dropped = []
    for idx, p in scored:
        dup = None
        for kidx in kept_idx:
            if semantic_similarity(p, pts[kidx]) >= threshold:
                dup = kidx
                break
        if dup is not None:
            dropped.append({"dropped": p, "kept": pts[dup],
                            "similarity": round(semantic_similarity(p, pts[dup]), 3)})
        else:
            kept_idx.append(idx)
    kept_idx.sort()
    return [pts[i] for i in kept_idx], dropped


def _overlap_ratio(a, b):
    import difflib
    a = re.sub(r"\W", "", str(a or ""))
    b = re.sub(r"\W", "", str(b or ""))
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _raw_norm(t):
    return re.sub(r"[\W_]+", "", re.sub(r"\[[0-9:]+\]", "", str(t or "")))


def _is_verbatim_raw(point, source):
    q = _raw_norm(point)
    src = _raw_norm(source)
    if len(q) < 24 or not src:
        return False
    return q in src


def _append_missing_key_facts(out, source, max_points=5):
    """LLM 改寫漏掉關鍵數字/日期時，只補單一含該數字的原文短句（不串多段）。"""
    pts = [str(x).strip() for x in out.get("points") or [] if str(x).strip()]
    rendered = _raw_norm(" ".join(pts) + " " + " ".join(
        " ".join(str(q) for q in (r.get("points") or []))
        for r in (out.get("responders") or [])) + " " + str(out.get("summary") or ""))
    src = str(source or "")
    missing = []
    for tok in _FACT_TOKEN_RE.findall(src):
        t = re.sub(r"\s+", "", tok)
        key = _raw_norm(t)
        digits = re.sub(r"[^0-9]", "", t)
        high_value = bool(re.search(r"萬|億|%|％|元|月|筆|件", t)) or len(digits) >= 3
        if not high_value or len(key) < 2 or key in rendered or t in missing:
            continue
        missing.append(t)
    for tok in missing:
        # 找含該 token 的單一逐字稿行
        line = next((ln for ln in re.split(r"[\n]", src)
                     if re.sub(r"\s+", "", tok) in re.sub(r"\s+", "", ln)), "")
        if not line:
            continue
        line = re.sub(r"\[[0-9:]+\]", "", line)
        num = re.sub(r"[^0-9]", "", tok)[:6]
        m = re.search(re.escape(num), line) if num else None
        idx = m.start() if m else line.find(tok[:3])
        if idx < 0:
            continue
        # 取數字前後單一短句，不跨行、不串多段
        pre = line[:idx]
        cut = max(pre.rfind(x) for x in "，,。！？!?、；;")
        stem = pre[cut+1:] if cut >= 0 else pre[-24:]
        post = line[idx:]
        mend = min([x for x in [len(post)] + [post.find(c) for c in "，,。！？!?、；;" if post.find(c) > 0]])
        tail = post[:mend]
        piece = (stem + tail).strip()
        piece = normalize_zh_numerals(piece)
        piece = _fit_point_len(piece, 80)
        if len(piece) < 6 or any(_overlap_ratio(piece, p) >= 0.7 for p in pts):
            continue
        # 已滿 5 點時替換最後一點（避免灌水超過 5 點）
        if len(pts) >= max_points:
            pts[-1] = piece
        else:
            pts.append(piece)
        rendered = _raw_norm(" ".join(pts))
    out["points"] = pts
    return out


def clean_response_points(out, questioner="", chair="", source="",
                          primary_official="", focus_keywords=None):
    """受質詢人回應句歸屬護欄：去委員問句／空話／重複／跨機關段落。"""
    if not out:
        return out
    member_pts = [str(x) for x in (out.get("points") or []) if str(x).strip()]
    is_rule = bool(out.get("fallback")) or out.get("source") == "rule"
    kws = [str(k) for k in (focus_keywords or []) if str(k).strip()]
    eng_terms = ("工程會", "公共工程", "採購法", "流標", "三家", "隧道",
                 "發包", "主委")
    allow_eng = any(any(t in k for t in eng_terms) for k in kws)
    def keep_point(p, is_response=False):
        t = re.sub(r"\s+", " ", _strip_time_prefix(str(p or ""))).strip()
        if len(t) < 4 or _is_structure_dump_point(t):
            return False
        if re.fullmatch(r"[（(]?本輪無[^）)]*[）)]?", t):
            return True
        if "（本輪無" in t or _NO_PRIMARY_RESPONSE in t:
            return True
        # 委員問句／空話不得當官員回應
        if is_response:
            if re.search(r"請問|請教|本席|有沒有|是不是|為什麼|多少|嗎[？?。]?$|？", t):
                return False
            if re.search(r"^(?:來|好[，,]?)?請說明|你有說明|請部長|請署長|"
                         r"委員(?:指出|要求|質疑|追問|關切)", t):
                return False
            if re.search(r"^(?:委員|主席)", t) and not re.search(
                    r"^(?:委員|主席)報告", t):
                return False
        # 與質詢重點重疊（原文句子被抄成回應）
        if is_response and not is_rule:
            for mp in member_pts:
                if _overlap_ratio(t, mp) >= 0.55:
                    return False
            for ch in (questioner, chair):
                if ch and re.search(re.escape(ch) + r"(?:指出|要求|質疑|說|問|表示)", t):
                    return False
        # 混議題輪次：焦點不含工程會時，排除工程會段落
        if (not allow_eng) and any(x in t for x in eng_terms):
            return False
        # LLM 改寫路徑不得保留逐字稿原文碎句長段（規則式對照不在此限）
        if not is_rule:
            fr = fragment_reasons(t, source)
            if fr:
                return False
        return True
    out["points"] = [p for p in out.get("points") or []
                     if keep_point(p, False)]
    seen = set()
    cleaned_resp = []
    for r in out.get("responders") or []:
        pts = []
        for p in r.get("points") or []:
            t = str(p).strip()
            if not keep_point(t, True):
                continue
            key = re.sub(r"\W", "", t)
            if not key or key in seen:
                continue
            # 與其他受質詢人重複者移除
            if any(_overlap_ratio(t, x) >= 0.6 for x in seen):
                continue
            seen.add(key)
            pts.append(_fit_point_len(t))
        r["points"] = [p for p in pts if p]
        cleaned_resp.append(r)
    # 同名受質詢人合併（避免主要／輔助同一人重複，點數併入主要）
    merged = []
    by_name = {}
    for r in cleaned_resp:
        nm = r.get("name", "")
        if nm and nm in by_name:
            base = by_name[nm]
            if r.get("role") == "主要":
                base["role"] = "主要"
                base["note"] = ""
            base["points"] = list(dict.fromkeys(
                list(base.get("points") or []) + list(r.get("points") or [])))
            continue
        if nm:
            by_name[nm] = r
        merged.append(r)
    cleaned_resp = merged
    # 主詞／歸屬人一致性：非部長點卻以「部長」開頭 → 改主詞或移回部長
    main_title = next((r.get("title", "") for r in cleaned_resp
                       if r.get("role") == "主要"), "")
    for r in cleaned_resp:
        title = r.get("title", "")
        fixed = []
        for p in r.get("points") or []:
            t = str(p)
            m = re.match(r"^(部長|署長|副署長|司長|局長|主委|主任委員)(?=[^，。]{0,12}(?:說明|表示|指出|強調|回應|說|認為|承諾))", t)
            if m and m.group(1) not in title and m.group(1) != title:
                subj = m.group(1)
                tgt = next((x for x in cleaned_resp
                            if subj in x.get("title", "") and x is not r), None)
                if tgt is not None and subj in tgt.get("title", ""):
                    tgt.setdefault("points", []).append(
                        re.sub(r"^" + re.escape(subj), subj, t, count=1))
                    continue
                t = re.sub(r"^" + re.escape(subj), title or subj, t, count=1)
            fixed.append(t)
        r["points"] = fixed
    # 回應點語意去重（同主題只留資訊量最高一點）
    dedup_log = list(out.get("dedup_log") or [])
    for r in cleaned_resp:
        if not r.get("points"):
            continue
        before = list(r.get("points") or [])
        kept, dropped = dedupe_semantic_points(before)
        if dropped:
            r["points"] = kept
            dedup_log.append({
                "responder": r.get("name", ""),
                "role": r.get("role", ""),
                "before": len(before), "after": len(kept),
                "dropped": dropped})
    if dedup_log:
        out["dedup_log"] = dedup_log
    # 主要無回應句須明寫「主要受質詢人未回應」，不得留空；
    # 有輔助回應者時一併保留標示，輔助無實質內容且無註記才移除。
    final = []
    has_main = False
    for r in cleaned_resp:
        if r.get("role") == "主要":
            has_main = True
            r["points"] = [p for p in (r.get("points") or [])
                           if p not in (_NO_PRIMARY_RESPONSE,
                                        _OLD_NO_PRIMARY_RESPONSE)]
            if not r.get("points"):
                r["points"] = [_NO_PRIMARY_RESPONSE]
            final.append(r)
        else:
            if r.get("points") or r.get("note") or is_rule:
                final.append(r)
    if not has_main and final:
        final[0]["role"] = "主要"
        final[0]["note"] = ""
        final[0]["points"] = [p for p in (final[0].get("points") or [])
                              if p not in (_NO_PRIMARY_RESPONSE,
                                           _OLD_NO_PRIMARY_RESPONSE)]
        if not final[0].get("points"):
            final[0]["points"] = [_NO_PRIMARY_RESPONSE]
    out["responders"] = final
    return out


def guard_role_reversal(out, text, officials=None, roster=None,
                        questioner="", chair="", primary_official="",
                        focus_keywords=None):
    """完整角色反轉護欄＋主輔助必產出（LLM／規則式皆走此處）。"""
    if not out:
        out = {"points": [], "responders": []}
    committee = []
    if roster is not None:
        committee = list(getattr(roster, "committee_members", []) or [])
        if not committee:
            committee = list(getattr(roster, "all_members", []) or [])
    filter_responders(out, officials, questioner=questioner,
                      committee_members=committee, chair=chair, roster=roster)
    rule = rule_responders(text, officials, questioner, roster=roster,
                           primary_official=primary_official,
                           focus_keywords=focus_keywords)
    # 排除 LLM 憑名冊硬湊、原文與規則式都沒出現的官員（例：91APP 誤列經濟部長）
    rule_names = {r.get("name") for r in rule if r.get("name")}
    if primary_official:
        for rec in _official_records(officials, roster):
            if rec["name"] and rec["name"] in str(primary_official):
                rule_names.add(rec["name"])
    if out.get("responders"):
        out["responders"] = [
            r for r in out["responders"]
            if (r.get("name") in rule_names
                or (r.get("name") and r.get("name") in str(text or "")))
        ]
    # 若 LLM 沒給回應，或沒有主要 → 用規則式補齊（實際產出主要／輔助）
    if not out.get("responders"):
        out["responders"] = rule
    else:
        if primary_official and not any(
                r.get("name") and r["name"] in str(primary_official)
                for r in out["responders"]):
            rm = next((r for r in rule if r.get("role") == "主要"), None)
            if rm:
                out["responders"].insert(0, rm)
        have_main = any(r.get("role") == "主要" for r in out["responders"])
        if not have_main:
            out["responders"][0]["role"] = "主要"
            out["responders"][0]["note"] = ""
        # 補輔助（交接語）
        for rr in rule:
            if rr["role"] != "輔助":
                continue
            if not any(r.get("name") == rr.get("name") for r in out["responders"]):
                out["responders"].append(rr)
        # LLM 若只給輔助，將規則式主要補在最前
        if not any(r.get("role") == "主要" for r in out["responders"]):
            mains = [r for r in rule if r["role"] == "主要"]
            if mains:
                out["responders"].insert(0, mains[0])
    # 正規化主要／輔助：只能有一位主要（優先 primary_official，其次第一個）
    resp = out.get("responders") or []
    if resp:
        main_idx = None
        if primary_official:
            for i, r in enumerate(resp):
                if r.get("name") and r["name"] in str(primary_official):
                    main_idx = i
                    break
        if main_idx is None:
            for i, r in enumerate(resp):
                if r.get("role") == "主要":
                    main_idx = i
                    break
        if main_idx is None:
            main_idx = 0
        for i, r in enumerate(resp):
            if i == main_idx:
                r["role"] = "主要"
                r["note"] = ""
            else:
                r["role"] = "輔助"
                rr = next((x for x in rule
                           if x.get("name") == r.get("name")
                           and x.get("note")), None)
                if rr:
                    r["note"] = rr["note"]
                elif not r.get("note") or not re.search(r"\d{1,2}:\d{2}", str(r.get("note"))):
                    r["note"] = r.get("note") or "接續說明（規則式）"
        out["responders"] = [resp[main_idx]] + [
            r for i, r in enumerate(resp) if i != main_idx]
    # 摘錄失敗或 LLM 漏了回應：用規則式從逐字稿補回答句並標來源，
    # 不得留下假空。若逐字稿真的沒有回應，稍後才明寫「主要受質詢人未回應」。
    is_rule = bool(out.get("fallback")) or out.get("source") == "rule"
    response_rule_filled = False
    for r in out.get("responders") or []:
        pts = list(r.get("points") or [])
        empty_pts = (not pts) or all(
            str(p).strip() in (_NO_PRIMARY_RESPONSE, _OLD_NO_PRIMARY_RESPONSE)
            for p in pts)
        if empty_pts:
            rc = next((x for x in rule if x.get("name") == r.get("name")),
                      None)
            if rc and rc.get("points"):
                r["points"] = list(rc["points"])
                r["source"] = "rule"
                r["source_label"] = "規則式摘錄"
                response_rule_filled = True
        elif is_rule:
            r.setdefault("source", "rule")
            r.setdefault("source_label", "規則式摘錄")
    if response_rule_filled:
        out["response_rule_excerpt"] = True
    # 人名護欄：卡內出現名冊人名但原文與受質詢人都沒出現 → 視為幻覺，刪該句
    known_names = set(_official_names(officials, roster))
    known_names |= set(committee)
    allowed_names = {r.get("name") for r in (out.get("responders") or [])
                     if r.get("name")}
    allowed_names |= {str(x) for x in (questioner, chair) if x}
    src_text = str(text or "")
    def _name_ok(sent):
        for nm in known_names:
            if nm and nm in str(sent) and nm not in src_text \
                    and nm not in allowed_names:
                return False
        return True
    out["points"] = [p for p in (out.get("points") or []) if _name_ok(p)]
    if out.get("summary"):
        sents = [x.strip() for x in re.split(r"(?<=[。！？!?])",
                                             str(out["summary"])) if x.strip()]
        out["summary"] = "".join(x for x in sents if _name_ok(x))
    # 佔位句清除：先移除「（原文要點不足）」；不足時稍後由 ensure_points_range
    # 以規則式摘錄補齊並標「（規則式摘錄）」。
    out = _sanitize_point_placeholders(out)
    if not out.get("points"):
        if is_rule:
            from .extract import excerpt
            one = excerpt(text) or (ensure_sentence_end(text[:120])
                                    if str(text or "").strip() else "")
            out["points"] = [one] if one else []
        else:
            out["points"] = []
    # 事實護欄（不得出現原文沒有的數字／人名位置）
    try:
        out = fact_guard_structure(out, text)
    except Exception:
        pass
    # 關鍵事實不遺失：規則式補原文句；LLM 改寫後只補短事實句（不貼長段）
    try:
        if is_rule:
            out["points"] = ensure_key_facts(
                out, text, focus_keywords=focus_keywords or [])
        else:
            out = ensure_key_facts_compact(
                out, text, focus_keywords=focus_keywords or [])
    except Exception:
        pass
    # 出卡守門：原始碎句／無標點長串／截斷句不得進質詢重點
    gate_log = list(out.get("gate_log") or [])
    kept_pts, blocked = gate_point_list(out.get("points") or [], text,
                                        "質詢重點")
    if blocked:
        gate_log.extend(blocked)
        out["points"] = kept_pts
    # 回應歸屬清理（委員問句／空話／重複／跨機關段落）
    out = clean_response_points(
        out, questioner=questioner, chair=chair, source=text,
        primary_official=primary_official, focus_keywords=focus_keywords)
    # 回應點再做一次碎句守門並記錄攔截
    for r in out.get("responders") or []:
        kept_r, blocked_r = gate_point_list(
            r.get("points") or [], text,
            f"回應:{r.get('role','')}:{r.get('name','')}")
        if blocked_r:
            gate_log.extend(blocked_r)
            r["points"] = kept_r
    if gate_log:
        out["gate_log"] = gate_log
    # 3–5 點；要點不足時改用規則式摘錄補齊並標「（規則式摘錄）」，
    # 不得輸出「（原文要點不足）」佔位句。
    try:
        out = ensure_points_range(out, text, keywords=focus_keywords,
                                  fill_from_source=is_rule)
    except Exception:
        pass
    # 回應點也不得殘留佔位句；主要無回應維持明寫「主要受質詢人未回應」
    out = _sanitize_point_placeholders(out)
    for r in out.get("responders") or []:
        if r.get("role") == "主要" and not r.get("points"):
            r["points"] = [_NO_PRIMARY_RESPONSE]
    out = _sanitize_point_placeholders(out)
    return out


_FACT_TOKEN_RE = re.compile(
    r"(?:\d{1,2}\s*月\s*\d{1,2}\s*[日號]?|"
    r"\d{1,3}(?:,\d{3})+|"
    r"\d+(?:\.\d+)?\s*(?:萬|億|%|％|元|個|家|人|件|年|月|日|筆|間))")


def _strip_ts(s):
    return re.sub(r"^\s*\[[0-9:]+\]\s*", "", str(s or "")).strip()


def ensure_key_facts(out, source, max_points=5, focus_keywords=None):
    """原文有日期/數量 token 而結構化輸出漏掉時，擷取原句補進質詢重點。

    只補原文句子、不改寫、不新增事實；最多保留 5 點（必要時併入最後一點）。
    """
    src = _strip_ts(source)
    if not src:
        return out.get("points") or []
    focus = [str(k) for k in (focus_keywords or []) if str(k).strip()]
    focus += ["資安", "駭客", "攻擊", "入侵", "調查", "外洩", "個資", "資通",
              "公告", "電子商務", "退訂", "補助", "遊戲"]
    pts = [str(p).strip() for p in (out.get("points") or [])
           if str(p).strip()]
    rendered = " ".join(pts) + " " + " ".join(
        " ".join(str(x) for x in (r.get("points") or []))
        for r in (out.get("responders") or [])) + " " + " ".join(
        f"{r.get('name','')}{r.get('title','')}{r.get('note','')}"
        for r in (out.get("responders") or [])) + " " + str(
        out.get("summary") or "")
    rendered_norm = re.sub(r"\s+", "", rendered).replace(",", "")
    missing = []
    for tok in _FACT_TOKEN_RE.findall(src):
        t = re.sub(r"\s+", "", tok)
        if not t or t in rendered_norm or t in missing or t.replace(",", "") in rendered_norm:
            continue
        missing.append(t)
    if not missing:
        return pts
    sents = []
    for x in re.split(r"[。！？!?\n]+", src):
        x = re.sub(r"\[[0-9:]+\]", "", x)
        x = re.sub(r"\s+", "", x).strip("，,；;")
        if len(x) >= 8 and x not in sents:
            sents.append(x)
    picked = []
    for tok in missing:
        key = tok.rstrip("號日").replace(",", "")
        candidates = [x for x in sents if tok.replace(",", "") in x.replace(",", "")
                      or (key and key in x.replace(",", ""))]
        if not candidates:
            continue
        focused = [x for x in candidates if any(k in x for k in focus)]
        pool = focused or candidates
        cand = ensure_sentence_end(pool[0][:220])
        if cand not in picked:
            picked.append(cand)
        if len(picked) >= 3:
            break
    if not picked:
        return pts
    for cand in picked:
        if len(pts) < max_points:
            if not any(re.sub(r"\W", "", cand) in re.sub(r"\W", "", p)
                       for p in pts):
                pts.append(cand)
        else:
            if re.sub(r"\W", "", cand) not in re.sub(r"\W", "", " ".join(pts)):
                pts[-1] = ensure_sentence_end(
                    pts[-1].rstrip("。") + "；" + cand.rstrip("。"))
    # 摘要也確保關鍵事實不被漏掉（只附加原文句，不改寫）
    summ = str(out.get("summary") or "")
    snorm = re.sub(r"\s+", "", summ).replace(",", "")
    add = [c for c in picked if re.sub(r"\W", "", c)[:12] not in re.sub(
        r"\W", "", summ)]
    if add and summ:
        extra = "".join(add[:2])
        if len(summ) + len(extra) <= 700:
            out["summary"] = ensure_sentence_end(
                summ.rstrip("。") + "。" + extra)
    return pts


_NUMERIC_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_OFFICIAL_CUE_RE = re.compile(
    r"^(?:謝謝委員|感謝委員|跟委員報告|報告委員|委員指教|本署|本部|本局|"
    r"本會|我們會|我們已經|我們現在|我們的|我想跟委員|向委員報告)|"
    r" (?:跟委員報告|報告委員|謝謝委員(?:的)?(?:提醒|提問|質詢|指教|關心))")


def _strip_time_prefix(x):
    x = re.sub(r"^\s*\[[0-9:]+\]\s*", "", str(x or ""))
    return re.sub(r"\s+", " ", x).strip()


def _source_units(text):
    """把逐字稿切成可當要點的完整句（含時間戳行／無標點 ASR 長句）。"""
    raw = str(text or "")
    units = []
    for line in raw.splitlines():
        line = re.sub(r"\[[0-9:]+\]", "", line).strip()
        if not line:
            continue
        parts = [p.strip() for p in re.split(r"[。！？!?]+", line) if p.strip()]
        if len(parts) <= 1 and re.search(r"[；;，,]", line):
            # 無標點 ASR 長句：保留全部內容，依逗號分句再合併為可讀單位
            clauses = [p.strip() for p in re.split(r"[；;，,]+", line)
                       if p.strip()]
            merged, buf = [], ""
            for c in clauses:
                if not buf:
                    buf = c
                elif len(buf) + len(c) + 1 <= 150 and len(buf) < 90:
                    buf += "，" + c
                else:
                    merged.append(buf)
                    buf = c
            if buf:
                merged.append(buf)
            parts = merged
        units.extend(parts or [line])
    out = []
    for u in units:
        u = re.sub(r"\s+", " ", u).strip(" ，,、；;")
        if len(u) < 8:
            continue
        if len(u) > 220:
            cut = max(u.rfind("，", 0, 210), u.rfind(",", 0, 210),
                      u.rfind(" ", 0, 210))
            u = u[:cut] if cut >= 40 else u[:200]
        out.append(ensure_sentence_end(u))
    return out


_OFFICIAL_SPEECH_RE = re.compile(
    r"跟委員報告|報告委員|謝謝委員|委員指教|本署|本部|本局|本會|"
    r"我們會|我們已經|我們現在|我們的|我們希望|我們要求|我們目前|"
    r"我想跟委員|我來跟委員|向委員報告|我請|我們請|分兩部分來說明|"
    r"要說明的是|這個事情分兩部分|我們是|我們都有|我們都有相關")


def _score_unit(u, keywords):
    kws = [str(k) for k in (keywords or []) if str(k).strip()]
    score = 0.0
    score += 3.0 * sum(1 for k in kws if k in u)
    score += 1.5 * sum(1 for w in ("要求", "請問", "請教", "質詢", "本席",
                                   "凍結", "刪減", "書面報告", "主決議",
                                   "限期", "必須", "是不是", "有沒有",
                                   "為什麼", "多少", "我想問", "我想請教",
                                   "應該要", "應該") if w in u)
    score += 1.0 if _NUMERIC_RE.search(u) else 0.0
    if len(u) >= 24:
        score += 0.5
    if _OFFICIAL_CUE_RE.search(u) or (
            _OFFICIAL_SPEECH_RE.search(u)
            and not re.search(r"本席|請問|請教|質詢|委員要求|委員指出|"
                              r"委員質疑", u)):
        score -= 5.0
    if re.match(r"^(?:謝謝主席|主席|各位委員|大家好)", u):
        score -= 1.0
    return score


def rule_points(text, keywords=None, source="", min_points=3, max_points=5):
    """規則式要點：3–5 點；原文不足時改用摘錄句，不輸出佔位句。"""
    units = _source_units(text)
    ranked = sorted(enumerate(units),
                    key=lambda p: (-_score_unit(p[1], keywords), p[0]))
    picked = []
    seen = set()
    # 先取非官員回應句，不足才放宽
    for pool in ([u for i, u in ranked if not _OFFICIAL_CUE_RE.search(u)],
                 [u for i, u in ranked]):
        for u in pool:
            key = re.sub(r"\W", "", u)
            if not key or key in seen:
                continue
            if any(key in s or s in key for s in seen):
                continue
            seen.add(key)
            picked.append((units.index(u), u))
            if len(picked) >= max_points:
                break
        if len(picked) >= min_points:
            break
    picked.sort(key=lambda x: x[0])
    pts = [u for _, u in picked[:max_points]]
    if not pts:
        from .extract import excerpt
        one = excerpt(text, keywords)
        if one:
            pts = [ensure_sentence_end(one)]
    if not pts:
        raw = str(text or source or "").strip()
        if raw:
            pts = [ensure_sentence_end(raw[:120])]
    # 原文真的過短時寧可少點，也不輸出「（原文要點不足）」佔位句
    return [p for p in (_strip_point_placeholder(x) for x in pts) if p]


def ensure_key_facts_compact(out, source, max_points=5, focus_keywords=None):
    """LLM 摘錄漏了原文關鍵數字/日期時，補一段短的事實句（不改寫、不新增）。

    與 ensure_key_facts 不同：不貼整段原文，只截取缺漏 token 附近且含焦點
    關鍵詞的原文片段，壓成 <=68 字完整句，避免 LLM 成功但 91APP 等關鍵
    事實被漏掉；已存在的數字（含 10月16日/號、空白/逗號差異）不重複補。
    """
    if not out or not str(source or "").strip():
        return out

    def norm(x):
        x = re.sub(r"\s+", "", str(x or ""))
        x = x.replace(",", "").replace("，", "")
        return x.replace("號", "日")

    rendered = " ".join(str(p) for p in (out.get("points") or []))
    rendered += " " + " ".join(
        " ".join(str(x) for x in (r.get("points") or []))
        for r in (out.get("responders") or []))
    rendered += " " + " ".join(
        f"{r.get('name','')}{r.get('title','')}{r.get('note','')}"
        for r in (out.get("responders") or []))
    rendered += " " + str(out.get("summary") or "")
    rn = norm(rendered)
    missing = []
    for tok in _FACT_TOKEN_RE.findall(str(source or "")):
        nt = norm(tok)
        if not nt or nt in rn or nt in [norm(x) for x in missing]:
            continue
        missing.append(tok)
    if not missing:
        return out
    raw = re.sub(r"\[[0-9:]+\]\s*", "", str(source))
    entries = []
    for tok in missing:
        pat = r"\s*".join(re.escape(ch) for ch in re.sub(r"\s+", "", tok))
        m = re.search(pat, raw)
        if m:
            entries.append((m.start(), m.end(), tok))
    if not entries:
        return out
    entries.sort()
    groups = []
    for e in entries:
        if groups and e[0] - groups[-1][-1][1] <= 120:
            groups[-1].append(e)
        else:
            groups.append([e])
    kws = [str(k) for k in (focus_keywords or []) if str(k).strip()]
    scored = []
    for g in groups:
        s, e = g[0][0], g[-1][1]
        snip = raw[max(0, s - 40):min(len(raw), e + 40)]
        if len(snip) > 68:
            snip = raw[max(0, s - 18):min(len(raw), e + 30)]
        snip = snip.replace("\n", " ").replace("\r", " ")
        snip = re.sub(r"\s+", "，", snip).strip("，,、；;。 ")
        snip = re.sub(r"^[A-Za-z0-9]{1,3}，", "", snip)
        if len(snip) > 68:
            cut = max(snip.rfind("，", 0, 68), snip.rfind("、", 0, 68))
            snip = snip[:cut] if cut > 20 else snip[:68]
        snip = re.sub(
            r"，(?:然後|就是|包括|因為|所以|但是|而且|以及|跟|和|與|對|"
            r"這個|那個|部分|方面)$", "", snip).rstrip("，,、；; ")
        snip = ensure_sentence_end(snip)
        # 一定要真的包含缺漏 token（避免截斷後補了無關句）
        if not any(norm(tok) in norm(snip) for _a, _b, tok in g):
            continue
        # 有焦點關鍵詞時優先補與焦點同句的片段；若缺的是金額/數量等
        # 重要量詞（如 280萬），即使不在焦點詞同句也補；純月份不亂補。
        if kws and not any(k in snip for k in kws):
            quant_re = re.compile(
                r"\d[\d,]*(?:\.\d+)?\s*(?:萬|億|元|%|％|人|家|件|筆|個|品牌)")
            if not any(quant_re.search(tok)
                       for _a, _b, tok in g):
                continue
        score = 2 if any(k in snip for k in kws) else 0
        score += min(len(g), 3)
        score += 1 if len(snip) >= 24 else 0
        scored.append((score, s, snip))
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = []
    picked_pos = []
    for _sc, pos, snip in scored:
        key = re.sub(r"\W", "", snip)
        if any(key in re.sub(r"\W", "", p)
               or re.sub(r"\W", "", p) in key for p in picked):
            continue
        if any(abs(pos - ppos) < 30 for ppos in picked_pos):
            continue
        if fragment_reasons(snip, str(source)):
            continue
        picked.append(snip)
        picked_pos.append(pos)
        if len(picked) >= 2:
            break
    if not picked:
        return out
    pts = [str(p).strip() for p in (out.get("points") or []) if str(p).strip()]
    summary_extra = []
    for snip in picked:
        if len(pts) < max_points:
            if not any(re.sub(r"\W", "", snip) in re.sub(r"\W", "", p)
                       or re.sub(r"\W", "", p) in re.sub(r"\W", "", snip)
                       for p in pts):
                pts.append(snip)
        else:
            summary_extra.append(snip)
    out["points"] = pts
    summ = str(out.get("summary") or "")
    add = summary_extra + [x for x in picked
                           if norm(x)[:12] not in norm(summ)]
    if add and summ:
        extra = "".join(add[:1])
        if len(summ) + len(extra) <= 900:
            out["summary"] = ensure_sentence_end(summ.rstrip("。") + "。" + extra)
    return out


def _fit_point_len(p, max_len=88):
    """單點過長時在句讀處截成完整句（規格約80字，避免原始 ASR 長段拼接）。"""
    p = re.sub(r"\s+", " ", _strip_time_prefix(str(p or ""))).strip()
    if not p:
        return ""
    if len(p) <= max_len:
        # 測試/極短佔位句原樣保留；實卡句子由 prompt 與守門要求完整標點
        return p if len(p) < 8 else ensure_sentence_end(p)
    # 先依句號切；第一句就過長則依逗號找最近邊界
    cut = max(p.rfind(x, 0, max_len) for x in "。！？!?")
    if cut < 20:
        cut = max(p.rfind(x, 0, max_len) for x in "，,；;")
    if cut < 20:
        cut = max_len
    else:
        cut += 1
    return ensure_sentence_end(p[:cut].rstrip("，,；; "))


def ensure_points_range(out, source, keywords=None, min_points=3,
                        max_points=5, fill_from_source=True):
    """LLM/規則式共用：要點整理成 3–5 點；不足改用規則式摘錄並標記。"""
    if out is None:
        out = {}
    pts = []
    for p in out.get("points") or []:
        t = _strip_time_prefix(_strip_point_placeholder(p))
        if not t:
            continue
        if "（原文要點不足）" in t:
            continue
        if not any(re.sub(r"\W", "", t) == re.sub(r"\W", "", x)
                   or t in x for x in pts):
            pts.append(t)
    # 超過 5 點：保留前 5 點（已按原文/重要度排序）
    pts = [q for q in (_fit_point_len(x) for x in pts) if q]
    if len(pts) > max_points:
        pts = pts[:max_points]
    # 少於 3 點（或原本只有佔位句）：改用規則式摘錄補齊並標記
    if len(pts) < min_points:
        rule_pts = rule_points(source or "", keywords, source=source or "",
                               min_points=min_points, max_points=max_points)
        rule_pts = [q for q in (_fit_point_len(x) for x in rule_pts) if q]
        # 有焦點關鍵詞時優先取含關鍵詞的規則摘錄句，避免把同回合無關
        # 前文（例如測試的前一段）補進卡片；若規則句完全不含關鍵詞才全取。
        kws = [str(k).strip() for k in (keywords or []) if str(k).strip()]
        if kws and rule_pts:
            kw_pts = [u for u in rule_pts if any(k in u for k in kws)]
            if kw_pts:
                rule_pts = kw_pts
        before = len(pts)
        rendered = re.sub(r"\W", "", " ".join(pts))
        for u in rule_pts:
            if len(pts) >= max_points:
                break
            key = re.sub(r"\W", "", u)
            if not key or key in rendered:
                continue
            if any(key in re.sub(r"\W", "", p) or
                   re.sub(r"\W", "", p) in key for p in pts):
                continue
            pts.append(ensure_sentence_end(u))
            rendered += key
        if len(pts) > before or before == 0:
            out["rule_excerpt"] = True
            out["points_note"] = "（規則式摘錄）"
    if not pts and str(source or "").strip():
        one = _strip_point_placeholder(str(source).strip()[:120])
        if one:
            pts = [ensure_sentence_end(one)]
            out["rule_excerpt"] = True
            out["points_note"] = "（規則式摘錄）"
    out["points"] = [p for p in (_strip_point_placeholder(x) for x in pts)
                     if p]
    return out


def _digit_tokens(text):
    toks = set()
    cleaned = re.sub(r"\[[0-9:]+\]", " ", str(text or ""))
    cleaned = re.sub(r"\d{1,2}:\d{2}(?::\d{2})?", " ", cleaned)
    for m in _NUMERIC_RE.findall(cleaned):
        t = m.replace(",", "").rstrip(".")
        if t:
            toks.add(t)
            # 去掉小數尾零等價
            try:
                f = float(t)
                if f.is_integer():
                    toks.add(str(int(f)))
            except Exception:
                pass
    return toks


def fact_guard_structure(out, source):
    """事實護欄：卡片出現原文沒有的阿拉伯數字＞刪該句並標記，不新增事實。"""
    if not out:
        return out
    src_digits = _digit_tokens(source)
    flags = list(out.get("fact_flags") or [])

    def ok(text):
        bad = sorted(t for t in _digit_tokens(text) if t not in src_digits)
        if bad:
            flags.extend(f"原文未出現數字：{b}" for b in bad)
            return False
        return True

    pts = []
    for p in out.get("points") or []:
        if ok(p):
            pts.append(p)
    out["points"] = pts
    for r in out.get("responders") or []:
        r["points"] = [p for p in (r.get("points") or []) if ok(p)]
        for k in ("name", "title", "note"):
            if r.get(k) and not ok(r[k]):
                r[k] = ""
    if out.get("summary"):
        sents = [x.strip() for x in re.split(r"(?<=[。！？!?])", out["summary"])
                 if x.strip()]
        kept = [x for x in sents if ok(x)]
        out["summary"] = "".join(kept)
    if flags:
        out["fact_flags"] = list(dict.fromkeys(flags))
    return out


def structure(text, keywords=None, timeout=None, officials=None, roster=None,
              budget=None, deadline=None):
    global _last_gemini_fail, _last_ollama_fail
    import time as _t
    off_list = officials
    if roster is not None and not off_list:
        off_list = getattr(roster, "officials", None)
    _last_gemini_fail = ""
    _last_ollama_fail = ""
    if deadline is None:
        b = float(os.environ.get(
            "MONITOR_STRUCTURED_BUDGET", budget or STRUCTURED_BUDGET))
        deadline = _t.monotonic() + max(5.0, b)
    for source, fn in (("gemini", gemini_structure),
                       ("ollama", llm_structure)):
        remaining = deadline - _t.monotonic()
        if remaining <= 1.0:
            _last_ollama_fail = "structured 超過時間預算"
            break
        source_timeout = (GEMINI_EXCERPT_TIMEOUT if source == "gemini"
                          else float(timeout or LOCAL_EXCERPT_TIMEOUT))
        call_timeout = min(source_timeout, max(1.0, remaining))
        try:
            try:
                out = fn(text, timeout=call_timeout,
                         officials=_format_officials(off_list, roster),
                         deadline=deadline)
            except TypeError:
                # 測試 monkeypatch 的舊簽名 fn(text, timeout=...) 或不收 deadline
                try:
                    out = fn(text, timeout=call_timeout,
                             officials=_format_officials(off_list, roster))
                except TypeError:
                    try:
                        out = fn(text, timeout=call_timeout)
                    except TypeError:
                        out = fn(text)
        except Exception as exc:
            if source == "gemini":
                _last_gemini_fail = f"{type(exc).__name__}: {str(exc)[:120]}"
            else:
                _last_ollama_fail = f"{type(exc).__name__}: {str(exc)[:120]}"
            continue
        if out:
            cleaned = _clean_structure(out)
            if cleaned["points"]:
                cleaned["fallback"] = False
                cleaned["source"] = source
                if source == "gemini":
                    cleaned["source_label"] = "LLM／Gemini（gemini-flash-latest）"
                    cleaned["fallback_reason"] = ""
                else:
                    cleaned["source_label"] = (
                        f"LLM／Ollama（{OLLAMA_MODEL}）")
                    cleaned["fallback_reason"] = (
                        f"Gemini：{_last_gemini_fail or '失敗'}")
                _log_llm(f"摘錄來源：{source}")
                return cleaned
    reasons = []
    if _last_gemini_fail:
        reasons.append(f"Gemini：{_last_gemini_fail}")
    if _last_ollama_fail:
        reasons.append(f"Ollama：{_last_ollama_fail}")
    reason = "；".join(reasons) or "LLM 無回應"
    _log_llm(f"摘錄來源：rule（{reason}，退回規則式）")
    pts = rule_points(text, keywords, source=text)
    return {"summary": compose_summary(text, keywords),
            "points": pts,
            "responders": rule_responders(
                text, officials=off_list, roster=roster,
                focus_keywords=keywords),
            "fallback": True, "source": "rule",
            "source_label": "規則式",
            "fallback_reason": reason}


_SENT_SPLIT = re.compile(r"[。！？!?\n]+")


def compose_summary(text, keywords=None, structured=None, limit=240):
    """卡片摘要：優先 LLM 給的濃縮 summary；其次由結構化重點濃縮；
    最後才退規則式（不截成半句話）。

    2026-12-16 使用者回饋：摘要是把完整資訊濃縮／簡化，不是把委員
    講到一半的某句原文截斷貼上（像「這個可行性如何…15 萬塊…您…。」）。
    """
    if isinstance(structured, dict):
        s = str(structured.get("summary") or "").strip()
        if s:
            return ensure_sentence_end(s)
        pts = [str(p).strip() for p in (structured.get("points") or [])
               if str(p).strip()]
        if pts:
            # 沒有 summary 欄時，用已濃縮的質詢重點併成完整摘要（每點完整句）
            picked, total = [], 0
            for p in pts[:4]:
                p2 = ensure_sentence_end(p)
                if picked and total + len(p2) > limit:
                    break
                picked.append(p2.rstrip("。"))
                total += len(p2)
            if picked:
                return ensure_sentence_end("；".join(picked))
    src = (text or "").strip()
    if not src:
        return ""
    sentences = [x.strip() for x in _SENT_SPLIT.split(src) if x.strip()]
    if len(sentences) >= 2:
        kws = [k for k in (keywords or []) if k]
        scored = []
        for i, sent in enumerate(sentences):
            score = sum(2 for k in kws if k in sent)
            score += sum(1 for w in ("凍結", "刪減", "要求", "書面報告",
                                     "限期", "主決議", "調整", "建議")
                         for _ in [0] if w in sent)
            scored.append((score, -i, sent))
        scored.sort(reverse=True)
        picked, total = [], 0
        for _score, _neg_i, sent in scored:
            if len(sent) < 8:
                continue
            add = ensure_sentence_end(sent)
            if picked and total + len(add) > limit:
                continue
            picked.append((sentences.index(sent), add))
            total += len(add)
            if len(picked) == 2:
                break
        if picked:
            picked.sort(key=lambda x: x[0])
            return "".join(add for _, add in picked)
    # 單句無標點：完整保留（最多 limit 字，不切在句中後硬加「…。」）
    one = src[:limit]
    return ensure_sentence_end(one)

def render_text(s):
    lines = ["【質詢重點】"] + [
        "- " + ensure_sentence_end(p) for p in s.get("points", [])]
    if s.get("responders"):
        lines.append("【受質詢人回應】")
        for r in s["responders"]:
            head = "- %s：%s %s" % (r.get("role", "主要"), r.get("name", ""), r.get("title", ""))
            if r.get("note"):
                head += "（" + r["note"] + "）"
            if r.get("source") == "rule" or r.get("source_label") == "規則式摘錄":
                head += "（規則式摘錄）"
            lines.append(head.rstrip())
            lines += ["  - " + ensure_sentence_end(p)
                      for p in r.get("points", [])]
    if s.get("fallback") or s.get("rule_excerpt"):
        lines.append("（規則式摘錄）")
    return "\n".join(lines)

def render_flex_body(s):
    def title(t):
        return {"type": "text", "text": t, "weight": "bold", "color": "#1a73e8", "size": "md", "margin": "md"}
    def bullet(t, indent=False, bold=False):
        return {"type": "text", "text": ("　- " if indent else "- ") + t, "size": "sm",
                "wrap": True, "weight": "bold" if bold else "regular"}
    contents = [title("【質詢重點】")] + [
        bullet(ensure_sentence_end(p)) for p in s.get("points", [])]
    if s.get("responders"):
        contents.append(title("【受質詢人回應】"))
        for r in s["responders"]:
            head = "%s：%s %s" % (r.get("role", "主要"), r.get("name", ""), r.get("title", ""))
            if r.get("note"):
                head += "（" + r["note"] + "）"
            if r.get("source") == "rule" or r.get("source_label") == "規則式摘錄":
                head += "（規則式摘錄）"
            contents.append(bullet(head.rstrip(), bold=True))
            contents += [bullet(ensure_sentence_end(p), indent=True)
                         for p in r.get("points", [])]
    if s.get("fallback") or s.get("rule_excerpt"):
        contents.append({"type": "text", "text": "（規則式摘錄）", "size": "xs", "color": "#999999"})
    return contents


def render_sections(s):
    """三處（通知、會後彙整、摘要文件）共用渲染來源。"""
    s = s or {}
    points = [ensure_sentence_end(str(p).strip())
              for p in (s.get("points") or []) if str(p).strip()]
    responders = []
    for r in s.get("responders") or []:
        head = "%s：%s %s" % (r.get("role", "主要"),
                              r.get("name", ""), r.get("title", ""))
        if r.get("note") and r.get("role") == "輔助":
            head += "（" + r["note"] + "）"
        if r.get("source") == "rule" or r.get("source_label") == "規則式摘錄":
            head += "（規則式摘錄）"
        responders.append({
            "head": head.strip(),
            "points": [ensure_sentence_end(str(p).strip())
                       for p in (r.get("points") or []) if str(p).strip()],
        })
    return {"points": points, "responders": responders,
            "fallback": bool(s.get("fallback")),
            "rule_excerpt": bool(s.get("rule_excerpt")),
            "source_label": s.get("source_label") or (
                "規則式" if s.get("fallback") else "LLM"),
            "fallback_reason": s.get("fallback_reason") or "",
            "points_note": s.get("points_note") or "",
            "fact_flags": s.get("fact_flags") or []}


def render_markdown(s, heading="- "):
    sec = render_sections(s)
    lines = [heading + p for p in sec["points"]]
    if sec["responders"]:
        lines.append(heading + "【受質詢人回應】")
        for r in sec["responders"]:
            lines.append(heading + r["head"])
            lines += [heading + "  - " + p for p in r["points"]]
    if sec["fallback"] or sec.get("rule_excerpt"):
        lines.append(heading + "（規則式摘錄）")
    return lines


def render_stored(row):
    """從 DB row（含 points/responders JSON 欄位或已解析 list）還原結構。"""
    import json as _json
    def _load(v):
        if isinstance(v, str):
            try:
                return _json.loads(v or "[]")
            except Exception:
                return []
        return v or []
    if isinstance(row, dict):
        pts = _load(row.get("points"))
        resp = _load(row.get("responders"))
        if not pts and row.get("structured"):
            return row["structured"]
        return {"points": pts, "responders": resp,
                "fallback": row.get("summary_source") == "rule"}
    return row


_PENDING_NOTE_RE = re.compile(r"【(?:待核對|不一致|數字單位待核對|機關名待核對)[^】]*】")


def _json_list(v):
    if isinstance(v, str):
        try:
            v = json.loads(v or "[]")
        except Exception:
            return []
    return list(v or [])


def merge_same_member_cards(cards):
    """同委員多張卡合併為一張（只併同 member 的卡片，不跨人）。

    摘要只由合併後的卡片要點組成，不引入其他段落／委員內容；
    要點與回應去重後保留時序，原卡片待核對標記則彙整保留。
    """
    items = sorted((c for c in (cards or []) if isinstance(c, dict)),
                   key=lambda c: (float(c.get("start_sec") or 0),
                                  int(c.get("id") or 0)))
    if not items:
        return {}
    first = dict(items[0])
    texts, keywords, divisions = [], [], []
    all_points, responders = [], []
    requests, deadlines, pending_notes = [], [], []
    for i, c in enumerate(items):
        t = str(c.get("text") or "").strip()
        if t and t not in texts:
            texts.append(t)
        for k in _json_list(c.get("keywords")):
            if k and k not in keywords:
                keywords.append(str(k))
        for d in _json_list(c.get("divisions")):
            if d and d not in divisions:
                divisions.append(str(d))
        if not requests and c.get("request"):
            requests.append(str(c.get("request")))
        if not deadlines and c.get("deadline"):
            deadlines.append(str(c.get("deadline")))
        pts = c.get("points")
        if isinstance(pts, str):
            try:
                pts = json.loads(pts or "[]")
            except Exception:
                pts = []
        for p in pts or []:
            p = str(p or "").strip()
            if p and p not in all_points:
                all_points.append(p)
        for r in _json_list(c.get("responders")):
            if isinstance(r, dict):
                responders.append((i, dict(r)))
        for note in _PENDING_NOTE_RE.findall(str(c.get("summary") or "")):
            if note not in pending_notes:
                pending_notes.append(note)
    # 質詢重點：語意去重、長度整理，3–5 點（不足才由合併文本規則補）
    all_points, _dropped = dedupe_semantic_points(
        [_fit_point_len(p) for p in all_points if p])
    all_points = [p for p in all_points if p]
    if len(all_points) > 5:
        idx = sorted(range(len(all_points)),
                     key=lambda j: (-_info_score(all_points[j]), j))[:5]
        all_points = [all_points[j] for j in sorted(idx)]
    tmp = {"points": all_points, "responders": []}
    combined_text = "\n".join(texts)
    ensure_points_range(tmp, combined_text, keywords=keywords,
                        fill_from_source=True)
    all_points = [p for p in _sanitize_point_placeholders(tmp)["points"] if p]
    # 受質詢人：同名合併，避免同一官員回應重複；不同主要人保留先者
    merged_resp, by_name = [], {}
    for _i, r in responders:
        name = str(r.get("name") or "").strip()
        title = str(r.get("title") or "").strip()
        key = name or title
        pts = [str(p).strip() for p in _json_list(r.get("points")) if str(p).strip()]
        if key and key in by_name:
            base = by_name[key]
            if r.get("role") == "主要" and base.get("role") != "主要" \
                    and not any(x.get("role") == "主要" for x in merged_resp
                                if x.get("name") == name):
                base["role"] = "主要"
            if r.get("note") and r["note"] not in str(base.get("note") or ""):
                base["note"] = (f"{base.get('note')}；{r['note']}"
                                if base.get("note") else str(r["note"]))
            for p in pts:
                if p not in base["points"]:
                    base["points"].append(p)
            continue
        item = {"role": r.get("role") or "主要",
                "name": name, "title": title,
                "note": str(r.get("note") or ""),
                "points": pts}
        if key:
            by_name[key] = item
        merged_resp.append(item)
    for r in merged_resp:
        if len(r["points"]) > 5:
            kept, _ = dedupe_semantic_points(r["points"])
            r["points"] = kept[:5]
        else:
            kept, _ = dedupe_semantic_points(r["points"])
            r["points"] = kept
    summary_struct = {"points": all_points, "responders": []}
    summary = compose_summary("", keywords, structured=summary_struct)
    if pending_notes:
        summary = (summary + " " + " ".join(pending_notes)).strip()
    first.update({
        "start_sec": min(float(c.get("start_sec") or 0) for c in items),
        "keywords": keywords,
        "divisions": divisions,
        "text": combined_text,
        "summary": summary,
        "points": all_points,
        "responders": merged_resp,
        "request": requests[0] if requests else (first.get("request") or ""),
        "deadline": deadlines[0] if deadlines else (first.get("deadline") or ""),
        "merged_ids": [int(c.get("id")) for c in items
                       if c.get("id") is not None],
    })
    return first
