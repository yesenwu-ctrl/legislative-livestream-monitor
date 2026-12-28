"""006 殘留修復：跨卡數字矛盾偵測與歸屬證據格式化。

兩項功能都不改變原始逐字稿／卡片本文，只新增可稽核標記：
1. detect_cross_card_contradictions：
   (a) 同一會議、卡片主題關鍵詞有交集、相同數字，但方向詞相反
       （最低/最高、至少/至多、增加/減少…）
   (b) 同會議、同具體主題關鍵詞且與數字同句、同單位量級但數字不同
       （例 790萬 vs 480萬）
   → 兩卡都列「跨卡矛盾待核對」，附對方卡號、原文句與數字/方向詞。
2. 歸屬證據 basis：
   必須引用實際證據（姓名條命中時間、IVOD 發言名單、主席唱名原句），
   禁止「官員名冊職稱＋原文語意比對」這類罐頭模板。
"""
from __future__ import annotations

import json
import math
import re
from collections import defaultdict

# 方向相反詞組：同一組、不同極性才算矛盾。
DIRECTION_GROUPS = (
    ("最低", -1), ("最高", +1),
    ("至少", -1), ("至多", +1),
    ("下限", -1), ("上限", +1),
    ("最小", -1), ("最大", +1),
    ("最早", -1), ("最晚", +1),
    ("未滿", -1), ("超過", +1),
    ("以下", -1), ("以上", +1),
    ("減少", -1), ("增加", +1),
    ("降低", -1), ("提高", +1),
    ("調低", -1), ("調高", +1),
    ("延後", -1), ("提前", +1),
    ("刪減", -1), ("增列", +1),
)
_DIRECTION = {}
for _i, (_word, _pol) in enumerate(DIRECTION_GROUPS):
    # 每兩個詞一組
    _DIRECTION[_word] = (_i // 2, _pol)

_NUM_RE = re.compile(r"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)(?![\d])")
_CLAUSE_SPLIT = re.compile(r"[，,。；;！？!?\n、]")
_SENT_SPLIT = re.compile(r"(?<=[。！？!?\n])")


def _norm_number(raw: str) -> str:
    return raw.replace(",", "").strip()


def _norm_keyword(k: str) -> str:
    return re.sub(r"\s+", "", str(k or "")).strip().lower()


def _keywords_of(card: dict) -> set[str]:
    kws = card.get("keywords") or []
    if isinstance(kws, str):
        try:
            kws = json.loads(kws)
        except Exception:
            kws = [kws]
    return {_norm_keyword(k) for k in kws if _norm_keyword(k)}


def _iter_card_texts(card: dict):
    """逐筆產出 (part, text)；part 例如 '質詢重點1' 或 '回應主要:林宜敬1'。

    含摘要（summary）：跨卡矛盾常出現在摘要（例：790 萬只在 #7 摘要）。
    """
    pts = card.get("points") or []
    if isinstance(pts, str):
        try:
            pts = json.loads(pts)
        except Exception:
            pts = [pts]
    for i, p in enumerate(pts, 1):
        if str(p).strip():
            yield f"質詢重點{i}", str(p)
    resp = card.get("responders") or []
    if isinstance(resp, str):
        try:
            resp = json.loads(resp)
        except Exception:
            resp = []
    for r in resp:
        role = r.get("role", "")
        name = r.get("name", "")
        for i, p in enumerate(r.get("points") or [], 1):
            if str(p).strip():
                yield f"回應{role}:{name}{i}", str(p)
    summary = str(card.get("summary") or "").strip()
    if summary:
        yield "摘要", summary


def _sentence_around(text: str, pos: int) -> str:
    start = 0
    for m in re.finditer(r"[。！？!?\n]", text):
        if m.start() < pos:
            start = m.end()
        else:
            end = m.end()
            return text[start:end].strip()
    return text[start:].strip()


def extract_direction_number_claims(text: str) -> list[dict]:
    """抽出「方向詞＋數字」宣稱；回傳 number/direction/group/polarity/quote。"""
    claims: list[dict] = []
    text = str(text or "")
    for clause_m in re.finditer(r"[^，,。；;！？!?\n、]+", text):
        clause = clause_m.group(0)
        nums = list(_NUM_RE.finditer(clause))
        if not nums:
            continue
        for m in nums:
            number = _norm_number(m.group(1))
            # 在子句內找方向詞，取距離數字最近者
            best = None
            for dm in re.finditer(
                    "|".join(re.escape(w) for w, _ in
                             sorted(_DIRECTION.items(),
                                    key=lambda kv: -len(kv[0]))), clause):
                word = dm.group(0)
                dist = min(abs(dm.start() - m.end()),
                           abs(m.start() - dm.end()))
                # 方向詞和數字需在合理距離內，避免跨子句誤配
                if dist <= 12 and (best is None or dist < best[0]):
                    grp, pol = _DIRECTION[word]
                    best = (dist, word, grp, pol)
            if best is None:
                continue
            _dist, word, grp, pol = best
            abs_pos = clause_m.start() + m.start()
            unit_key, dimension, scale = "", "", ""
            for qm in _QUANT_RE.finditer(clause):
                if _norm_number(qm.group("num")) != number:
                    continue
                scale = qm.group("scale") or ""
                pct = qm.group("percent") or ""
                if pct == "％":
                    pct = "%"
                cur = qm.group("currency") or ""
                meas = qm.group("measure") or ""
                unit_key = _quant_unit_key(scale, pct, meas, cur)
                dimension = _quant_dimension(pct, cur, meas, scale)
                break
            claims.append({
                "number": number,
                "direction": word,
                "direction_group": grp,
                "polarity": pol,
                "unit_key": unit_key,
                "dimension": dimension,
                "scale": scale,
                "quote": _sentence_around(text, abs_pos) or clause.strip(),
            })
    return claims


_MONETARY_UNITS = ("美元", "美金", "日圓", "日元", "港元", "港幣", "歐元",
                   "英鎊", "人民幣", "新臺幣", "臺幣")
_COUNT_MEASURES = ("會員", "消費者", "用戶", "民眾", "業者", "企業", "店家",
                   "廠商", "委員", "版本", "步驟", "品牌", "輛", "台", "張",
                   "席", "份", "人", "筆", "件", "家", "個", "案", "次",
                   "項", "名", "字", "門", "所", "校", "戶", "顆", "套")
_QUANT_MEASURES = ("元", "塊") + tuple(
    sorted(set(_COUNT_MEASURES), key=len, reverse=True))
_CN_NUM_CHARS = "零〇一二兩三四五六七八九十百千萬億"
_CN_NUM_TOKEN = rf"[{_CN_NUM_CHARS}]+(?:[餘多][{_CN_NUM_CHARS}]*)*"
_QUANT_RE = re.compile(
    r"(?<![A-Za-z0-9.," + _CN_NUM_CHARS + r"餘多數幾])"
    r"(?P<num>\d[\d,]*(?:\.\d+)?|" + _CN_NUM_TOKEN + r")\s*"
    r"(?:(?P<scale>萬|億)\s*)?(?:(?P<percent>%|％)\s*)?"
    r"(?:(?P<currency>" + "|".join(_MONETARY_UNITS) + r")\s*)?"
    r"(?P<measure>" + "|".join(_QUANT_MEASURES) + r")?")
_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3,
              "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_SMALL_UNITS = {"十": 10, "百": 100, "千": 1000}


def _cn_number_value(token: str):
    """中文數字轉阿拉伯數值（支援十／百／千／萬／億與「餘／多」概數）。"""
    s = str(token or "")
    for approx in ("餘", "多"):
        s = s.replace(approx, "")
    if not s:
        return None
    total = 0
    section = 0
    number = 0
    for ch in s:
        if ch in _CN_DIGITS:
            number = _CN_DIGITS[ch]
        elif ch in _CN_SMALL_UNITS:
            unit = _CN_SMALL_UNITS[ch]
            if number == 0:
                number = 1
            section += number * unit
            number = 0
        elif ch == "萬":
            section = section + number
            if section == 0:
                section = 1
            total += section * 10000
            section = 0
            number = 0
        elif ch == "億":
            section = section + number
            if section == 0:
                section = 1
            total = (total + section) * 100000000
            section = 0
            number = 0
        else:
            return None
    return total + section + number


def _cn_claim_parts(token: str, value):
    """回傳 (number, scale)：例「七百九十餘萬」→ ("790", "萬")。"""
    scale = ""
    if "億" in token and value >= 100000000:
        scale = "億"
        coef = value / 100000000
    elif "萬" in token:
        scale = "萬"
        coef = value / 10000
    else:
        coef = float(value)
    if abs(coef - round(coef)) < 1e-9:
        number = str(int(round(coef)))
    else:
        number = ("%.6f" % coef).rstrip("0").rstrip(".")
    return number, scale
# 機關／程序泛用詞與廣泛議題詞：不得只靠這些字就把不同卡的不同數字當同主題矛盾
_GENERIC_TOPIC_KEYWORDS = {
    "數位發展部", "數位部", "數發部", "數位產業署", "數產署", "資通安全署",
    "資安署", "交通部", "交通委員會", "立法院", "行政院", "公共工程委員會",
    "工程會", "國家通訊傳播委員會", "ncc", "經濟部", "國發會", "國科會",
    "預算", "質詢", "質詢重點", "回應", "報告", "會議", "政策", "法案",
    "打詐", "反詐", "詐騙", "詐騙廣告下架", "主權ai", "人工智慧", "ai",
    "電子商務", "第三方支付", "資安", "數位轉型", "創新", "研發", "補助",
    "輔導", "新創", "中小微企業", "人才", "人才培育", "人才培訓", "教育",
    "產業", "平臺", "平台", "網路詐騙通報查詢網", "遊戲產業", "軟體產業",
}
_SCALE_MULT = {"": 1.0, "萬": 10000.0, "億": 100000000.0}


def _quant_dimension(percent: str, currency: str, measure: str,
                     scale: str = "") -> str:
    if percent:
        return "percent"
    if currency or measure in ("元", "塊"):
        return "money"
    if measure in _COUNT_MEASURES:
        return "count"
    if scale:
        return "unspecified"
    return ""


def _quant_unit_key(scale: str, percent: str, measure: str,
                    currency: str = "") -> str:
    """同單位同量級鍵：百分比／金額（含幣別）／數量分維度，且保留量級。

    不同維度（例如 100 萬次 vs 30 萬元）或不同幣別（元 vs 美元）不得配對；
    相同量級（萬 vs 億）也不得混配。無單位／無量級者回空字串不配。
    """
    dim = _quant_dimension(percent, currency, measure, scale)
    if not dim:
        return ""
    if dim == "percent":
        return "%" if not scale else f"%:{scale}"
    if dim == "money":
        cur = currency or (measure if measure in ("元", "塊") else "元")
        if cur in ("臺幣", "新臺幣"):
            cur = "元"
        return f"money:{cur}:{scale}"
    if dim == "unspecified":
        return f"unspecified:{scale}"
    return f"count:{scale}"


def _claim_display(number: str, scale: str, percent: str,
                   measure: str, currency: str = "") -> str:
    if percent:
        return number + "%"
    if currency:
        return number + (scale or "") + currency
    return number + (scale or "") + (measure or "")


_CLAUSE_REF_RE = re.compile(
    r"^\s*(?:該|此|其|這|上述|前述|前揭|其中|同樣|平臺|平台|會員|消費者|用戶)")
_TOPIC_SEP_RE = re.compile(
    r"以及|還有|另有|加上|再者|及|與|和|、|另|[，,；;]")


def _topic_clauses(sentence: str):
    """把句子切成主題子句：標點與並列連接詞（及／與／和／、…）皆視為
    另一主體起點，避免同子句後段他案數字繼承前段主題關鍵詞。"""
    out, last = [], 0
    for m in _TOPIC_SEP_RE.finditer(sentence):
        if m.start() > last:
            out.append((last, m.start(), sentence[last:m.start()]))
        last = m.end()
    if last < len(sentence):
        out.append((last, len(sentence), sentence[last:]))
    return out


def _specific_topic_keywords(card: dict, sentence: str,
                             num_start: int = 0) -> set[str]:
    """卡片的具體主題關鍵詞中，實際與該數字同子句者（避免泛機關詞與
    同句他案數字誤配，例：91APP 480萬會員及易遊網70萬人）。"""
    clauses = _topic_clauses(sentence)
    if not clauses:
        return set()
    ci = 0
    for i, (s, e, _txt) in enumerate(clauses):
        if s <= num_start < e or (num_start == len(sentence)
                                  and e == len(sentence)):
            ci = i
            break
    cs, _ce, cur = clauses[ci]
    kws = list(_keywords_of(card))

    def in_text(k, text):
        tn = _norm_keyword(text)
        return k in tn

    out = {k for k in kws if k and k not in _GENERIC_TOPIC_KEYWORDS
           and len(k) >= 2 and in_text(k, cur)}
    # 逗號後以「該平臺…」等指代延續時，可沿用前一子句的主題關鍵詞；
    # 但若新子句開頭是另一具名對象（例：易遊網），不得繼承。
    if not out and ci > 0:
        prefix = cur[:max(0, num_start - cs)]
        if _CLAUSE_REF_RE.match(prefix):
            prev = clauses[ci - 1][2]
            out = {k for k in kws if k and k not in _GENERIC_TOPIC_KEYWORDS
                   and len(k) >= 2 and in_text(k, prev)}
    return out


def extract_numeric_claims(card: dict, text: str,
                           part: str = "") -> list[dict]:
    """抽出「數字＋量級／單位」宣稱，並記錄同句的具體主題關鍵詞。"""
    raw = str(text or "")
    claims = []
    # 以句為單位，確保主題關鍵詞與數字在同句（零新增誤標）
    for sent_m in re.finditer(r"[^。！？!?\n]+[。！？!?]?", raw):
        sent = sent_m.group(0)
        for m in _QUANT_RE.finditer(sent):
            num_token = m.group("num")
            scale = m.group("scale") or ""
            percent = m.group("percent") or ""
            if percent == "％":
                percent = "%"
            measure = m.group("measure") or ""
            currency = m.group("currency") or ""
            if num_token and num_token[0] in _CN_NUM_CHARS:
                value = _cn_number_value(num_token)
                if value is None:
                    continue
                number_raw, cn_scale = _cn_claim_parts(num_token, value)
                scale = scale or cn_scale
                # 單一中文數字（一／二／三…）若無數級或百分比，易與「一案」
                # 等一般詞混淆；中文數只收十以上或概數／量級寫法。
                pure = "".join(ch for ch in num_token if ch not in "餘多")
                if (len(pure) == 1 and pure in "零〇一二兩三四五六七八九"
                        and not (scale or percent)):
                    continue
            else:
                number_raw = _norm_number(num_token)
                scale = scale or ""
            # 排除日期／時間量詞（月日年天週）與無單位純數字（除非有量級）
            if not (scale or percent or measure or currency):
                continue
            # 排除 91APP 這類英數專名內的數字
            end = m.end()
            if end < len(sent) and re.match(r"[A-Za-z]", sent[end]):
                continue
            # 日期 10月...、11月... 之類（月日年不在量詞清單，已自然排除）
            unit_key = _quant_unit_key(scale, percent, measure, currency)
            if not unit_key:
                continue
            local_kws = _specific_topic_keywords(card, sent, m.start())
            claims.append({
                "number": number_raw,
                "scale": scale,
                "percent": percent,
                "measure": measure,
                "currency": currency,
                "dimension": _quant_dimension(percent, currency, measure, scale),
                "unit_key": unit_key,
                "display": _claim_display(number_raw, scale, percent,
                                          measure, currency),
                "quote": _sentence_around(raw, sent_m.start()).strip()
                         or sent.strip(),
                "local_keywords": local_kws,
                "via_fallback": False,
                "part": part,
            })
    return claims


def _detect_different_number_findings(card_infos) -> list[dict]:
    """同會議、同具體主題關鍵詞（且與雙方數字同句）、同單位量級但數字不同
    → 兩卡都標「跨卡矛盾待核對」。"""
    claims = []
    for ci in card_infos:
        card_kws = {k for k in _keywords_of(ci["raw"])
                    if k and k not in _GENERIC_TOPIC_KEYWORDS
                    and len(k) >= 2}
        card_claims = []
        for part, text in _iter_card_texts(ci["raw"]):
            for cl in extract_numeric_claims(ci["raw"], text, part):
                card_claims.append({**cl, "card_id": ci["id"],
                                    "case": ci["case"],
                                    "member": ci["member"]})
        # 摘要／重點若未在數字同子句寫出卡片具體主題詞（LLM 改寫成
        # 「網路拍賣平臺」等描述），對「該卡完全沒有被任何數字 claim
        # 明確錨定」的具體關鍵詞回退使用卡片主題；已錨定的關鍵詞不得
        # 外溢到同卡其他數字（避免 91APP 480萬與同卡罰則 1500 萬誤配）。
        anchored = set()
        for c in card_claims:
            anchored |= set(c["local_keywords"]) & card_kws
        fallback = card_kws - anchored
        for c in card_claims:
            if not c["local_keywords"] and fallback:
                c["local_keywords"] = set(fallback)
                c["via_fallback"] = True
            claims.append(c)
    findings, seen = [], set()
    for i, a in enumerate(claims):
        for b in claims[i + 1:]:
            if a["card_id"] == b["card_id"] or a["case"] != b["case"]:
                continue
            if not a["unit_key"] or a["unit_key"] != b["unit_key"]:
                continue
            # 無明確單位（只有量級）＝信心不足，不配對
            if a.get("dimension") in ("", "unspecified") or \
                    b.get("dimension") in ("", "unspecified"):
                continue
            # 兩邊都靠未錨定卡片主題回退＝信心不足，不標
            if a.get("via_fallback") and b.get("via_fallback"):
                continue
            try:
                va = float(a["number"])
                vb = float(b["number"])
                if va == vb:
                    continue
                ratio = max(abs(va), abs(vb)) / max(1e-9, min(abs(va), abs(vb)))
                if ratio > 10.0:
                    continue
                exp_a = math.floor(math.log10(abs(va) * _SCALE_MULT.get(
                    a.get("scale") or "", 1.0))) if va else 0
                exp_b = math.floor(math.log10(abs(vb) * _SCALE_MULT.get(
                    b.get("scale") or "", 1.0))) if vb else 0
                if abs(exp_a - exp_b) > 1:
                    continue
            except Exception:
                if a["number"] == b["number"]:
                    continue
            shared = {k for k in (a["local_keywords"] & b["local_keywords"])
                      if k and k not in _GENERIC_TOPIC_KEYWORDS
                      and len(k) >= 2}
            if not shared:
                continue
            ca, cb = a["card_id"], b["card_id"]
            nums = sorted([a["number"], b["number"]])
            key = (tuple(sorted([str(ca), str(cb)])), tuple(nums),
                   tuple(sorted(shared)))
            if key in seen:
                continue
            seen.add(key)
            confidence = 1.0 + (0.25 if a["unit_key"] == b["unit_key"] else 0)
            if a.get("measure") and a.get("measure") == b.get("measure"):
                confidence += 0.25
            findings.append({
                "kind": "different_number",
                "case": a["case"],
                "number": a["display"],
                "number_a": a["display"],
                "number_b": b["display"],
                "shared_keywords": sorted(shared),
                "confidence": confidence,
                "card_a_id": ca,
                "card_a_member": a["member"],
                "card_a_part": a["part"],
                "card_a_direction": "",
                "card_a_quote": a["quote"],
                "card_b_id": cb,
                "card_b_member": b["member"],
                "card_b_part": b["part"],
                "card_b_direction": "",
                "card_b_quote": b["quote"],
                "status": "跨卡矛盾待核對",
            })
    return findings


def _as_cards(cards):
    out = []
    for idx, c in enumerate(cards or []):
        if not isinstance(c, dict):
            continue
        cid = c.get("id", c.get("card_id", idx + 1))
        out.append({
            "id": cid,
            "case": c.get("case", "headline"),
            "member": c.get("member", ""),
            "keywords": _keywords_of(c),
            "raw": c,
        })
    return out


def detect_cross_card_contradictions(cards) -> list[dict]:
    """跨卡比對：同會議、同主題關鍵詞、同數字、方向詞相反。

    cards: [{id, case, member, keywords, points, responders}, ...]
    return: findings list，每筆包含雙方卡號、委員、原文句、方向詞與共同關鍵詞。
    """
    card_infos = _as_cards(cards)
    claims = []
    for ci in card_infos:
        for part, text in _iter_card_texts(ci["raw"]):
            for cl in extract_direction_number_claims(text):
                claims.append({**cl, "card_id": ci["id"],
                               "case": ci["case"],
                               "member": ci["member"],
                               "keywords": ci["keywords"],
                               "part": part})

    findings = []
    seen = set()
    for i, a in enumerate(claims):
        for b in claims[i + 1:]:
            if a["card_id"] == b["card_id"]:
                continue
            if a["case"] != b["case"]:
                continue
            shared = {k for k in (a["keywords"] & b["keywords"])
                      if k and k not in _GENERIC_TOPIC_KEYWORDS
                      and len(k) >= 2}
            if not shared:
                continue
            if a["number"] != b["number"]:
                continue
            if a.get("unit_key") and b.get("unit_key") and \
                    a["unit_key"] != b["unit_key"]:
                continue
            if a["direction_group"] != b["direction_group"]:
                continue
            if a["polarity"] == b["polarity"]:
                continue
            # 正規化避免同句重複配對
            ca, cb = a["card_id"], b["card_id"]
            key = tuple(sorted([str(ca), str(cb)])) + (
                a["number"], a["direction"], b["direction"],
                a["quote"], b["quote"])
            if key in seen:
                continue
            seen.add(key)
            findings.append({
                "kind": "direction",
                "case": a["case"],
                "number": a["number"],
                "shared_keywords": sorted(shared),
                "card_a_id": ca,
                "card_a_member": a["member"],
                "card_a_part": a["part"],
                "card_a_direction": a["direction"],
                "card_a_quote": a["quote"],
                "card_b_id": cb,
                "card_b_member": b["member"],
                "card_b_part": b["part"],
                "card_b_direction": b["direction"],
                "card_b_quote": b["quote"],
                "status": "跨卡矛盾待核對",
            })
    # 010：同主題不同數字（例 790萬 vs 480萬）也要標待核對
    findings.extend(_detect_different_number_findings(card_infos))
    # 019：每卡最多標 2 組；依信心排序後貪婪挑選
    findings.sort(key=lambda f: -float(f.get("confidence") or 0))
    limited, counts = [], {}
    for f in findings:
        ids = [f.get("card_a_id"), f.get("card_b_id")]
        if any(counts.get(x, 0) >= 2 for x in ids):
            continue
        limited.append(f)
        for x in ids:
            counts[x] = counts.get(x, 0) + 1
    return limited


def cross_card_annotations(findings) -> dict:
    """把 findings 轉成每張卡要附的標記文字（列出對方卡號與原文句）。"""
    notes = defaultdict(list)
    for f in findings or []:
        a = (f["card_a_id"], f["card_a_member"], f["card_a_direction"],
             f["card_a_quote"])
        b = (f["card_b_id"], f["card_b_member"], f["card_b_direction"],
             f["card_b_quote"])
        if f.get("kind") == "different_number":
            na = f.get("number_a") or f.get("number")
            nb = f.get("number_b") or f.get("number")
            notes[f["card_a_id"]].append(
                f"跨卡矛盾待核對（同主題不同數字）：與 #{b[0]} {b[1]}"
                f"「{b[3]}」數字不一致（{na} vs {nb}；共同關鍵詞 "
                f"{'、'.join(f['shared_keywords'])}）")
            notes[f["card_b_id"]].append(
                f"跨卡矛盾待核對（同主題不同數字）：與 #{a[0]} {a[1]}"
                f"「{a[3]}」數字不一致（{nb} vs {na}；共同關鍵詞 "
                f"{'、'.join(f['shared_keywords'])}）")
            continue
        notes[f["card_a_id"]].append(
            f"跨卡矛盾待核對：與 #{b[0]} {b[1]}「{b[3]}」方向相反"
            f"（同數字 {f['number']}：{a[2]} vs {b[2]}；共同關鍵詞 "
            f"{'、'.join(f['shared_keywords'])}）")
        notes[f["card_b_id"]].append(
            f"跨卡矛盾待核對：與 #{a[0]} {a[1]}「{a[3]}」方向相反"
            f"（同數字 {f['number']}：{b[2]} vs {a[2]}；共同關鍵詞 "
            f"{'、'.join(f['shared_keywords'])}）")
    # 去重，且每卡最多 2 組
    return {k: list(dict.fromkeys(v))[:2] for k, v in notes.items()}


# ---- 歸屬證據 ---------------------------------------------------------

_TEMPLATE_BASIS_MARKERS = (
    "官員名冊職稱", "原文語意比對", "非循環引句", "官員名冊",
)


def format_attribution_basis(evidence: dict) -> str:
    """把實際證據格式化成 attribution_basis，禁止固定模板句。

    evidence dict:
      type == 'chair_rollcall': segment_id, quote, start_sec, end_sec?, source_sec?
      type == 'strip_hit': member, start_sec, end_sec, confirmed_sec?
      type == 'ivod_list': member, time_sec, status?, quote?
    """
    evidence = evidence or {}
    etype = evidence.get("type")
    if etype == "chair_rollcall":
        quote = str(evidence.get("quote") or "").strip()
        if not quote or not evidence.get("segment_id"):
            raise ValueError("主席唱名原句證據缺少 segment_id 或原文 quote")
        start = float(evidence.get("start_sec"))
        end = evidence.get("end_sec")
        basis = (f"主席唱名原句：seg{evidence['segment_id']}「{quote}」"
                 f"@{start:.3f}s")
        if end is not None:
            basis += f"–{float(end):.3f}s"
    elif etype == "strip_hit":
        member = str(evidence.get("member") or "").strip()
        start = float(evidence.get("start_sec"))
        end = float(evidence.get("end_sec"))
        if not member:
            raise ValueError("姓名條命中證據缺少委員名")
        basis = (f"姓名條命中：{member} {start:.3f}s–{end:.3f}s")
        if evidence.get("confirmed_sec") is not None:
            basis += (f"（連續 {float(evidence['confirmed_sec']):.0f} 秒"
                      f"一致）")
    elif etype == "ivod_list":
        member = str(evidence.get("member") or "").strip()
        t = float(evidence.get("time_sec"))
        if not member:
            raise ValueError("IVOD 名單證據缺少委員名")
        basis = f"IVOD發言名單：{member} 發言中 @{t:.3f}s"
        if evidence.get("quote"):
            basis += f"「{str(evidence['quote']).strip()}」"
    else:
        raise ValueError(f"不支援的歸屬證據類型：{etype!r}")
    if any(mark in basis for mark in _TEMPLATE_BASIS_MARKERS):
        raise ValueError("attribution_basis 不得使用固定模板句")
    src_sec = evidence.get("source_sec")
    src_seg = evidence.get("source_segment_id")
    if src_seg is not None and src_sec is not None:
        basis += f"；對應回應段 seg{src_seg}@{float(src_sec):.3f}s"
    return basis


_ROLE_SUFFIXES = ("副署長", "副司長", "副局長", "主任秘書", "署長", "部長",
                  "司長", "局長", "主委", "主任委員", "處長", "秘書長")


def _short_role(title: str) -> str:
    t = str(title or "").strip()
    for r in _ROLE_SUFFIXES:
        if t.endswith(r) or r in t:
            return r
    return t


def find_chair_rollcall(segments, responder_name: str, responder_title: str,
                        target_sec: float = 0.0, chair_name: str = ""):
    """從 segments 找出實際含受質詢人稱謂的唱名原句。

    segments: iterable of (id, start_sec, end_sec, member, text)
    回傳 evidence dict 或 None；優先短段、距離回合起點近、含明確「請」字，
    若提供 chair_name 則主席段優先。quote 取自實際逐字稿片段。
    """
    name = str(responder_name or "").strip()
    title = str(responder_title or "").strip()
    role = _short_role(title)
    surname = name[:1] if name else ""
    aliases = [a for a in (
        name,
        f"{surname}{role}" if surname and role else "",
        f"{surname}{role[-2:]}" if surname and len(role) >= 2 else "",
        role,
    ) if a]
    if title and title not in aliases:
        aliases.append(title)
    if not aliases:
        return None
    # 長字串優先比對
    aliases = sorted(set(aliases), key=len, reverse=True)
    alt = "|".join(re.escape(a) for a in aliases)
    cue_re = re.compile(rf"(?:請|有請|邀請|麻煩請|是不是請|是不是我們請)"
                        rf".{{0,18}}(?:{alt})")
    cands = []
    for sid, ss, se, sm, txt in segments or []:
        txt = str(txt or "")
        if not any(a in txt for a in aliases):
            continue
        m = cue_re.search(txt)
        if not m:
            # 允許被動稱呼，但需離「請」不遠
            am = re.search(alt, txt)
            if not am or not re.search(r"請", txt[max(0, am.start() - 12):
                                                   am.end() + 8]):
                continue
            quote = txt[max(0, am.start() - 16):am.end() + 16].strip()
        else:
            # 取從「請」到稱謂後約 8 字，保留原句片段
            start_m = max(0, m.start())
            end_m = min(len(txt), m.end() + 8)
            quote = txt[start_m:end_m]
        quote = quote.strip(" ，,。；;")
        dur = float(se) - float(ss)
        dist = abs(float(ss) - float(target_sec)) if target_sec else 0.0
        # 太遠的段落不當主要證據（除非沒有近的）
        far_penalty = 0.0 if (not target_sec or dist <= 180.0) else 1000.0
        chair_bonus = 0.0 if (chair_name and sm == chair_name) else 5.0
        score = far_penalty + (0.0 if chair_bonus == 0.0 else 3.0) \
            + dur + dist * 0.25
        cands.append((score, dur, dist, {
            "type": "chair_rollcall",
            "segment_id": sid,
            "quote": quote,
            "start_sec": float(ss),
            "end_sec": float(se),
        }))
    if not cands:
        return None
    cands.sort(key=lambda x: (x[0], x[1], x[2]))
    return cands[0][3]


def validate_attribution_basis(basis: str) -> bool:
    """檢查 basis 是否引用實際證據且非罐頭模板。"""
    b = str(basis or "")
    if not b:
        return False
    if any(mark in b for mark in _TEMPLATE_BASIS_MARKERS):
        return False
    return any(mark in b for mark in
               ("主席唱名原句：", "姓名條命中：", "IVOD發言名單："))
