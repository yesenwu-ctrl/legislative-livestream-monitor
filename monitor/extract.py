"""規則式欄位抽取：委員 / 要求 / 期限（v6，LINE-SETUP.md §4-3 的三個「待核對」）。

設計原則：
- 純規則、零外部依賴、可測試；抽不到就回空字串（卡片顯示「待核對」），
  絕不猜測、不編造。
- 委員：以主席唱名（「請…委員發言」「接下來我們請 X委員發言」）為準，
  SpeakerTracker 跨段記住目前發言委員，直到下一次唱名。
  ASR 會把姓名聽錯（萬美玲→萬美林），抽到的是 ASR 字形，屬「待核對」性質，
  故回傳值加註 `*`？不 —— 保持原文，另在 UI 標記「待核對」由 caller 決定。
- 期限：只抓明確時間詞（兩週內／一個月內／3日內／年底前／本會期／
  12月31日前／115年X月X日前）；沒有就空字串。
- 要求：取含強制/要求動詞的句子（凍結、刪減、主決議、書面報告、提出、
  要求、檢討、說明、送交、回覆、限期），最多 60 字。
"""
from __future__ import annotations

import re

_CJK = r"\u4e00-\u9fff"

# 主席唱名 / 委員發言
_RE_NAME_SPEAK = re.compile(rf"([{_CJK}]{{2,4}})(?:委員|召委)"
                            rf"(?:發言|質詢|詢問|諮詢)")
_RE_NAME_INVITE = re.compile(rf"請(?:登記第[一二三四五六七八九十\d]+位)?"
                            rf"(?:委員|召委)?([{_CJK}]{{2,4}})(?:委員|召委)")
# 「有請提案人林楚英委員做提案說明」「首先請邱盈委員說明提案要旨」
_RE_NAME_INVITE_ROLE = re.compile(
    rf"(?:有請|請|邀請|麻煩)\s*"
    rf"(?:提案人|提案委員|提案說明(?:委員)?|報告人|說明人|報告委員|"
    rf"登記第[一二三四五六七八九十\d]+位(?:的)?(?:委員)?|下一位(?:委員)?)?\s*"
    rf"([{_CJK}]{{2,4}})\s*(?:委員|召委)")
_RE_CHAIR_NEXT = re.compile(
    rf"(?:接下來|現在|我們|要|接著|邀請|有請)[^，。]{{0,6}}?請\s*"
    rf"([{_CJK}]{{2,4}})(?:委員|召委)")
# 「請X召委」「X委員不在」「謝謝X委員的質詢」等
_RE_NAME_CALL = re.compile(rf"(?:請|謝謝|感謝)\s*([{_CJK}]{{2,4}})"
                           rf"(?:委員|召委)")
_RE_ABSENT = re.compile(rf"([{_CJK}]{{2,4}})(?:委員|召委)(?:不在|請假|缺席)")
_RE_NAME_SHORT = re.compile(
    rf"^(?:請|邀請|有請)\s*([{_CJK}]{{2,4}})(?:委員|召委)"
    rf"(?:諮詢|質詢|發言)?[。，,\s]*$")
_RE_NEXT_SPEAKER = re.compile(
    rf"下一位(?:登記發言)?的?委員\s*([{_CJK}]{{2,4}})(?:委員|召委)?")

_NAME_PREFIXES = ("接下來我們要請", "接下來我們請", "接下來請", "現在我們請",
                  "現在請", "我們要請", "我們請", "有請", "要請", "登記第",
                  "謝謝", "請", "邀請", "的", "跟", "為")

# 排除明顯不是人名的詞
_NAME_STOP = {"謝謝", "感謝", "多謝", "請問", "各位", "全體", "出席", "在場", "所有", "主席", "本次", "本案",
              "提案", "報告", "不分", "執政", "立法", "詢答", "質詢", "發言",
              "與會", "列席", "備詢", "書記", "議事", "工作", "專案", "研究",
              "第一位", "第二位", "第三位", "第四位", "第五位"}
# 名字含這些字樣一律不當人名（避免「問各位」「第一位」被抽出來）
_NAME_BAD_PARTS = ("各位", "委員", "第", "位", "主席", "報告", "發言", "質詢",
                   "會議", "程序", "臨時", "提案", "謝謝", "感謝", "請問")

# 期限
_DEADLINE_PATTERNS = [
    r"[0-9０-９一二兩三四五六七八九十半幾數]{1,3}(?:週|星期|個月|月|日|天)之?內",
    # 「給你一個禮拜的時間」「一週之內」→ 只取數量詞（不含「的時間」）
    r"[0-9０-９一二兩三四五六七八九十半幾數個]{1,3}(?:禮拜|週|星期|個月)(?=之內|的時間|時間內|內)",
    r"(?:今年|本|明|該)?年底(?:前|以前)?",
    r"(?:本|下|這|該|次)?會期(?:內|結束前)?",
    r"(?:下|下次|下一次)(?:次)?會議(?:前|以前)?",
    r"\d{1,2}月\d{1,2}日(?:[^，。；\s]{0,10})?前",
    r"(?:民國|中華民國)?(?:1[0-9]{2}|20[0-9]{2})年\d{1,2}月\d{1,2}日(?:前|以前)?",
    r"限期(?:提出|改善|回覆|說明)?",
    r"(?:本|下)週(?:前|以內)?",
    r"(?:明天|今日)(?:前|以內)?",
]
_DEADLINE_RE = re.compile("|".join(_DEADLINE_PATTERNS))

# 要求句
_DEMAND_WORDS = ("凍結", "刪減", "主決議", "書面報告", "限期", "提出", "要求",
                 "檢討", "說明", "送交", "回覆", "研議", "核減", "減列",
                 "專案報告", "承諾")
_STRONG_DEMAND = ("凍結", "刪減", "主決議", "書面報告", "限期", "專案報告",
                  "調查報告", "承諾", "核減", "減列", "送交")
_FILLER = ("那個", "這個", "就是", "然後", "那我們", "那，", "這個部分來講的話",
           "據我們瞭解應該", "我想請教一下", "請教一下")
_SENTENCE_SPLIT = re.compile(r"[，。；！？,;!?\n]+")
MAX_REQUEST = 60


def _clean_name(raw: str) -> str:
    """去掉唱名時黏在前面的動詞/助詞（請、謝謝、接下來我們請…）。"""
    name = raw or ""
    changed = True
    while changed:
        changed = False
        for prefix in _NAME_PREFIXES:
            if name.startswith(prefix) and len(name) > len(prefix):
                name = name[len(prefix):]
                changed = True
    return name


def _edit_distance(a: str, b: str, cutoff: int = 2) -> int:
    if abs(len(a) - len(b)) > cutoff:
        return cutoff + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (ca != cb)))
        if min(cur) > cutoff:
            return cutoff + 1
        prev = cur
    return prev[-1]


_PY_INIT_MERGE = {"zh": "z", "ch": "c", "sh": "s"}
# 台灣華語 r/l 混同（陳慶榮 → 陳清龍 的「榮/龍」）
_PY_INIT_EQ = {"r": "l"}
_PY_FINAL_MERGE = {"eng": "en", "ing": "in"}


def _py_syllables(name: str) -> list[str]:
    from pypinyin import lazy_pinyin
    return lazy_pinyin(name)


def _syll_confusable(a: str, b: str) -> bool:
    """台灣華語常見混音：zh/z、ch/c、sh/s；eng/en、ing/in。"""
    def norm(syl: str) -> str:
        if syl[:1] in _PY_INIT_EQ:
            syl = _PY_INIT_EQ[syl[:1]] + syl[1:]
        for ini, rep in _PY_INIT_MERGE.items():
            if syl.startswith(ini):
                syl = rep + syl[len(ini):]
                break
        for fin, rep in _PY_FINAL_MERGE.items():
            if syl.endswith(fin):
                syl = syl[: -len(fin)] + rep
        return syl
    return norm(a) == norm(b)


def _phonetic_ok(a: str, b: str) -> bool:
    try:
        pa, pb = _py_syllables(a), _py_syllables(b)
    except Exception:
        return False
    return (len(pa) == len(pb) and len(pa) > 0
            and all(_syll_confusable(x, y) for x, y in zip(pa, pb)))


class NameRoster:
    """立法院第 11 屆名冊（legislators.yaml）：把 ASR 聽錯的姓名校正回正式姓名。

    規則：先比對本委員會名單（距離 ≤2 且首字相同），再比對全體委員
    （距離 1；3 字名且首字相同可到 2）。同距離多個候選 → 不猜，維持原字。
    """

    def __init__(self, all_members: list[str],
                 committee_members: list[str] | None = None,
                 officials: list[str] | None = None):
        self.all_members = [n for n in (all_members or []) if n]
        self.committee_members = [n for n in (committee_members or []) if n]
        self.officials = [n for n in (officials or []) if n]
        # (部會, 職稱, 姓名)：主席唱名/介紹官員時用來解析「官員：姓名 職稱」
        self.official_roles: list[tuple[str, str, str]] = []
        self.chairs: list[str] = []
        self.chair: str = ""      # 本場會議主席全名（--chair／委員會名單）
        self.aliases: dict[str, str] = {}
        self.corrections: list[tuple[str, str]] = []

    @classmethod
    def load(cls, path, committee: str = "交通委員會"):
        import yaml
        from pathlib import Path
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        committee_map = data.get("committees") or {}
        officials = []
        official_roles = []
        for ministry, roles in (data.get("officials") or {}).items():
            if isinstance(roles, dict):
                for title, name in roles.items():
                    if not name:
                        continue
                    officials.append(str(name))
                    official_roles.append(
                        (str(ministry), str(title), str(name)))
        roster = cls(data.get("all_members") or [],
                     committee_map.get(committee) or [], officials)
        roster.official_roles = official_roles
        chairs_map = data.get("chairs") or {}
        roster.chairs = [str(x) for x in (chairs_map.get(committee) or [])
                         if x]
        roster.aliases = {str(k): str(v) for k, v in
                          (data.get("aliases") or {}).items()}
        return roster

    def correct(self, raw: str) -> str:
        name = (raw or "").strip()
        if not name:
            return ""
        if name in self.all_members or name in self.committee_members:
            return name
        if name in self.aliases:
            self.corrections.append((name, self.aliases[name]))
            return self.aliases[name]
        # 2026-12-15 P0-2：拼音（台灣華語混音）優先 + 委員會加權，
        # 避免「李坤哲→李坤城」這種距離近但非本會委員的錯配。
        # 例：李坤哲→李昆澤（本會、音近）、洪玉祥→洪毓祥（音同）、
        #     萬美林→萬美玲、洪夢凱→洪孟楷、徐務鬼→徐富癸、油耗→游顥。
        pool = set(self.committee_members) | set(self.all_members) | set(self.officials)
        scored: list[tuple[int, str]] = []
        for cand in pool:
            if not cand:
                continue
            if cand == name:
                return cand
            score = 0
            if _phonetic_ok(name, cand):
                score += 6
            if cand in self.committee_members:
                score += 1
            if cand in self.officials:
                score += 1
            if cand[0] == name[0]:
                dist = _edit_distance(name, cand, 2)
                if dist <= 1:
                    score += 2
                elif dist <= 2 and (len(name) >= 3 or len(cand) >= 3):
                    score += 1
            if score >= 3:
                scored.append((score, cand))
        if scored:
            scored.sort(reverse=True)
            if len(scored) == 1 or scored[0][0] > scored[1][0]:
                chosen = scored[0][1]
                if chosen != name:
                    self.corrections.append((name, chosen))
                return chosen
            return ""      # 同分多候選 → 不猜
        # 兩字頭銜式誤聽（例：邱盈 → 邱議瑩）：同姓且音節為名冊姓名
        # 的「子序列」（略過被吃掉的中間字），且全池唯一才採用，不硬猜。
        if len(name) == 2:
            try:
                nsyl = _py_syllables(name)
            except Exception:
                nsyl = []
            if len(nsyl) == 2 and nsyl[1]:
                pool2 = []
                for cand in (list(self.committee_members)
                             + list(self.all_members)):
                    if cand and cand not in pool2 and len(cand) >= 3:
                        pool2.append(cand)
                hits = []
                for cand in pool2:
                    try:
                        csyl = _py_syllables(cand)
                    except Exception:
                        continue
                    if (len(csyl) >= 3 and csyl[0] == nsyl[0]
                            and nsyl[1] in csyl[1:]):
                        hits.append(cand)
                if len(hits) == 1:
                    self.corrections.append((name, hits[0]))
                    return hits[0]
        # 拼音對不上時，退回「本委員會名單」的 edit distance ≤2（唯一者）
        if self.committee_members:
            near = [( _edit_distance(name, c, 2), c)
                    for c in self.committee_members
                    if c and c[0] == name[0]
                    and _edit_distance(name, c, 2) <= 2]
            if near:
                best = min(d for d, _ in near)
                top = [c for d, c in near if d == best]
                if len(top) == 1:
                    if top[0] != name:
                        self.corrections.append((name, top[0]))
                    return top[0]
                return ""
        if self.all_members or self.committee_members:
            return ""      # 名冊中查無此人 → 視為未辨識，不寫亂碼
        return name


_TITLE_SUFFIX = ("主任", "部長", "署長", "主委", "局長", "處長", "司長",
                 "院長", "秘書", "參事", "專委", "組長", "科長", "處長")


def _looks_like_person(name: str) -> bool:
    """排除「陳主任」「林部長」這種把職稱當名字的情況。"""
    return bool(name) and not any(name.endswith(t) for t in _TITLE_SUFFIX)


_INVITE_ANY_RE = re.compile(
    r"(?:有請|請|邀請|我們請|接下來請|現在請|接著請|麻煩)\s*"
    r"([\u4e00-\u9fff]{2,4}?)\s*(?:召集)?委員")
_SURNAME_INVITE_RE = re.compile(
    r"(?P<kind>非常感謝|有請|請|邀請|我們請|接下來請|現在請|接著請|謝謝|感謝)"
    r"\s*(?P<ch>[\u4e00-\u9fff])\s*委員(?![的之])")
_SURNAME_BAD = set("各位全在於所本該與次兩一男女沙發")
_BILL_TEXT_RE = re.compile(
    r"(第\s*[0-9一二三四五六七八九十百]+\s*條|本條例|本草案|修正草案|"
    r"行政院提案|委員.{1,10}等人提案|等人提案|修正動議|施行細則|章明)")
_BILL_DIALOG_RE = re.compile(
    r"本席|請教|請問|我想|我覺得|我認為|部長|署長|主委|次長|主任委員|"
    r"委員長|謝謝主席|主席好|發言|提案人|說明|意見")


def is_bill_reading(text: str) -> bool:
    """主席／議事人員朗讀法條或提案（條文檢視）：無人稱對話線索。"""
    t = text or ""
    return bool(_BILL_TEXT_RE.search(t)) and not _BILL_DIALOG_RE.search(t)


class SpeakerTracker:
    """跨段追蹤目前發言的委員（以主席唱名為準，可用名冊校正）。"""

    def __init__(self, roster: "NameRoster | None" = None) -> None:
        self.member = ""
        self.roster = roster
        self.chair = (getattr(roster, "chair", "") or "") if roster else ""
        self.raw_member = ""
        self.chair_intro = False   # 主席介紹在場委員/列席官員的段落中
        self.just_thanked: str | None = None  # 主席剛說「感謝X委員」→ 可回填未辨識段
        # 區分「主席主持」與「委員本人發言」：主席名字可能同時是委員（召委），
        # pipeline 靠這兩個旗標避免把主席議事段/官員報告混進委員卡。
        self.is_chair_turn = False
        self.official = ""         # 目前單獨發言的列席官員（如「龔明鑫 部長」）
        self.is_official_turn = False
        # v13 回合時間軸（P0-3）：turn_member = 本回合委員；turn_event = start/end
        self.turn_member = ""
        self.turn_event: str | None = None

    _INVITE_RE = None

    def _chair_label(self) -> str:
        """主席段顯示全名（有設定本場主席時）；未設定才退回「主席」。"""
        self.is_chair_turn = True
        self.is_official_turn = False
        return self.chair or "主席"

    def _official_label(self) -> str:
        self.is_chair_turn = False
        self.is_official_turn = True
        return f"官員：{self.official}"

    _OFFICIAL_TITLE_RE = re.compile(
        r"(副主任委員|主任委員|副部長|政務次長|常務次長|部長|次長|"
        r"副主委|主委|副署長|署長|副局長|局長|副處長|處長|副司長|司長|"
        r"主任秘書|主秘|副院長|院長|專門委員|專委|副總經理|執行秘書|"
        r"組長|科長)")

    def _handover_official(self, text: str, norm: str) -> str:
        """主席把發言權交給官員（請…部長/署長…報告/說明）→ 回傳官員標籤。

        只在主席式語句判斷：有「請/有請/邀請/麻煩」+ 職稱，且後面接
        「報告/說明/答覆/回答/補充/列席」；委員質詢中的「請部長說明」
        不在此切換（交由 self.member 分支維持委員回合）。
        """
        m = re.search(
            r"(?:現在請|接下來請|接下來有請|首先請|接著請|有請|邀請|麻煩|請)"
            r"[^，。；]{0,28}?"
            r"(?P<title>副主任委員|主任委員|副部長|政務次長|常務次長|部長|"
            r"次長|副主委|主委|副署長|署長|副局長|局長|副處長|處長|副司長|"
            r"司長|主任秘書|主秘|副院長|院長|專門委員|專委|組長|科長)"
            r"[^，。；]{0,36}?"
            r"(?:報告|說明|答覆|回答|補充|列席|備詢)", text)
        if not m:
            return ""
        title = m.group("title")
        span = m.group(0)
        # 委員質詢句（「我想請部長說明」）不是主席交接
        if self.member and not re.search(r"報告|業務報告|進行報告", span):
            return ""
        if self.member and re.search(r"我想|請教|請問|是不是|嗎", text[:20]):
            return ""
        roles = list(getattr(self.roster, "official_roles", [])
                     if self.roster is not None else [])
        # 1) 部會 + 職稱完全對到名冊（經濟部部長 → 龔明鑫）
        for ministry, rtitle, name in roles:
            if rtitle == title and ministry and ministry in text:
                return f"{name} {title}"
        # 2) 姓名直接出現在字串（完整名冊姓名）
        for _ministry, rtitle, name in roles:
            if name and name in text:
                return f"{name} {rtitle}"
        # 3) 只對到職稱：同名冊唯一才用
        by_title = [r for r in roles if r[1] == title]
        if len(by_title) == 1:
            return f"{by_title[0][2]} {title}"
        # 4) 擷取職稱前後的姓名（X部長 / 部長X）
        pre = text[:text.find(title)]
        nm = re.search(rf"([{_CJK}]{{2,4}})\s*$", pre)
        raw = nm.group(1) if nm else ""
        # 職稱前若黏機關名（例「公共工程委員會陳金德」），取後 3 字並去機關尾字
        if len(raw) >= 3:
            tail = raw[-3:]
            if tail[0] in "部會署局院處":
                tail = tail[1:]
            if len(tail) >= 2:
                raw = tail
        if raw:
            raw = _clean_name(raw)
            if self.roster is not None:
                fixed = self.roster.correct(raw)
                if fixed:
                    return f"{fixed} {title}"
            if 2 <= len(raw) <= 4 and _looks_like_person(raw):
                return f"{raw} {title}"
        return title

    def _resolve_surname(self, ch: str) -> str:
        """姓氏唱名（請黃委員／謝謝楊委員）→ 委員會名單唯一者，否則待核。"""
        if self.roster is not None:
            cm = [m for m in (getattr(self.roster, "committee_members", []) or [])
                  if m.startswith(ch)]
            if len(cm) == 1:
                return cm[0]
            if not cm:
                am = [m for m in (getattr(self.roster, "all_members", []) or [])
                      if m.startswith(ch)]
                if len(am) == 1:
                    return am[0]
        return f"{ch}委員（待核）"

    def update(self, text: str) -> str:
        """回傳「這一段的委員」；主席/議事段回空字串（修正 2:33:54 誤掛
        王安祥的問題：委員致謝後即清空，主席宣讀決議不歸委員）。

        v13（P0-3）：加入回合時間軸（turn_member / turn_event）；
        「召集委員」正規化為「委員」，避免「邱若華召集委員」被切成
        「若華召集」；「委員不在/請假」直接結束回合。
        """
        self.turn_event = None
        self.is_chair_turn = False
        self.is_official_turn = False
        if not text:
            if self.member:
                return self.member
            if self.official:
                return self._official_label()
            return self._chair_label()
        norm = text.replace("召集委員", "委員").replace("召委", "委員")
        # 115/12/16 修復：同段多個唱名＋缺席（有請A委員不在…有請B委員）→
        # 逐個看「到下一唱名前的文字」是否含不在；最後一個未缺席者為新回合。
        invited = None
        absent_any = False
        _ms = list(_INVITE_ANY_RE.finditer(norm))
        for _i, _m in enumerate(_ms):
            nm = _clean_name(_m.group(1))
            if not (2 <= len(nm) <= 4) or nm in _NAME_STOP:
                continue
            if any(b in nm for b in _NAME_BAD_PARTS):
                continue
            _end = _ms[_i + 1].start() if _i + 1 < len(_ms) else len(norm)
            _tail = norm[_m.end():_end]
            if re.search(r"不在|請假|缺席", _tail):
                absent_any = True
                continue
            invited = nm
        if invited:
            new_member = (self.roster.correct(invited)
                          if self.roster is not None else invited)
            if new_member and _looks_like_person(new_member):
                if new_member != self.turn_member:
                    self.turn_event = "start"
                self.raw_member = invited
                self.member = new_member
                self.turn_member = new_member
                self.official = ""
                return self._chair_label()
        if absent_any or re.search(r"委員\S{0,6}(不在|請假|缺席)", norm):
            self.member = ""
            self.turn_member = ""
            self.turn_event = "end"
            self.official = ""
            return self._chair_label()
        if re.search(r"介紹.{0,4}(在場|列席|人員|委員|官員)|也介紹|介紹一下",
                     norm):
            self.chair_intro = True
        if self.chair_intro:
            # 介紹段結束訊號：委員發言/質詢/諮詢/說明、主席開場白、謝謝主席
            if (re.search(r"委員.{0,2}(發言|質詢|諮詢|說明)", text)
                    or re.search(r"^(?:主席各位|各位同仁|謝謝主席|本席)", norm)):
                self.chair_intro = False
            else:
                return self._chair_label()
        # 「X委員」單獨成段（主席唱名被 ASR 切成獨立短句，如「油耗委員」）
        m_short = re.fullmatch(rf"\s*([{_CJK}]{{2,4}})委員[，。]?\s*", norm)
        if m_short:
            nm = _clean_name(m_short.group(1))
            if (2 <= len(nm) <= 4 and nm not in _NAME_STOP
                    and not any(b in nm for b in _NAME_BAD_PARTS)):
                self.raw_member = nm
                self.member = (self.roster.correct(nm)
                               if self.roster is not None else nm)
                if self.member:
                    self.turn_member = self.member
                    self.turn_event = "start"
                    self.official = ""
                return self._chair_label()
        for pattern in (_RE_NAME_INVITE_ROLE, _RE_NAME_SPEAK,
                        _RE_NAME_INVITE, _RE_CHAIR_NEXT,
                        _RE_NAME_SHORT, _RE_NEXT_SPEAKER):
            found = None
            for match in pattern.finditer(norm):
                name = _clean_name(match.group(1))
                if not (2 <= len(name) <= 4) or name in _NAME_STOP:
                    continue
                if any(bad in name for bad in _NAME_BAD_PARTS):
                    continue
                found = name
                break
            if found:
                self.raw_member = found
                new_member = (self.roster.correct(found)
                              if self.roster is not None else found)
                if new_member and _looks_like_person(new_member):
                    if new_member != self.turn_member:
                        self.turn_event = "start"
                    self.member = new_member
                    self.turn_member = new_member
                    self.official = ""
                    return self._chair_label()   # 唱名段是主席說話，但 member 已記住委員
                # 有名冊但校正不到（同分/查無）→ 不沿用上一位委員，避免錯掛
                self.member = ""
                self.turn_member = ""
                self.official = ""
                return self._chair_label()
        # 寬鬆唱名：ASR 把「請邱若華召委發言」聽成「請邱樂華張偉發言」等，
        # 只要「請…(發言/質詢)」間的字串可由名冊校正回本會委員即採用。
        loose = re.search(r"(?:請|邀請|有請|接著有請|接下來請)[^，。]{0,8}?"
                          r"([\u4e00-\u9fff]{2,8})(?:發言|質詢|諮詢)", norm)
        if loose:
            cap = _clean_name(loose.group(1))
            for L in (4, 3, 2):
                if len(cap) < L:
                    continue
                cand = cap[:L]
                if cand in _NAME_STOP or any(b in cand for b in _NAME_BAD_PARTS):
                    continue
                fixed = (self.roster.correct(cand)
                         if self.roster is not None else "")
                pool = set(getattr(self.roster, "committee_members", []) or [])                     if self.roster is not None else set()
                if fixed and (not pool or fixed in pool):
                    if fixed != self.turn_member:
                        self.turn_event = "start"
                    self.raw_member = cand
                    self.member = fixed
                    self.turn_member = fixed
                    self.official = ""
                    return self._chair_label()
        sm = _SURNAME_INVITE_RE.search(norm)
        if sm and sm.group("ch") not in _SURNAME_BAD:
            _nm = self._resolve_surname(sm.group("ch"))
            if _nm:
                if sm.group("kind") in ("謝謝", "感謝", "非常感謝"):
                    self.just_thanked = _nm
                    self.member = ""
                    self.turn_member = ""
                    self.turn_event = "end"
                    return self._chair_label()
                self.raw_member = _nm
                if _nm != self.turn_member:
                    self.turn_event = "start"
                self.member = _nm
                self.turn_member = _nm
                self.official = ""
                return self._chair_label()
        thanks = re.search(
            rf"(?:謝謝|感謝|非常感謝|謝謝您)[，,\s]*(?:我們)?\s*"
            rf"([{_CJK}]{{2,4}})\s*(?:委員|召委)"
            rf"(?:的(?:質詢|發言|提醒|關心|指教|支持))?",
            norm)
        if thanks and thanks.group(1) not in _NAME_STOP:
            nm = _clean_name(thanks.group(1))
            if 2 <= len(nm) <= 4:
                self.just_thanked = (self.roster.correct(nm)
                                     if self.roster is not None else nm)
            self.member = ""
            self.turn_member = ""
            self.turn_event = "end"
            off = self._handover_official(text, norm)
            self.official = off
            return self._chair_label()
        # 主席感謝官員（謝謝部長/署長…）→ 官員報告結束，回到主席
        if re.search(r"(?:謝謝|感謝|非常感謝)\s*[^，。]{0,6}"
                     r"(?:部長|署長|主委|主任委員|局長|處長|司長|院長|"
                     r"副署長|副部長|次長)", norm):
            self.official = ""
            return self._chair_label()
        # 若目前是官員報告段：主席未完稿的內容文字續歸官員；
        # 只有明確回到議事/唱名/致謝才切回主席。
        if self.official:
            # 官員報告開場白（「主席 各位委員大家好」）仍屬官員報告，
            # 不得被「各位委員…好」主席字樣搶走。
            if (re.search(r"^(?:主席[\s，,]*)?各位(?:委員|同仁)", norm)
                    and not re.search(r"謝謝|散會|會議結束|宣讀|刊登公報",
                                      norm)):
                return self._official_label()
            chair_switch = bool(
                _CHAIR_ONLY_RE.search(norm)
                or re.search(r"刊登公報|委員詢答|合併詢答|詢答結束|"
                             r"謝謝.{0,6}(部長|署長)|請.{0,8}委員", norm))
            if not chair_switch:
                return self._official_label()
            self.official = ""
        if (_CHAIR_ONLY_RE.search(norm) or _CHAIR_SHORT_RE.match(norm.strip())
                or re.search(rf"登記第|(?:請問|請)各位委員|"
                             rf"請[^，。]{{0,8}}委員(?:發言|質詢|諮詢|報告)|"
                             rf"委員.{{0,2}}發言", norm)):
            return self._chair_label()
        # 主席請官員（有請／麻煩／我們請／邀請 部長、署長…）報告：
        # 進入官員報告段（後續段落標「官員：姓名 職稱」）；委員追問句
        # 「請署長說明」在 self.member 非空時不切換。
        # 有請X部長（無「報告」字樣）→ 主席請官員，不吃掉委員回合
        if re.search(r"(?:有請|麻煩|我們請|邀請).{0,10}"
                     r"(部長|署長|主委|局長|處長|司長|院長|主任委員)", norm) \
                and not re.search(r"報告", text):
            return self._chair_label()
        off = self._handover_official(text, norm)
        if off and not self.member:
            self.member = ""
            self.turn_member = ""
            self.turn_event = "end"
            self.official = off
            return self._chair_label()
        # 無唱名但明顯是機關業務報告（例：主席未唱名直接由主委報告）：
        # 歸官員報告，不列未辨識。
        if (not self.member and not self.official
                and re.search(r"主席.{0,6}各位委員|各位委員.{0,4}(?:大家)?早|"
                              r"應邀(?:列席)?(?:貴委員會)?報告|業務報告|"
                              r"施政報告|報告如下|跟大家報告|謹摘要", text)
                and not re.search(r"報告事項|宣讀|議事錄|決議|請問|請教|"
                                  r"本席|要求|凍結|刪減", text)):
            self.official = "報告"
            self.is_official_turn = True
            return self._official_label()
        # 法條／提案朗讀（條文檢視）：無人稱對話線索 → 主席／議事人員宣讀
        if is_bill_reading(norm):
            self.member = ""
            self.turn_member = ""
            self.official = ""
            return self._chair_label()
        # 官員回應段落：延用本回合委員（提醒要歸屬到提出質詢的委員）
        if self.member:
            return self.member
        # 沒有任何委員在台上：主席主持段（介紹/預算審查/決議）或無法辨識
        if re.search(r"介紹|署長|部長|主委|列席|預算審查|決議|宣讀|"
                     r"會議|謝謝大家|散會|司長|處長|局長|主秘|主任秘書|"
                     r"參事|副署長|副主委|議程|截止收件|師長|技正|科長|"
                     r"專委|參議|組長|主任", text):
            return self._chair_label()
        return "委員（未辨識）"


_CHAIR_ONLY_RE = re.compile(
    r"(宣讀|(?<!主)決議|改為主決議|保留送協商|照案通過|遵照辦理|"
    r"會議結束|散會|報告及.(詢|巡).答完畢|"
    r"討論事項|預算審查|請議事人員|列入紀錄|刊登報告|刊登公報|委員詢答|"
    r"登記.{0,2}諮詢|發言完畢|休息|繼續處理.*案|主席有請|"
    r"我們謝謝.{0,4}(部長|署長|主委|局長|處長|司長)|"
    r"各位委員.{0,4}(早安|早|好)|"
    r"委員.{0,2}(請假|不在|缺席))")
# 短句主席語（整段很短才判定，避免委員內文誤觸）
_CHAIR_SHORT_RE = re.compile(
    r"^(謝謝大家|謝謝|開會|休息|散會|宣讀|謝謝主席|"
    r".{0,6}議程.{0,10}|.{0,8}截止收件.{0,10}|"
    r"介紹.{0,10}|.{0,4}列席.{0,12})$")
_SUMMARY_SPLIT = re.compile(r"[，。；！？,;!?\n\s]+")
_SENT_SPLIT = re.compile(r"[。！？!?\n]+")


def summarize(text: str, keywords: list[str] | None = None,
              limit: int = 80) -> str:
    """1–2 句質詢重點摘錄：優先挑含關鍵詞或要求動詞的句子。

    v11 fix: 已加標點的文字（LLM punctuate）先依句切，挑整句回傳；
    無句號的 ASR 原文才退回舊的子句拼接。
    """
    if not text:
        return ""
    sentences = [s.strip() for s in _SENT_SPLIT.split(text) if s.strip()]
    if len(sentences) > 1:
        kws = [k for k in (keywords or []) if k]
        def _score(s):
            return (sum(2 for k in kws if k in s)
                    + sum(1 for w in _DEMAND_WORDS if w in s))
        best = max(enumerate(sentences), key=lambda p: (_score(p[1]), -p[0]))[1]
        if len(best) > limit:
            cut = best.rfind("，", 0, limit)
            best = best[:cut] if cut > limit // 2 else best[:limit]
            return best + "…"
        return best.rstrip("，、；：") + "。"
    pieces = [p.strip() for p in _SUMMARY_SPLIT.split(text) if p.strip()]
    if not pieces:
        return ""
    kws = [k for k in (keywords or []) if k]
    scored = []
    for i, piece in enumerate(pieces):
        if len(piece) < 6:
            continue
        score = sum(2 for k in kws if k in piece)
        score += sum(1 for w in _DEMAND_WORDS if w in piece)
        score -= 1 if i == 0 else 0
        scored.append((score, i, piece))
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = []
    for _score, i, piece in scored:
        if any(abs(i - j) <= 1 for j in
               (idx for _, idx, _ in
                [(0, i2, None) for i2 in
                 [i for i in range(len(pieces)) if pieces[i] in picked]])):
            pass
        picked.append(piece)
        if len("；".join(picked)) >= 40 or len(picked) == 2:
            break
    joined = "；".join(picked)
    out = joined[:limit]
    if len(joined) > limit:
        return out + "…"
    return out if out.endswith(("。", "！", "？", "…")) else out + "。"


_CONJ = ("但是", "不過", "所以", "因為", "如果", "另外", "然後", "而且",
         "我們", "你們", "他們", "那", "這", "就是", "現在", "今天")


def readable(text: str, max_len: int | None = None) -> str:
    """整理 ASR 文字供卡片顯示：去贅詞、壓空白、補句尾。
    不再逐字注入逗號（舊版把「據我們瞭解應該這個就是」切碎）。"""
    t = re.sub(r"\s+", "", (text or "").strip())
    for f in ("這個部分來講的話", "據我們瞭解應該", "那我們", "這個", "那個", "就是"):
        t = t.replace(f, "")
    t = re.sub(r"，{2,}", "，", t).strip("，、")
    if max_len and len(t) > max_len:
        cut = max(t.rfind("，", 0, max_len), t.rfind("。", 0, max_len))
        t = (t[:cut] if cut > max_len * 0.5 else t[:max_len]) + "…"
    elif t and not t.endswith(("。", "！", "？", "…")):
        t += "。"
    return t


def extract_deadline(text: str) -> str:
    """回傳第一個命中的期限字串，沒有就空字串。"""
    match = _DEADLINE_RE.search(text or "")
    return match.group(0) if match else ""


def extract_request(text: str, limit: int = 60) -> str:
    """只抽真正的「要求」：強動詞（凍結/書面報告/限期…）或弱動詞+期限。
    提問句（說明一下、有沒有…）不算要求，回空字串由卡片顯示「無」。"""
    if not text:
        return ""
    clauses = [c.strip(" ，。；！？、") for c in
               re.split(r"[，。；！？,;!?\n]", text) if c.strip()]
    picked = []
    for c in clauses:
        strong = any(w in c for w in _STRONG_DEMAND)
        weak = any(w in c for w in _DEMAND_WORDS) and bool(extract_deadline(c))
        if strong or weak:
            c = re.sub(r"^(那|然後|所以|因為|就是|這個|那個|其實|我想|我們|請)+", "", c)
            if c and len(c) <= limit:
                picked.append(c)
        if len("；".join(picked)) >= limit:
            break
    if not picked:
        return ""
    out = "；".join(picked)
    return out[:limit] + ("…" if len(out) > limit else "") + "。"


def excerpt(text: str, keywords: list[str] | None = None,
            limit: int = 90) -> str:
    """卡片引句：取含關鍵詞/數字的核心子句，去贅詞，不整段複製。"""
    if not text:
        return ""
    # ASR 常無標點：先依話語標記切子句，避免整段複製
    marked = re.sub(r"(目前|後來|因為|是不是請|謝謝委員|其實|另外|所以|但是|有沒有)",
                    r"，\1", text)
    clauses = [c.strip() for c in re.split(r"[，。；！？,;!?\n]", marked) if len(c.strip()) >= 6]
    if not clauses:
        return readable(text, limit)
    kws = keywords or []
    def score(c):
        return (sum(3 for k in kws if k in c)
                + (2 if re.search(r"\d", c) else 0)
                + sum(1 for w in _STRONG_DEMAND if w in c))
    ranked = sorted(clauses, key=lambda c: -score(c))
    picked = []
    for c in ranked:
        if score(c) <= 0 and picked:
            break
        picked.append(readable(c).rstrip("。"))
        if len("；".join(picked)) >= limit * 0.7 or len(picked) == 2:
            break
    joined = "；".join(picked)
    if len(joined) > limit:
        cut = joined[:limit]
        # 退到子句邊界，不留截斷殘字
        idx = max(cut.rfind("；"), cut.rfind("，"), cut.rfind("、"))
        joined = cut[:idx] if idx > limit * 0.4 else cut
    return joined.rstrip("；，、") + "。"


# 數字＋量詞護欄（2026-12-16 Breeze 實測「4,000 間」聽成「4,000 公」）：
# 數字後若接疑似量詞字但不成完整單位（如單獨「公」），回傳待核對 token。
_UNIT_NUM_RE = re.compile(r"(?<![\d.])(\d[\d,]*(?:\.\d+)?)\s*")
_UNIT_STARTS = set(
    "年月日天週小分秒歲成倍個位名人間件條項案次屆期場輪堂頁筆字句段章節"
    "款元塊萬億千百兆台輛艘架席所棟層樓坪度瓦噸斤克里頃升畝毫公之叉號"
    "版點刻時波局碼番折額票戶部機車班校院系村鄰路巷弄則篇本冊張片支把"
    "套組批群對雙副份箱袋包瓶杯顆粒滴卡又家平星歐瓩立美趴門")
_VALID_UNITS = tuple(sorted({
    "年", "年度", "月", "月份", "日", "天", "週", "週年", "星期", "小時",
    "時", "分鐘", "分", "秒", "秒鐘", "歲", "成", "倍", "個", "個月", "位",
    "名", "人", "人次", "家", "間", "件", "條", "項", "案", "次", "屆",
    "期", "場", "輪", "堂", "頁", "筆", "字", "句", "段", "章", "節", "款",
    "元", "塊", "萬元", "億元", "千元", "百元", "美元", "歐元", "日圓",
    "台", "輛", "艘", "架", "席", "所", "棟", "層", "樓", "坪", "度",
    "度電", "千瓦", "瓩", "瓦", "噸", "公噸", "公斤", "公克", "公釐",
    "公分", "公尺", "公里", "公頃", "公升", "公畝", "平方公里",
    "立方公尺", "百萬", "千萬", "萬", "千", "百", "億", "兆", "%", "％",
    "趴", "分之", "又", "號", "版", "點", "刻", "波", "局", "碼", "番",
    "折", "額", "票", "戶", "部", "門", "機", "車", "班", "校", "院",
    "系", "里", "村", "鄰", "路", "段", "巷", "弄", "則", "篇", "本",
    "冊", "張", "片", "支", "把", "套", "組", "批", "群", "對", "雙",
    "副", "份", "箱", "袋", "包", "瓶", "杯", "顆", "粒", "滴", "卡",
    "公車", "公寓", "公園",
}, key=len, reverse=True))


def _uncertain_unit_hits(text: str):
    for m in _UNIT_NUM_RE.finditer(text or ""):
        rest = text[m.end():m.end() + 8]
        if not rest or rest[0] in "%％":
            continue
        core = rest.lstrip("多幾餘來")
        if not core or core[0] not in _UNIT_STARTS:
            continue
        if any(core.startswith(u) for u in _VALID_UNITS):
            continue
        yield m.start(), m.end() + 1, m.group(1), rest[0]


def flag_uncertain_units(text: str) -> list[str]:
    """抓出「數字＋疑似被截斷量詞」的片段（如 4,000 公）供卡片標待核對。

    完整單位（公斤、間、件、%、個月…）不標；量詞字後接的不是單位
    而是其他詞（如「4,000 件事」開頭「件」本身是完整單位）也不標。
    """
    if not text:
        return []
    out: list[str] = []
    for _, _, num, ch in _uncertain_unit_hits(text):
        token = num + ch
        if token not in out:
            out.append(token)
    return out


def mask_uncertain_units(text: str) -> str:
    """把待核對的「數字＋截斷量詞」換成「數字〔單位待核對〕」再送 LLM，
    避免模型自行腦補單位（例如把「4,000 公」寫成「四千公頃」）。"""
    if not text:
        return text
    hits = list(_uncertain_unit_hits(text))
    for start, end, num, _ch in reversed(hits):
        text = text[:start] + num + "〔單位待核對〕" + text[end:]
    return text


def extract_fields(text: str, tracker: SpeakerTracker | None = None) -> dict:
    """一次抽三個欄位。tracker 會先更新（委員跨段持續）。"""
    member = tracker.update(text) if tracker is not None else ""
    return {"member": member,
            "request": extract_request(text),
            "deadline": extract_deadline(text)}
