"""Structured alert excerpt (2026-12-15 format).

即時摘錄順序（2026-12-16 裁決）：Gemini Flash（Google AI Studio
API key，環境變數 GEMINI_API_KEY，本機由 Keychain 注入，不寫死、
不進 git）為首選，只送公開質詢原文；失敗退回本地 Ollama 9B；
再失敗退回規則式摘錄並標 fallback。內部判斷不走雲端。
"""
from __future__ import annotations
import json, os, re, subprocess, sys, urllib.error, urllib.request
from .extract import excerpt
from .smoothing import ensure_sentence_end

GEMINI_KEYCHAIN_SERVICE = "gemini-api-key"
_warned_no_key = False
_last_gemini_fail = ""
_last_ollama_fail = ""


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
    "官員名冊：{officials}\n逐字稿：\n"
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


def gemini_structure(text, timeout=60, officials=None):
    """Gemini Flash structured excerpt. No key -> None (fall back).

    實測（2026-12-16）：
    - gemini-flash-latest 預設會「思考」→ 單次 42–60 秒甚至 timeout；
      關掉思考（thinkingConfig.thinkingBudget=0）後 2.5–3 秒。
    - 偶發 503（high demand）→ 簡短重試一次；400/401/403（key 無效）不重試。
    失敗原因一律寫 stderr（[LLM] Gemini 失敗：…），不再靜默退回。
    """
    global _warned_no_key, _last_gemini_fail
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
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt + text[:8000]}]}],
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
                _last_gemini_fail = last_reason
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

def llm_structure(text, timeout=180, officials=None):
    global _last_ollama_fail
    prompt = PROMPT.replace("{officials}", _format_officials(officials))
    payload = json.dumps({"model": OLLAMA_MODEL, "prompt": prompt + text[:8000],
                          "stream": False, "think": False, "format": "json"}).encode()
    req = urllib.request.Request(OLLAMA_URL, data=payload,
                                 headers={"Content-Type": "application/json"})
    out = None
    last_err = ""
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            out = json.loads(data.get("response") or "{}")
            if isinstance(out.get("points"), list) and out["points"]:
                last_err = ""
                break
            last_err = "回傳無 points"
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {str(exc)[:160]}"
            out = None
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
    # 數字＋單位（含英文百分比與中文量詞）
    s = re.sub(r"(?P<num>[零〇一二兩三四五六七八九十百千]+)"
               r"(?P<unit>萬|億|%|％|元|個|家|人|次|筆|件|間|項|年|天|成)",
               repl, s)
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


def _rule_responder_items(text, officials=None, questioner="", roster=None,
                          primary_official=""):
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
    # 主要：primary_official / 第一位被點到的官員 / 名冊部長
    main = None
    if primary_official:
        po = str(primary_official).strip()
        for rec in recs:
            if rec["name"] and rec["name"] in po:
                if rec["name"] not in forbidden:
                    main = rec
                    break
    if main is None and mentions:
        main = sorted(mentions, key=lambda x: x[0])[0][1]
    if main is None:
        for rec in recs:
            if rec["title"] in ("部長", "主任委員", "主委", "署長") and rec["name"] not in forbidden:
                main = rec
                break
    if main is not None:
        pts = []
        # 主要官員名稱後的簡短回應句（純規則，沒有 LLM 時仍產出回應要點）
        sents = [x.strip() for x in re.split(r"[。！？!?\n]+", t) if x.strip()]
        for sent in sents:
            if re.search(r"本席|請問|請教|有沒有|是不是|為什麼|多少|嗎", sent):
                continue
            if re.search(r"跟委員報告|報告委員|謝謝委員|委員指教|本署|本部|我們會|我們已經|進行|調查|說明", sent):
                if len(sent) >= 12 and "請副署長" not in sent:
                    pts.append(ensure_sentence_end(sent[:100]))
            if len(pts) >= 2:
                break
        out.append({"role": "主要", "name": main["name"],
                    "title": main["title"], "note": "", "points": pts})
    if _handover_candidates:
        # 優先挑非主要的官員（輔助接手）；同一職稱只留第一個
        chosen = None
        for item in _handover_candidates:
            if main is None or item[0]["name"] != main["name"]:
                chosen = item
                break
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
            out.append({"role": "輔助", "name": rec["name"],
                        "title": rec["title"], "note": note, "points": pts})
    return out


def rule_responders(text, officials=None, questioner="", roster=None,
                    primary_official=""):
    """規則式主要／輔助受質詢人：名冊官員姓名＋交接語對照職稱。"""
    return _rule_responder_items(text, officials, questioner, roster,
                                 primary_official)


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
        if len(t) < 4:
            return False
        if re.fullmatch(r"[（(]?本輪無[^）)]*[）)]?", t):
            return True
        if "（本輪無" in t:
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
        # LLM 改寫路徑不得保留逐字稿原文長段（規則式對照不在此限）
        if (not is_rule) and _is_verbatim_raw(t, source):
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
    # 主要無回應句須明標，不得留空；輔助無實質內容則移除
    final = []
    has_main = False
    for r in cleaned_resp:
        if r.get("role") == "主要":
            has_main = True
            if not r.get("points"):
                r["points"] = ["（本輪無主要受質詢人回應句）"]
            final.append(r)
        else:
            if r.get("points") or is_rule:
                final.append(r)
    if not has_main and final:
        final[0]["role"] = "主要"
        final[0]["note"] = ""
        if not final[0].get("points"):
            final[0]["points"] = ["（本輪無主要受質詢人回應句）"]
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
                           primary_official=primary_official)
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
    # 規則式 fallback 才由規則句補回應；LLM 不足時留空（稍後明標無回應）
    is_rule = bool(out.get("fallback")) or out.get("source") == "rule"
    if is_rule:
        for r in out.get("responders") or []:
            if not r.get("points"):
                rc = next((x for x in rule if x["name"] == r.get("name")), None)
                if rc and rc.get("points"):
                    r["points"] = rc["points"]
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
    # 頂層 points 不可空（LLM 也不得用原始 ASR 長段補滿）
    if not out.get("points"):
        if is_rule:
            from .extract import excerpt
            out["points"] = [excerpt(text) or ensure_sentence_end(text[:120])]
        else:
            out["points"] = ["（原文要點不足）"]
    # 事實護欄（不得出現原文沒有的數字／人名位置）
    try:
        out = fact_guard_structure(out, text)
    except Exception:
        pass
    # 關鍵事實不遺失：僅規則式補原文句；LLM 改寫後不補原始段落
    if is_rule:
        try:
            out["points"] = ensure_key_facts(out, text,
                                              focus_keywords=focus_keywords or [])
        except Exception:
            pass
    # 回應歸屬清理（委員問句／空話／重複／跨機關段落）
    out = clean_response_points(
        out, questioner=questioner, chair=chair, source=text,
        primary_official=primary_official, focus_keywords=focus_keywords)
    # LLM 不以原始 ASR 段落補點；關鍵事實由 prompt 要求，不足時明標
    # 3–5 點；LLM 不足時明標「（原文要點不足）」不補原始 ASR
    try:
        out = ensure_points_range(out, text, keywords=focus_keywords,
                                  fill_from_source=is_rule)
    except Exception:
        pass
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
    """規則式要點：3–5 點；原文不足時明標「（原文要點不足）」不灌水。"""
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
        pts = ["（原文要點不足）"]
    elif len(pts) < min_points:
        # 明確標示，不以空泛句灌水
        last = pts[-1].rstrip("。")
        if "（原文要點不足）" not in last:
            pts[-1] = ensure_sentence_end(last + "（原文要點不足）")
    return pts


def _fit_point_len(p, max_len=88):
    """單點過長時在句讀處截成完整句（規格約80字，避免原始 ASR 長段拼接）。"""
    p = re.sub(r"\s+", " ", _strip_time_prefix(str(p or ""))).strip()
    if not p:
        return ""
    if len(p) <= max_len:
        return ensure_sentence_end(p)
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
    """LLM/規則式共用：要點整理成 3–5 點；不足明標、過多截到 5 點。"""
    if out is None:
        out = {}
    pts = []
    for p in out.get("points") or []:
        t = _strip_time_prefix(p)
        if not t:
            continue
        if not any(re.sub(r"\W", "", t) == re.sub(r"\W", "", x)
                   or t in x for x in pts):
            pts.append(t)
    # 超過 5 點：保留前 5 點（已按原文/重要度排序）
    pts = [q for q in (_fit_point_len(x) for x in pts) if q]
    if len(pts) > max_points:
        pts = pts[:max_points]
    # 少於 3 點：只有規則式才可由原文補完整句；LLM 不得用原始 ASR 補滿
    if fill_from_source and len(pts) < max_points and source:
        rendered = re.sub(r"\W", "", " ".join(pts))
        units = _source_units(source)
        ranked = sorted(enumerate(units),
                        key=lambda p: (-_score_unit(p[1], keywords), p[0]))
        kws = [str(k) for k in (keywords or []) if str(k).strip()]
        for allow_official in (False, True):
            for _i, u in ranked:
                if len(pts) >= max_points:
                    break
                if not allow_official and _OFFICIAL_CUE_RE.search(u):
                    continue
                if kws and not any(k in u for k in kws):
                    continue
                key = re.sub(r"\W", "", u)
                if not key or key in rendered or key in re.sub(
                        r"\W", "", " ".join(pts)):
                    continue
                # 不加入已有句子的重複片段
                if any(key in re.sub(r"\W", "", p) or
                       re.sub(r"\W", "", p) in key for p in pts):
                    continue
                pts.append(ensure_sentence_end(u))
                rendered += key
            if len(pts) >= min_points:
                break
    if not pts:
        pts = ["（原文要點不足）"]
    elif len(pts) < min_points:
        if not any("（原文要點不足）" in str(x) for x in pts):
            pts.append("（原文要點不足）")
        out["points_note"] = "原文要點不足"
    out["points"] = pts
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


def structure(text, keywords=None, timeout=180, officials=None, roster=None):
    global _last_gemini_fail, _last_ollama_fail
    off_list = officials
    if roster is not None and not off_list:
        off_list = getattr(roster, "officials", None)
    _last_gemini_fail = ""
    _last_ollama_fail = ""
    for source, fn in (("gemini", gemini_structure),
                       ("ollama", llm_structure)):
        try:
            out = fn(text, timeout=timeout,
                     officials=_format_officials(off_list, roster))
        except TypeError:
            # 測試 monkeypatch 的舊簽名 fn(text, timeout=...)
            try:
                out = fn(text, timeout=timeout)
            except TypeError:
                out = fn(text)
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
            "responders": rule_responders(text, officials=off_list, roster=roster),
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
            lines.append(head.rstrip())
            lines += ["  - " + ensure_sentence_end(p)
                      for p in r.get("points", [])]
    if s.get("fallback"):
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
            contents.append(bullet(head.rstrip(), bold=True))
            contents += [bullet(ensure_sentence_end(p), indent=True)
                         for p in r.get("points", [])]
    if s.get("fallback"):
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
        responders.append({
            "head": head.strip(),
            "points": [ensure_sentence_end(str(p).strip())
                       for p in (r.get("points") or []) if str(p).strip()],
        })
    return {"points": points, "responders": responders,
            "fallback": bool(s.get("fallback")),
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
    if sec["fallback"]:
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
