"""嚴格局級案件狀態機（P0-2，2026-12-28）。

預算審查案件鍵 = (機關, 案號群組/單案)。五段狀態：
    chair_intro → member_proposal → agency_response → member_followup → chair_ruling(定案)

規則：
- 主席敘明案號（群組或單案）才開案；換群組／換機關強制收前案。
- 每欄位必須有證據（逐字稿 quote）；無證據不寫入。
- 只有達到 chair_ruling（主席裁示）或明確收案訊號（撤案／不處理／
  照案通過／保留送協商）才允許產生正式卡草案。
- 缺件檢查表：機關、案號、委員、建議數額、主席裁示、時間戳。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_CN = {"一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6,
       "七": 7, "八": 8, "九": 9, "十": 10}

RE_GROUP = re.compile(
    r"第?\s*([0-9一二三四五六七八九十百]+)\s*案?\s*"
    r"(?:[-~至到、,，]|到|至)\s*第?\s*([0-9一二三四五六七八九十百]+)\s*案")
RE_SINGLE = re.compile(r"第\s*([0-9一二三四五六七八九十百]+)\s*案")
RE_SKIP = re.compile(
    r"第?\s*([0-9一二三四五六七八九十百]+)\s*案[^。；\n]{0,24}"
    r"(?:委員不在|不在場|未出席|請假|不處理|跳過|略過)")
RE_WITHDRAW = re.compile(r"(?:第?\s*([0-9一二三四五六七八九十百]+)\s*案)?"
                         r"[^。；\n]{0,20}(?:撤案|撤回|同意撤)")
RE_PASS = re.compile(r"(?:照案通過|照列|無異議通過|照案)")
RE_KEEP = re.compile(r"(?:保留送協商|保留協商|送黨團協商|保留)")
RE_RULING_CUE = re.compile(
    r"(?:我們就|那我們就|本案|定案|就定案|裁示|決定|處理完畢|"
    r"報告後始得動支|始得動支|解凍|凍結\s?\d|減列\s?\d|科目.{0,6}自行調整|"
    r"其他.{0,6}(?:個|)案|其餘.{0,6}(?:個|)案|併案凍結|合併凍結|並按凍結|"
    r"併案處理|遵照辦理|照案通過|修正通過)")


def cn_num(x: str) -> int:
    if x.isdigit():
        return int(x)
    if x in _CN:
        return _CN[x]
    if x.startswith("十") and len(x) == 2:
        return 10 + _CN.get(x[1], 0)
    if x.endswith("十") and len(x) == 2:
        return _CN.get(x[0], 0) * 10
    return 0


def parse_case_group(text: str) -> tuple[str, list[str]] | None:
    """主席敘明案號範圍 → (群組標籤, 案號列表)。"""
    m = RE_GROUP.search(text or "")
    if m:
        a, b = cn_num(m.group(1)), cn_num(m.group(2))
        if 0 < a <= b <= 200:
            return f"{a}-{b}", [str(i) for i in range(a, b + 1)]
    return None


def parse_single_cases(text: str) -> list[str]:
    out: list[str] = []
    for m in RE_SINGLE.finditer(text or ""):
        n = str(cn_num(m.group(1)))
        if n != "0" and n not in out:
            out.append(n)
    return out


def detect_chair_intro(text: str, is_chair: bool) -> list[tuple[str, list[str]]]:
    """主席開案宣告：回傳 [(群組標籤, 案號列表)]，可多個。"""
    t = text or ""
    if not is_chair and not re.search(
            r"我們現在進行|我們來處理|我們繼續處理|現在進行第|"
            r"我們就看第|來看第|合併處理第", t):
        return []
    found: list[tuple[str, list[str]]] = []
    grp = parse_case_group(t)
    if grp:
        found.append(grp)
        singles = [n for n in parse_single_cases(t)
                   if n not in grp[1]]
        if singles:
            found.append(("、".join(singles), singles))
        return found
    singles = parse_single_cases(t)
    if singles:
        found.append(("、".join(singles[:4]), singles))
    return found


PHASES = ["chair_intro", "member_proposal", "agency_response",
          "member_followup", "chair_ruling"]


@dataclass
class StrictCase:
    agency: str
    group_label: str
    numbers: list[str]
    open_wall: float = 0.0
    open_sec: float = 0.0
    phase: str = "chair_intro"
    chair_intro_quote: str = ""
    members: list[str] = field(default_factory=list)
    member_quotes: dict = field(default_factory=dict)      # 委員 -> [quote]
    proposals: list[dict] = field(default_factory=list)   # {member,no,quote,amount}
    responses: list[dict] = field(default_factory=list)    # {who,quote}
    followups: list[dict] = field(default_factory=list)
    ruling_quote: str = ""
    ruling_action: str = ""      # 凍結/刪減/保留/撤案/不處理/照列/通過/修正通過
    ruling_amount: str = ""
    ruling_condition: str = ""   # 動支條件
    commitments: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    withdrawn: list[str] = field(default_factory=list)
    closed: bool = False
    closed_reason: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return (self.agency or "待確認", self.group_label)

    def checklist(self) -> dict[str, bool]:
        return {
            "機關": bool(self.agency),
            "案號": bool(self.numbers or self.group_label),
            "主席宣告": bool(self.chair_intro_quote),
            "委員": bool(self.members),
            "委員提案/質疑": bool(self.proposals),
            "機關回應": bool(self.responses) or self.phase == "chair_ruling",
            "主席裁示": bool(self.ruling_quote or self.ruling_action
                            or self.closed),
        }

    def ready_for_card(self) -> tuple[bool, list[str]]:
        ck = self.checklist()
        missing = [k for k, v in ck.items() if not v]
        # 機關回應允許缺（部分案主席直接裁示），其餘必備
        hard = [m for m in missing if m not in ("機關回應",)]
        return (not hard, missing)

    def advance(self, phase: str) -> None:
        i = PHASES.index(phase)
        if i > PHASES.index(self.phase):
            self.phase = phase

    def add_member(self, name: str, quote: str, t: float) -> None:
        if not name:
            return
        if name not in self.members:
            self.members.append(name)
        self.member_quotes.setdefault(name, []).append(quote)
        self.advance("member_proposal")


_AMT = r"[0-9,]+(?:\.[0-9]+)?\s*(?:億|萬|千|元)?|[0-9]+(?:\.[0-9]+)?\s*[%％]"
RE_AMOUNT = re.compile(r"(凍結|刪減|減列|核減)[^，。；\n]{0,10}?(%s)" % _AMT)
RE_CONDITION = re.compile(
    r"(?:[^，。；\n]{0,20}?報告(?:後|之後)?(?:始得)?(?:動支|解凍|凍止|凍制)|"
    r"經[^，。；\n]{0,12}同意後始得動支|始得動支|"
    r"[0-9一二三四五六七八九十]+\s*(?:個月|月|週|日|天)內[^，。；\n]{0,20})")


def parse_amounts(text: str) -> list[tuple[str, str]]:
    out = []
    for m in RE_AMOUNT.finditer(text or ""):
        out.append((m.group(1), re.sub(r"\s+", "", m.group(2))))
    return out


def parse_ruling(text: str) -> dict:
    t = text or ""
    out = {"quote": t[:160]}
    if RE_SKIP.search(t):
        m = RE_SKIP.search(t)
        out["action"] = "不處理"
        out["number"] = str(cn_num(m.group(1))) if m.group(1) else ""
    elif RE_WITHDRAW.search(t):
        out["action"] = "撤案"
        m = RE_WITHDRAW.search(t)
        out["number"] = str(cn_num(m.group(1))) if m and m.group(1) else ""
    elif RE_PASS.search(t):
        out["action"] = "照案通過"
    elif RE_KEEP.search(t) and "保留" in t:
        out["action"] = "保留送協商"
    amts = parse_amounts(t)
    acts = [f"{a}{v}" for a, v in amts]
    if acts:
        out["actions"] = acts            # 所有動作（減列4億、凍結10%…）
        if not out.get("action"):
            out["action"] = acts[-1].rstrip("0123456789.%億萬千元")
            out["amount"] = acts[-1][len(out["action"]):]
    mc = RE_CONDITION.search(t)
    if mc:
        cond = mc.group(0).strip()
        cond = re.sub(r"^[們我們請的就定案，。\s]+", "", cond)
        out["condition"] = cond
    return out


class StrictBudgetTracker:
    """以 (機關, 案號群組) 為鍵的嚴格狀態機；主席開案、裁示收案。"""

    def __init__(self, *, catalog=None, legislators: set | None = None,
                 target_agencies: list | None = None):
        self.catalog = catalog or {}
        self.legislators = legislators or set()
        self.target_agencies = list(target_agencies or [])
        self.active: StrictCase | None = None
        self.closed: list[StrictCase] = []
        self.gap_log: list[str] = []

    def _catalog_member(self, no: str) -> str:
        rec = (self.catalog.get("by_no") or {}).get(str(no)) or {}
        return rec.get("proposer") or ""

    def open_case(self, agency: str, label: str, numbers: list[str],
                  quote: str, t: float, wall: float) -> StrictCase:
        prev_members: list[str] = []
        if self.active is not None:
            prev_members = list(self.active.members)
            self.close_active(reason="換案／換群組", t=t)
        case = StrictCase(agency=agency, group_label=label, numbers=numbers,
                          chair_intro_quote=quote[:160],
                          open_sec=t, open_wall=wall)
        # 委員名單延續（預算審查同一批委員連續討論多群組）
        for m in prev_members:
            if m not in case.members:
                case.members.append(m)
        self.active = case
        # 預載提案委員（僅供提示，正式歸屬仍以唱名/唱名證據）
        for n in numbers:
            mem = self._catalog_member(n)
            if mem and mem not in case.members:
                case.members.append(mem)
        return case

    def close_active(self, reason: str, t: float) -> StrictCase | None:
        case = self.active
        self.active = None
        if case is None:
            return None
        case.closed = True
        case.closed_reason = reason
        self.closed.append(case)
        return case

    def feed(self, *, t: float, wall: float, text: str, member: str = "",
             is_chair: bool = False, agency_now: str = "") -> StrictCase | None:
        """回傳被裁示收案的 StrictCase（供產卡），否則 None。"""
        txt = (text or "").strip()
        if not txt:
            return None
        case = self.active
        # 主席開案／換案宣告
        intros = detect_chair_intro(txt, is_chair)
        if intros:
            key_changed = (case is None
                           or intros[0][0] != case.group_label
                           or (agency_now and case.agency != agency_now))
            if key_changed:
                prev_agency = case.agency if case else ""
                for label, nums in intros:
                    self.open_case(agency_now or prev_agency,
                                   label, nums, txt, t, wall)
                case = self.active
            # 換案宣告後第一個主席裁示句不覆蓋 intro
        if case is None:
            return None
        # 委員不在／撤案／保留／照列 → 逐號記錄
        m_skip = RE_SKIP.search(txt)
        if m_skip:
            n = str(cn_num(m_skip.group(1)))
            case.skipped.append({"no": n, "quote": txt[:120], "t": t})
            case.closed = True
            case.closed_reason = "委員不在／不處理"
            return self._maybe_ruling_close(case, t)
        m_wd = RE_WITHDRAW.search(txt)
        if m_wd:
            n = str(cn_num(m_wd.group(1))) if m_wd.group(1) else ""
            case.withdrawn.append({"no": n, "quote": txt[:120], "t": t})
            case.advance("chair_ruling")
        # 角色與階段
        if is_chair:
            if RE_RULING_CUE.search(txt):
                r = parse_ruling(txt)
                case.ruling_quote = r.get("quote", "")
                if r.get("actions"):
                    case.ruling_amount = "、".join(r["actions"])
                elif r.get("action"):
                    case.ruling_action = r["action"]
                    case.ruling_amount = r.get("amount", "")
                if r.get("condition"):
                    case.ruling_condition = r["condition"]
                if r.get("number"):
                    case.ruling_action = r["action"]
                case.advance("chair_ruling")
                # 群組裁示 → 定案（主席句含案號範圍語意或定案/併案關鍵詞）
                if re.search(r"(?:其他|其餘).{0,10}案|併案凍結|合併凍結|"
                             r"並按凍結|就定案|定案|處理完畢|"
                             r"減列\s?[0-9]|凍結\s?[0-9]", txt) and (
                        re.search(r"我們|本案|個案|併案|定案|處理", txt)):
                    return self._maybe_ruling_close(case, t)
        else:
            name = (member or "").strip()
            resp_cue = re.search(
                r"報告委員|跟委員報告|本署|本部|本會|說明如下|"
                r"署長|部長|主委|我們會|我們已經", txt)
            question = re.search(r"疑義|質疑|本席|提案|凍結|刪減|減列|"
                                 r"為什麼|要求|建議", txt)
            if name and name in self.legislators:
                case.add_member(name, txt[:160], t)
                nos = parse_single_cases(txt) or case.numbers[:1]
                amts = parse_amounts(txt)
                for no in nos:
                    amt = amts[-1] if amts else ("", "")
                    case.proposals.append({
                        "member": name, "no": no, "quote": txt[:160],
                        "amount": f"{amt[0]}{amt[1]}" if amt[0] else ""})
                case.advance("member_proposal")
            elif resp_cue and not question:
                case.responses.append({"who": name or "機關",
                                       "quote": txt[:160]})
                case.advance("agency_response")
            elif name:
                case.followups.append({"member": name, "quote": txt[:160]})
                case.advance("member_followup")
        return None

    def _maybe_ruling_close(self, case: StrictCase, t: float):
        ok, _missing = case.ready_for_card()
        # 已達裁示且主席已宣告、有案號 → 定案；缺件仍關案但保留 missing 供卡標記
        if case.chair_intro_quote and (case.numbers or case.group_label):
            if case.phase == "chair_ruling":
                return self.close_active(reason="主席裁示定案", t=t)
        return case

    def flush(self, t: float) -> list[StrictCase]:
        out = []
        if self.active is not None:
            c = self.close_active(reason="散會／串流結束", t=t)
            if c is not None:
                out.append(c)
        return out


def build_card_from_case(case: StrictCase, *, meeting: str,
                         video_url: str = "") -> tuple[str, list[str]]:
    """由 StrictCase 組卡文字；回傳 (gtext, checklist_missing)。"""
    ok, missing = case.ready_for_card()
    lines = [f"【預算審查】{meeting}｜{case.agency or '待確認'}｜"
             f"第{case.group_label}案",
             f"【主席宣告】{case.chair_intro_quote or '—'}"]
    if case.members:
        lines.append("【提案／發言委員】" + "、".join(case.members))
    if case.proposals:
        lines.append("【委員提案與質疑】")
        for p in case.proposals[:6]:
            lines.append(f"- {p['member']}（第{p['no']}案"
                         + (f"，{p['amount']}" if p.get("amount") else "")
                         + f"）：{p['quote'][:120]}")
    if case.responses:
        lines.append("【預算編列單位回應】")
        for r in case.responses[:4]:
            lines.append(f"- {r['who']}：{r['quote'][:120]}")
    if case.followups:
        lines.append("【委員後續意見】")
        for f in case.followups[:4]:
            lines.append(f"- {f['member']}：{f['quote'][:120]}")
    lines.append("【主席裁示】")
    ruling = (case.ruling_amount
              if case.ruling_amount and not case.ruling_action
              else case.ruling_action + (case.ruling_amount or ""))
    if case.ruling_condition:
        ruling += f"（{case.ruling_condition}）"
    lines.append(f"- {ruling or '—'}｜{case.ruling_quote[:120]}")
    if case.skipped:
        lines.append("【不處理】" + "、".join(
            f"第{x['no']}案（{x['quote'][:40]}）" for x in case.skipped))
    if case.withdrawn:
        lines.append("【撤案】" + "、".join(
            f"第{x['no']}案" if x['no'] else "（未指明案號）"
            for x in case.withdrawn))
    if case.commitments:
        lines.append("【承諾與期限】" + "；".join(case.commitments))
    if missing:
        lines.append("【缺件待補】" + "、".join(missing))
    lines.append(f"【時間】影片 {_fmt(case.open_sec)}｜模式 預算審查")
    lines.append("【來源】Breeze ASR＋規則式（主席裁示定案卡）")
    return "\n".join(lines), missing


def _fmt(sec: float) -> str:
    s = int(max(0.0, sec))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"
