"""委員會質詢模式：身分鎖定、角色分類、誤報雙門檻、機關名護欄與輪次對帳。

第一輪修法（2026-12-18）：
- 質詢者優先序：IVOD 即時名單 > 姓名條 60 秒持續一致 > 主席唱名。
  衝突保留兩方證據並標【不一致／待核對】，邊界保護帶不單獨用 IVOD 修正。
- 角色分類：委員 / 主席 / 官員 / 未辨識。只有委員（且非主席）可觸發質詢卡；
  主席、官員報告、程序段一律抑制並記錄理由。
- 誤報雙門檻：需同時滿足「角色=委員」與「機關／議題詞命中」。
- 機關名護欄：摘要／要點提到的機關名必須出現在原文或列席名單，
  否則刪除該處並標【機關名待核對：X】。
- 專名詞庫的泛用量詞（一個／一次）不列入校正，避免改寫原文語意。
"""
from __future__ import annotations

import re

from .ivod_speech import arbitrate_priority

UNKNOWN = ("", "主席", "委員（未辨識）", "未辨識", "待核對", "待核對（未辨識）")
SHORT_STRIP_FILL_READS = 3

# 常見主管機關（供機關名護欄與列席名單比對；來源：關鍵詞表＋立法院常用機關）
KNOWN_AGENCIES = (
    "數位發展部", "數位產業署", "數發部", "數產署", "資通安全署",
    "國家通訊傳播委員會", "NCC", "交通部", "經濟部", "國科會",
    "國家科學及技術委員會", "國家發展委員會", "國發會", "行政院",
    "立法院", "司法院", "考試院", "監察院", "衛福部", "衛生福利部",
    "外交部", "國防部", "財政部", "教育部", "文化部", "勞動部",
    "農業部", "環境部", "海洋委員會", "海委會", "金融監督管理委員會",
    "金管會", "公平交易委員會", "審計部", "主計總處", "人事行政總處",
    "國家運輸安全調查委員會", "運安會", "中央選舉委員會", "中選會",
)
_GENERIC_ENDS = ("本部", "本署", "本局", "該部", "該署", "各機關",
                 "行政機關", "主管機關", "全部", "內部", "外部", "局部",
                 "北部", "中部", "南部", "東部", "西部", "幹部")
_AGENCY_TAIL = re.compile(r"[\u4e00-\u9fff]{2,8}(?:部|署|局|委員會)")


class IdentityLock:
    """身分鎖定正式路徑的仲裁器（可在單元測試注入 mock 訊號）。"""

    def __init__(self, roster=None, ivod=None, strip=None, chair=""):
        self.roster = roster
        self.ivod = ivod
        self.strip = strip
        self.chair = chair or (getattr(roster, "chair", "") if roster else "")

    def _ivod_speaking(self, t):
        if self.ivod is None:
            return "", False
        try:
            if hasattr(self.ivod, "speaking_at"):
                name = self.ivod.speaking_at(t)
                boundary = (self.ivod.boundary_near(t)
                            if hasattr(self.ivod, "boundary_near") else False)
                return name or "", bool(boundary)
            if hasattr(self.ivod, "latest") and self.ivod.latest:
                return getattr(self.ivod.latest, "speaking", "") or "", False
        except Exception:
            return "", False
        return "", False

    def _strip_names(self, t):
        """回傳 (confirmed_60s, smoothed, respondent, degraded)。"""
        if self.strip is None:
            return "", "", "", False
        try:
            if hasattr(self.strip, "pair_at"):
                q_smooth, respondent, conf_q, _conf_r = self.strip.pair_at(t)
                degraded = (self.strip.aligner.degraded(
                    self.strip.aligner.to_yt(t))
                    if hasattr(self.strip, "aligner") else False)
                return conf_q or "", q_smooth or "", respondent or "", bool(degraded)
            if hasattr(self.strip, "confirmed_name"):
                name = self.strip.confirmed_name(t) or ""
                smooth = (self.strip.member_at(t)
                          if hasattr(self.strip, "member_at") else "")
                return name, smooth or "", "", False
        except Exception:
            return "", "", "", False
        return "", "", "", False

    def resolve(self, t: float, voice_member: str, text: str = ""):
        """回傳 (member, note, evidence_dict)。"""
        voice = (voice_member or "").strip()
        ivod_name, boundary = self._ivod_speaking(t)
        strip_name, strip_smooth, respondent, degraded = self._strip_names(t)
        evidence = {"voice": voice, "ivod": ivod_name,
                    "strip_confirmed": strip_name,
                    "strip_smoothed": strip_smooth,
                    "respondent": respondent, "boundary": boundary,
                    "inconsistent": False, "degraded": degraded}
        if degraded:
            # 牆鐘未對齊：姓名條僅作整輪佐證，不逐段改寫
            strip_name = ""
            strip_smooth = ""
        if ivod_name or strip_name:
            # 019 錯標防護：姓名條與 IVOD 名單不一致 → 標待核對、不硬標
            if (ivod_name and strip_name
                    and ivod_name not in UNKNOWN
                    and strip_name not in UNKNOWN
                    and ivod_name != strip_name):
                evidence["inconsistent"] = True
                evidence["pending_identity"] = True
                note = arbitrate_priority(
                    ivod_name, strip_name, voice, boundary=boundary)[1]
                note += f"（唱名={voice or '—'}／IVOD={ivod_name}／" \
                        f"姓名條={strip_name}）"
                return "待核對（未辨識）", note, evidence
            member, note = arbitrate_priority(
                ivod_name, strip_name, voice, boundary=boundary)
            # 三方衝突時標不一致（仲裁結果仍依優先序）
            vals = {x for x in (voice, ivod_name, strip_name)
                    if x and x not in UNKNOWN}
            if len(vals) > 1:
                evidence["inconsistent"] = True
                prefix = "【不一致】"
                if prefix not in note:
                    note = prefix + (note or "身分來源衝突")
                note += f"（唱名={voice or '—'}／IVOD={ivod_name or '—'}／" \
                        f"姓名條={strip_name or '—'}）"
            return (member or voice), note, evidence
        # 短暫／未達 60 秒連續一致的姓名條命中不得單獨決定身分：
        # 必須與 IVOD 名單或主席唱名一致才鎖定；無唱名佐證時保留未辨識
        # 並標【待核對】，由 pipeline 抑制質詢卡（不產假卡）。
        if strip_smooth:
            evidence["strip_short"] = strip_smooth
            count = 0
            try:
                if hasattr(self.strip, "name_count"):
                    count = int(self.strip.name_count(t, strip_smooth) or 0)
            except Exception:
                count = 0
            if voice in UNKNOWN:
                # 姓名條與 IVOD 互補：無 IVOD／唱名時，60 秒窗內同一姓名
                # 多格一致（>=3 格）才補位，並保留【待核對】不假裝已鎖定。
                if count >= SHORT_STRIP_FILL_READS:
                    evidence["strip_short_fill"] = True
                    return strip_smooth, (
                        f"【待核對】姓名條多格一致補位：{strip_smooth}"
                        f"（{count}格，未達60秒持續一致，保留待核對）"
                    ), evidence
                return voice, (
                    f"【待核對】姓名條短暫命中：{strip_smooth}"
                    "（未達60秒持續一致，無IVOD名單或主席唱名佐證，不鎖定身分）"
                ), evidence
            if voice != strip_smooth:
                return voice, (
                    f"【待核對】短暫姓名條與唱名不一致：唱名={voice}／"
                    f"姓名條={strip_smooth}（未達60秒持續一致，保留唱名）"
                ), evidence
            return voice, f"姓名條短暫佐證一致：{voice}", evidence
        return voice, "", evidence

    def respondent_at(self, t: float) -> str:
        _c, _s, respondent, _d = self._strip_names(t)
        return respondent


def classify_role(member: str, roster=None, *, is_chair_turn=False,
                  is_official_turn=False) -> str:
    """回傳 member | chair | official | unknown | report。"""
    m = (member or "").strip()
    if is_official_turn or m.startswith("官員：") or m.startswith("官員:"):
        return "official"
    # 只有明確議事段（speaker tracker is_chair_turn 或主席 sentinel）算主席；
    # 具名召委本人質詢時（is_chair_turn=False）仍是委員（例：代理主席期間）
    if is_chair_turn or m in ("主席", "主席（主持）"):
        return "chair"
    if m.startswith("委員（未辨識）") or m in UNKNOWN:
        return "unknown"
    pool = set()
    if roster is not None:
        pool |= set(getattr(roster, "committee_members", None) or [])
        pool |= set(getattr(roster, "all_members", None) or [])
    if m and (not pool or m in pool):
        return "member"
    return "unknown"


def has_dual_threshold(match, role: str) -> bool:
    """誤報雙門檻：角色需為委員，且命中機關／議題詞。"""
    if role != "member" or match is None:
        return False
    issue_hits = list(getattr(match, "tier1_hits", None) or [])
    issue_hits += list(getattr(match, "topic_hits", None) or [])
    # 議題相關 tier3（數發部/海纜/通訊韌性）也可構成議題詞
    for h in getattr(match, "tier3_hits", None) or []:
        if h not in ("資安稽核", "資安演練"):
            issue_hits.append(h)
    return bool(issue_hits)


def _allowed_agencies(roster=None):
    names = list(KNOWN_AGENCIES)
    if roster is not None:
        for ministry, _title, _name in (getattr(roster, "official_roles", None)
                                        or []):
            if ministry:
                names.append(str(ministry))
        for kw in (getattr(roster, "officials", None) or []):
            names.append(str(kw))
    return [n for n in names if n]


def guard_agency_names(text: str, source: str, roster=None):
    """機關名護欄：不在原文／列席名單的機關名刪除並標待核對。

    回傳 (clean_text, flags)。source 應為已套校正的原文／整輪上下文。
    """
    if not text:
        return text, []
    src = source or ""
    allowed = _allowed_agencies(roster)
    flags: list[str] = []
    clean = text
    candidates = set()
    for ag in allowed:
        if ag and ag in clean:
            candidates.add(ag)
    for m in _AGENCY_TAIL.finditer(clean):
        tok = m.group(0)
        if tok in _GENERIC_ENDS or any(tok.endswith(x) for x in _GENERIC_ENDS):
            continue
        candidates.add(tok)
    for ag in sorted(candidates, key=len, reverse=True):
        if ag in src:
            continue
        # 簡稱／全稱互相涵蓋（數發部↔數位發展部、數產署↔數位產業署）
        if (ag in ("數發部", "數位發展部") and
                ("數發部" in src or "數位發展部" in src)):
            continue
        if (ag in ("數產署", "數位產業署") and
                ("數產署" in src or "數位產業署" in src)):
            continue
        flags.append(ag)
        clean = clean.replace(ag, "")
    clean = re.sub(r"（\s*）|\[\s*\]", "", clean)
    clean = re.sub(r"\s{2,}", " ", clean).strip()
    return clean, flags


def apply_agency_guard(structured: dict, summary: str, source: str,
                       roster=None):
    """對結構化摘要與重點套機關名護欄，回傳 (structured, summary, flags)。"""
    flags: list[str] = []
    if structured:
        for key in ("points",):
            pts = []
            for p in structured.get(key) or []:
                c, fl = guard_agency_names(str(p), source, roster)
                flags.extend(fl)
                if c and not c.endswith("："):
                    pts.append(c)
            structured[key] = pts
        for r in structured.get("responders") or []:
            r["points"] = [guard_agency_names(str(p), source, roster)[0]
                           for p in (r.get("points") or [])]
        if structured.get("summary"):
            c, fl = guard_agency_names(str(structured["summary"]),
                                       source, roster)
            flags.extend(fl)
            structured["summary"] = c
    if summary:
        # summary 是多句時逐句檢查，刪掉含未落地機關名的句子
        c, fl = guard_agency_names(summary, source, roster)
        flags.extend(fl)
        summary = c
    if flags:
        uniq = list(dict.fromkeys(flags))
        mark = f"【機關名待核對：{'、'.join(uniq)}】"
        summary = (summary + " " + mark).strip() if summary else mark
        if structured:
            structured["summary"] = summary
            structured["agency_flags"] = uniq
    return structured, summary, list(dict.fromkeys(flags))
