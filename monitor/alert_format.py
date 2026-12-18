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

def llm_structure(text, timeout=180, officials=None):
    prompt = PROMPT.replace("{officials}", _format_officials(officials))
    payload = json.dumps({"model": OLLAMA_MODEL, "prompt": prompt + text[:8000],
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
    summary = _tw(str(out.get("summary") or "")).strip()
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
    hm = _HANDOVER_RE.search(t)
    if hm:
        title = hm.group("title")
        # 職稱越長越精確（副署長 > 署長；副部長 > 部長）
        cands = [r for r in recs if r["title"] == title]
        if not cands:
            cands = [r for r in recs if r["title"].endswith(title)
                     or title.endswith(r["title"])]
        # 同名職稱多人（例：署長）→ 用交接語前文出現的部會名消歧
        if len(cands) > 1:
            window = t[max(0, hm.start() - 30):hm.end() + 8]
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
                pre = t[:hm.start()]
                tss = _TS_RE.findall(pre)
                ts = tss[-1] if tss else ""
                cue = hm.group(0)
                # 擷取較短原話
                short = ""
                for pat in (r"請[^。；！？，,]{0,16}?(?:副部長|副署長|副司長|副局長|副主委|主任秘書|主秘|次長|部長|署長|司長|局長|組長)[^。；！？，,]{0,8}?(?:說明|回答|報告|補充|答覆)?",
                            ):
                    mm = re.search(pat, cue)
                    if mm:
                        short = mm.group(0)
                reason = f"原文「{short or cue}」後接手（規則式）"
                note = (f"{ts} " if ts else "") + reason
                handover = (rec, note)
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
            if re.search(r"跟委員報告|報告委員|謝謝委員|委員指教|本署|本部|我們會|我們已經|進行|調查|說明", sent):
                if len(sent) >= 12 and "請副署長" not in sent:
                    pts.append(ensure_sentence_end(sent[:100]))
            if len(pts) >= 2:
                break
        out.append({"role": "主要", "name": main["name"],
                    "title": main["title"], "note": "", "points": pts})
    if handover is not None:
        rec, note = handover
        if main is None or rec["name"] != main["name"]:
            pts = []
            sents = [x.strip() for x in re.split(r"[。！？!?\n]+", t) if x.strip()]
            # 交接語之後的第一句回應
            after = t[hm.start():] if hm else t
            for sent in re.split(r"[。！？!?\n]+", after):
                s2 = sent.strip()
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
    # 若 LLM 沒給回應，或沒有主要 → 用規則式補齊（實際產出主要／輔助）
    if not out.get("responders"):
        out["responders"] = rule
    else:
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
    # 若 LLM 完全沒回應點數，從規則式補
    for r in out.get("responders") or []:
        if not r.get("points"):
            rc = next((x for x in rule if x["name"] == r.get("name")), None)
            if rc and rc.get("points"):
                r["points"] = rc["points"]
    # 頂層 points 不可空（至少規則摘錄）
    if not out.get("points"):
        from .extract import excerpt
        out["points"] = [excerpt(text) or ensure_sentence_end(text[:120])]
    # 關鍵事實不遺失：原文日期/數量 token 若 LLM 分點漏掉，補一條原文句
    try:
        out["points"] = ensure_key_facts(out, text,
                                          focus_keywords=focus_keywords or [])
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

    只補原文句子、不改寫、不新增事實；卡在 5 點內（必要時併入最後一點）。
    有 focus_keywords 時，優先只補含這些主題詞的句子（避免塞入無關數字句）。
    """
    src = _strip_ts(source)
    if not src:
        return out.get("points") or []
    focus = [str(k) for k in (focus_keywords or []) if str(k).strip()]
    # 議題/事件類通用詞也算 focus（例：10/19 資安調查句不含「91APP」三字）
    focus += ["資安", "駭客", "攻擊", "調查", "外洩", "個資", "資通", "公告"]
    pts = [_strip_ts(p) for p in (out.get("points") or []) if str(p).strip()]
    rendered = " ".join(pts) + " " + " ".join(
        " ".join(str(x) for x in (r.get("points") or []))
        for r in (out.get("responders") or [])) + " " + " ".join(
        f"{r.get('name','')}{r.get('title','')}{r.get('note','')}"
        for r in (out.get("responders") or []))
    rendered_norm = re.sub(r"\s+", "", rendered)
    missing = []
    for tok in _FACT_TOKEN_RE.findall(src):
        t = re.sub(r"\s+", "", tok)
        if not t or t in rendered_norm or t in missing:
            continue
        missing.append(t)
    if not missing:
        return pts
    # 找含缺少 token 的原文句（按句切，保留完整句）
    sents = [re.sub(r"\s+", "", re.sub(r"\[[0-9:]+\]", "", x)).strip()
             for x in re.split(r"[。！？!?\n]+", src) if x.strip()]
    picked = []
    for tok in missing:
        key = tok.rstrip("號日")
        candidates = []
        for sent in sents:
            norm_sent = re.sub(r"\s+", "", sent)
            if not (tok in norm_sent or (key and key in norm_sent)):
                continue
            if len(norm_sent) < 8:
                continue
            candidates.append(norm_sent)
        if focus:
            focused = [c for c in candidates
                       if any(k in c for k in focus)]
            if focused:
                candidates = focused
            else:
                continue
        if candidates:
            cand = ensure_sentence_end(candidates[0][:160])
            if cand not in picked:
                picked.append(cand)
        if len(picked) >= 2:
            break
    if not picked:
        return pts
    if len(pts) < max_points:
        pts.append(" ".join(picked[:1]))
    else:
        pts[-1] = ensure_sentence_end(pts[-1].rstrip("。") + "；" +
                                      picked[0].rstrip("。"))
    # 第二句必要事實若仍缺而還有空間或併入
    if len(picked) > 1:
        rest = " ".join(picked[1:])
        joined = " ".join(pts)
        if not any(re.sub(r"\s+", "", t) in re.sub(r"\s+", "", joined)
                   for t in missing[1:]):
            if len(pts) < max_points:
                pts.append(picked[1])
            else:
                pts[-1] = ensure_sentence_end(
                    pts[-1].rstrip("。") + "；" + picked[1].rstrip("。"))
    return pts


def structure(text, keywords=None, timeout=180, officials=None, roster=None):
    off_list = officials
    if roster is not None and not off_list:
        off_list = getattr(roster, "officials", None)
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
                _log_llm(f"摘錄來源：{source}")
                return cleaned
    _log_llm("摘錄來源：rule（Gemini／Ollama 皆失敗，退回規則式）")
    pts = [excerpt(text, keywords)]
    # 規則式也產分點：依句號切出最多 3 點（不吞原文）
    sents = [x.strip() for x in _SENT_SPLIT.split(text or "") if len(x.strip()) >= 12]
    if len(sents) >= 2:
        pts = [ensure_sentence_end(x[:120]) for x in sents[:3]]
    return {"summary": compose_summary(text, keywords),
            "points": pts, "responders": rule_responders(text, officials=off_list, roster=roster),
            "fallback": True, "source": "rule"}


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
            "fallback": bool(s.get("fallback"))}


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
