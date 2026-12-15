"""Keyword loading, tier matching, division tagging, alert de-duplication.

Tier rules (v2, after 2026-12-14 cross-model review):
- red    : STRONG demand word (刪減/凍結/主決議/書面報告/限期…) together
           with tier1 direct naming or a tier2 core topic
- yellow : tier1 direct naming, a tier2 core topic, or weak budget/KPI
           words (執行率/KPI/驗收) in an agency/topic context.
           Weak words never make red (avoid red flooding).
- green  : tier3 only (excl. 數位發展部/數發部, see below), or budget
           words with no agency context -> summary only, no immediate
           alert, no division assignment
- 2026-12-16 裁決：數位發展部/數發部也要即時通報（單獨 yellow、
  加強詞 red），通報後由人為判斷是否跟進，系統不先過濾；
  其他 tier3（資通安全署等）維持綠色摘要。
- none   : no hits

Matching is normalised (NFKC, lower-case, whitespace removed) and a
built-in simplified->traditional character map covers the keyword
vocabulary, so simplified ASR output still hits. A cheap negation
rule downgrades a match one level when a negation word appears near
a hit (e.g. 跟數產署無關, 沒有預算凍結).

v3 (2026-12-14 B1/B2 real-ASR test):
- ASR near-miss corrections (keywords.yaml `corrections:`) are applied
  at the matching layer only, before matching; the stored transcript
  keeps the original ASR wording.
- Agency self-report segments (報告/執掌/本署/我們編列…) with no
  questioning markers are tagged source="agency_report" and
  downgraded one level (yellow->green summary; red stays red).

v4 (2026-12-14 v3 B2 acceptance test):
- Long proper nouns (>=5 chars) get fuzzy matching after corrections:
  the same word surfaced as 網路通報查詢網 / 網路通報查軍網 /
  網路東包查軍網 under different segmentation, so a corrections
  table alone cannot converge. Short words are never fuzzied.
- Speaking-context is a cross-segment state machine (SourceTracker),
  not per-segment marker words: B2's director-general report contains
  many 「我們也…」 segments with no marker word (9 segments stayed
  yellow, 3 non-questioning alerts fired). Once in agency_report the
  state persists until a strong questioning signal switches it.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from dataclasses import dataclass, field
from pathlib import Path

CATEGORY_DIVISION = {
    "anti_fraud_platform": "平台經濟組",
    "ai_industry": "新興跨域組",
    "platform_economy": "平台經濟組",
    "meeting_admin": "政策規劃組（管考）",
    "budget_strong": "政策規劃組（管考）",
    "budget_weak": "政策規劃組（管考）",
    "budget_kpi": "政策規劃組（管考）",
    "policy_planning": "政策規劃組",
}
DIVISIONS = ["數位服務組", "新興跨域組", "平台經濟組", "通訊傳播組", "政策規劃組"]
BUDGET_CATEGORIES = ("budget_strong", "budget_weak", "budget_kpi")
_STRONG_HINTS = ("刪減", "凍結", "主決議", "書面報告", "限期", "提出報告")
DEFAULT_NEGATIONS = ["無關", "並非", "沒有", "澄清", "不是針對", "不涉及", "未涉及"]
# Agency self-report markers vs questioning markers (v3). Note
# 書面報告 contains 報告: questioning markers are checked first, and
# a bare 報告 only counts when no questioning marker is present.
AGENCY_REPORT_MARKERS = ["以下跟大家報告", "跟大家報告", "執掌", "本署",
                         "本部", "我們編列", "署長報告", "業務報告", "報告"]
QUESTIONING_MARKERS = ["委員", "請問", "質詢", "要求", "凍結", "刪減",
                       "主決議"]

# --- v4 SourceTracker signal tables (matched on normalised text) ---
# Strong entry into agency_report: chair invites the report, or the
# agency opens its report. 請…報告 must not swallow 提出書面報告
# (a questioning demand), hence the negative checks in _report_entry.
_REPORT_ENTRY_PHRASES = ["以下跟大家報告", "跟大家報告", "業務報告",
                         "署長報告", "請署長報告", "請副署長報告",
                         "請林俊秀", "開始報告", "進行報告"]
_REPORT_ENTRY_RE = re.compile(r"請[^，。]{0,8}報告")
# Weak agency self-description: one segment alone does not switch out
# of questioning; two consecutive weak segments (or >=2 distinct weak
# markers in one segment from unknown) enter agency_report.
_AGENCY_WEAK_MARKERS = ["本署", "本部", "我們編列", "執掌", "我們也",
                        "我們辦理", "我們推動", "我們維運", "本年度編列",
                        "編列了", "以下報告", "報告如下"]
# Strong switch to questioning. A lone 委員/要求 is weak and must not
# break an ongoing report (e.g. 感謝委員支持 during the report).
_QUESTIONING_STRONG_PHRASES = ["請問", "質詢", "書面報告", "主決議",
                               "預算凍結", "凍結預算", "預算刪減",
                               "刪減預算", "限期提出", "限期改善"]
_QUESTIONING_STRONG_RES = [
    re.compile(r"請[^，。]{0,6}委員"),          # 主席請…委員發言
    re.compile(r"委員[^，。]{0,6}(請問|質詢|發言|要求|詢問)"),
    re.compile(r"(凍結|刪減)[^，。]{0,4}預算|預算[^，。]{0,4}(凍結|刪減)"),
]

# Simplified -> traditional pairs covering keywords.yaml vocabulary,
# negation words and common meeting terms. Pairs are (simp, trad).
_S2T_PAIRS = (
    "数數产產业業预預冻凍结結请請书書报報发發资資讯訊网網络絡诈詐骗騙询詢"
    "广廣评評测測统統软軟体體权權电電务務签簽动動内內游遊戏戲级級"
    "执執验驗计計划畫规規调調适適创創条條训訓国國际際舆輿会會联聯练練"
    "凭憑证證夹夾缆纜韧韌删刪减減决決议議无無关關并並没沒针針对對"
    "门門问問题題说說话話时時后後还還这這个個为為与與于於进進过過"
    "应應该該让讓点點开開长長间間现現场場听聽见見"
)
_S2T = {_S2T_PAIRS[i]: _S2T_PAIRS[i + 1] for i in range(0, len(_S2T_PAIRS) - 1, 2)}


def normalize(text: str) -> str:
    """NFKC + lower + strip all whitespace + simplified->traditional."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = "".join(text.split())
    return "".join(_S2T.get(ch, ch) for ch in text)


@dataclass
class KeywordSet:
    tier1: list[str] = field(default_factory=list)
    tier2: dict[str, list[str]] = field(default_factory=dict)
    tier3: list[str] = field(default_factory=list)
    hotwords: list[str] = field(default_factory=list)
    negations: list[str] = field(default_factory=list)
    corrections: dict[str, str] = field(default_factory=dict)


    @property
    def strong_words(self) -> list[str]:
        words = list(self.tier2.get("budget_strong", []))
        words += [w for w in self.tier2.get("budget_kpi", [])
                  if any(h in w for h in _STRONG_HINTS)]
        return words

    @property
    def weak_words(self) -> list[str]:
        words = list(self.tier2.get("budget_weak", []))
        words += [w for w in self.tier2.get("budget_kpi", [])
                  if not any(h in w for h in _STRONG_HINTS)]
        return words

    @property
    def budget_words(self) -> list[str]:
        return self.strong_words + self.weak_words

def apply_corrections(text: str, corrections: dict[str, str]) -> str:
    """Apply ASR near-miss corrections, longest source first so e.g.
    資通通報查詢網 maps in one step and is not partially rewritten.
    Matching-layer only: callers keep the original transcript."""
    if not text or not corrections:
        return text
    for src in sorted(corrections, key=len, reverse=True):
        if src and src in text:
            text = text.replace(src, corrections[src])
    return text


def load_keywords(path: str | Path) -> KeywordSet:
    import yaml

    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    tier2 = {}
    for category, words in (data.get("tier2_core_topics") or {}).items():
        tier2[category] = [str(w) for w in (words or [])]
    return KeywordSet(
        tier1=[str(w) for w in (data.get("tier1_direct") or [])],
        tier2=tier2,
        tier3=[str(w) for w in (data.get("tier3_summary_only") or [])],
        hotwords=[str(w) for w in (data.get("hotwords_for_asr") or [])],
        negations=[str(w) for w in (data.get("negation_words") or DEFAULT_NEGATIONS)],
        corrections={str(k): str(v)
                     for k, v in (data.get("corrections") or {}).items()},
    )


@dataclass
class Match:
    level: str
    tier1_hits: list[str] = field(default_factory=list)
    tier2_hits: dict[str, list[str]] = field(default_factory=dict)
    tier3_hits: list[str] = field(default_factory=list)
    divisions: list[str] = field(default_factory=list)
    strong_hits: list[str] = field(default_factory=list)
    weak_hits: list[str] = field(default_factory=list)
    negated: bool = False
    source: str = "unknown"  # unknown | agency_report | questioning
    reason: str = ""
    # v4: canonical keywords hit only fuzzily, as "variant→canonical".
    fuzzy_hits: list[str] = field(default_factory=list)

    @property
    def budget_hits(self) -> list[str]:
        return self.strong_hits + self.weak_hits

    @property
    def topic_hits(self) -> list[str]:
        out: list[str] = []
        for cat, words in self.tier2_hits.items():
            if cat not in BUDGET_CATEGORIES:
                out.extend(words)
        return out

    @property
    def all_hits(self) -> list[str]:
        return (list(self.tier1_hits) + self.topic_hits
                + self.budget_hits + list(self.tier3_hits))

    @property
    def is_alert(self) -> bool:
        return self.level in ("red", "yellow")

    def signature(self) -> tuple:
        """Topic-category + agency signature for de-duplication.

        Extra keywords in the same categories do not create a new
        signature; budget strong/weak share one 'budget' category so
        a yellow->red escalation on the same topic is recognisable.
        """
        agency = "數產署" if self.tier1_hits else ""
        cats = {("budget" if cat in BUDGET_CATEGORIES else cat)
                for cat in self.tier2_hits}
        if not cats:
            cats = {"direct"} if self.tier1_hits else {"none"}
        return (agency, tuple(sorted(cats)))


def _hits(norm_text: str, words: list[str]) -> list[str]:
    return [w for w in words if w and normalize(w) in norm_text]


def _edit_distance(a: str, b: str, cutoff: int) -> int:
    """Levenshtein with early exit; returns cutoff+1 when exceeded."""
    if abs(len(a) - len(b)) > cutoff:
        return cutoff + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        row_min = i
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (ca != cb)))
            row_min = min(row_min, cur[j])
        if row_min > cutoff:
            return cutoff + 1
        prev = cur
    return prev[-1]


def _fuzzy_tolerance(length: int) -> int:
    if length < 5:
        return 0            # short words: never fuzzy (false positives)
    if length <= 7:
        return 1
    return 3                # >=8 chars: ASR garbling is heavier


# 2026-12-14 fix: only these last characters may close a fuzzy window,
# keyed by the canonical word's last character. Blocks prefix look-alikes
# that cost real false positives in the B2 / NCC acceptance runs:
#   通訊傳播委(員會) → 通訊傳播組, 資通安全研(究院) → 資通安全署,
#   資通安全網(路與傳播) → 資通安全署, 數位產業的(發展) → 數位產業署,
#   數位服签升(級) → 數位服務組.
# 處/屬 stay allowed for 署 because ASR genuinely confuses them
# (數位產業處, covered by test_five_char_agency_fuzzy).
_SUFFIX_COMPAT: dict[str, set[str]] = {
    "署": {"署", "處", "屬"},
    "組": {"組"},
    "部": {"部"},
    "會": {"會"},
    "網": {"網"},
}


def _suffix_ok(norm_word: str, window: str) -> bool:
    expected = norm_word[-1]
    allowed = _SUFFIX_COMPAT.get(expected)
    if allowed is None:
        allowed = {expected}
    return bool(window) and window[-1] in allowed


def _fuzzy_variant(norm_text: str, norm_word: str) -> str | None:
    """Return the matched variant substring, or None.

    Anchors keep this honest: the window must start with the word's
    first character (first two for >=8-char words, e.g. 網路…), end on
    a suffix compatible with the word's last character (see
    _SUFFIX_COMPAT — 數位產業處 is accepted for …署, 通訊傳播委 is not),
    and mismatch within tolerance. For >=8-char words whose ASR form
    is phonetically garbled beyond edit distance (網路東包查軍網 vs
    網路詐騙通報查詢網 is distance 5), a skeleton match is accepted:
    SequenceMatcher ratio >= 0.5 with >=4 matched characters, i.e. the
    網路…查…網 skeleton survives. Unrelated sentences without the
    anchors never reach the comparison.
    """
    length = len(norm_word)
    tol = _fuzzy_tolerance(length)
    if tol == 0 or len(norm_text) < length - tol:
        return None
    anchor = norm_word[:2] if length >= 8 else norm_word[:1]
    best: tuple[float, str] | None = None
    start = norm_text.find(anchor)
    while start != -1:
        # Equal-length window first so the reported variant is the
        # full garbled form (數位產業處, not truncated 數位產業).
        wlens = sorted(range(max(len(anchor), length - tol),
                             length + tol + 1),
                       key=lambda n: abs(n - length))
        for wlen in wlens:
            window = norm_text[start:start + wlen]
            if len(window) < wlen:
                continue  # shorter windows may still fit at text end
            if not _suffix_ok(norm_word, window):
                continue
            dist = _edit_distance(norm_word, window, tol)
            if dist <= tol:
                return window
            if length >= 8:
                matcher = SequenceMatcher(None, norm_word, window,
                                          autojunk=False)
                matched = sum(b.size for b in matcher.get_matching_blocks())
                ratio = matcher.ratio()
                if ratio >= 0.5 and matched >= 4:
                    if best is None or ratio > best[0]:
                        best = (ratio, window)
        start = norm_text.find(anchor, start + 1)
    return best[1] if best else None


def _fuzzy_hits(norm_text: str, words: list[str],
                exact: list[str]) -> list[tuple[str, str]]:
    """(canonical, variant) for long words not already hit exactly."""
    out = []
    for w in words:
        if not w or w in exact:
            continue
        variant = _fuzzy_variant(norm_text, normalize(w))
        if variant:
            out.append((w, variant))
    return out


def _negated_near_hit(norm_text: str, hit_words: list[str],
                      negations: list[str], window: int = 14) -> bool:
    hit_pos = []
    for w in hit_words:
        nw = normalize(w)
        start = norm_text.find(nw)
        while start != -1:
            hit_pos.append((start, start + len(nw)))
            start = norm_text.find(nw, start + 1)
    for neg in negations:
        nn = normalize(neg)
        start = norm_text.find(nn)
        while start != -1:
            for hs, he in hit_pos:
                if abs(start - he) <= window or abs(hs - (start + len(nn))) <= window:
                    return True
            start = norm_text.find(nn, start + 1)
    return False


_LEVEL_RANK = {"none": 0, "green": 1, "yellow": 2, "red": 3}
_RANK_LEVEL = {v: k for k, v in _LEVEL_RANK.items()}


def _detect_source(norm_text: str) -> str:
    """Single-segment detection (v3 fallback when no tracker given)."""
    if any(normalize(m) in norm_text for m in QUESTIONING_MARKERS):
        return "questioning"
    if any(normalize(m) in norm_text for m in AGENCY_REPORT_MARKERS):
        return "agency_report"
    return "unknown"


def _is_report_entry(norm_text: str) -> bool:
    if any(normalize(p) in norm_text for p in _REPORT_ENTRY_PHRASES):
        return True
    for m in _REPORT_ENTRY_RE.finditer(norm_text):
        # 請提出書面報告 / 請限期報告 is a demand, not a report entry.
        if not any(w in m.group(0) for w in ("書面", "提出", "限期")):
            return True
    return False


def _is_questioning_strong(norm_text: str) -> bool:
    if any(normalize(p) in norm_text for p in _QUESTIONING_STRONG_PHRASES):
        return True
    return any(r.search(norm_text) for r in _QUESTIONING_STRONG_RES)


def _agency_weak_count(norm_text: str) -> int:
    return sum(1 for m in _AGENCY_WEAK_MARKERS
               if normalize(m) in norm_text)


class SourceTracker:
    """Cross-segment speaking-context state machine (v4).

    States: unknown -> agency_report / questioning, each persisting
    across segments until a strong signal switches it. This replaces
    per-segment marker words, which missed the marker-less 「我們也…」
    bulk of the B2 director-general report.

    Transitions per segment (strong signals win, questioning first
    so a demand mentioning 報告 cannot enter report state):
    - strong questioning signal          -> questioning
    - report-entry phrase (請署長報告…)   -> agency_report
    - >=2 distinct weak agency markers   -> agency_report
      (from unknown only; from questioning it takes 2 consecutive
      weak segments, so one 「本署…」 answer does not flip state)
    - otherwise the state persists (unknown stays unknown).
    """

    def __init__(self) -> None:
        self.state = "unknown"
        self._weak_streak = 0

    def update(self, text: str) -> str:
        norm = normalize(text)
        if _is_questioning_strong(norm):
            self.state = "questioning"
            self._weak_streak = 0
        elif _is_report_entry(norm):
            self.state = "agency_report"
            self._weak_streak = 0
        else:
            weak = _agency_weak_count(norm)
            if weak:
                self._weak_streak += 1
                if self.state == "unknown" and (
                        weak >= 2 or self._weak_streak >= 2):
                    self.state = "agency_report"
                elif self.state == "questioning" \
                        and self._weak_streak >= 2:
                    self.state = "agency_report"
            else:
                self._weak_streak = 0
        return self.state


def _apply_agency_report(match: Match, source: str) -> Match:
    """Tag agency self-report; yellow->green (summary), red stays."""
    match.source = source
    if source != "agency_report" or match.level not in ("red", "yellow"):
        return match
    note = ("agency_report：機關自述/報告段，黃降綠彙整"
            if match.level == "yellow"
            else "agency_report：機關自述/報告段，紅維持紅")
    if match.level == "yellow":
        match.level = "green"
        match.divisions = []
    match.reason = f"{match.reason}；{note}" if match.reason else note
    return match


def match_text(text: str, kw: KeywordSet, *,
               apply_agency: bool = True) -> Match:
    norm = normalize(apply_corrections(text, kw.corrections))
    tier1 = _hits(norm, kw.tier1)
    tier2 = {cat: h for cat, words in kw.tier2.items()
             if (h := _hits(norm, words))}
    tier3 = _hits(norm, kw.tier3)
    strong = _hits(norm, kw.strong_words)
    weak = _hits(norm, kw.weak_words)
    # v4 fuzzy pass for long proper nouns ASR garbled beyond the
    # corrections table. Canonical word joins the hit lists (so
    # tiering/division/dedup work unchanged); variant kept for
    # negation proximity and the reason string.
    fuzzy: list[tuple[str, str]] = []
    for canonical, variant in _fuzzy_hits(norm, kw.tier1, tier1):
        tier1.append(canonical)
        fuzzy.append((canonical, variant))
    for cat, words in kw.tier2.items():
        for canonical, variant in _fuzzy_hits(
                norm, words, tier2.get(cat, [])):
            tier2.setdefault(cat, []).append(canonical)
            fuzzy.append((canonical, variant))
            if canonical in kw.strong_words and canonical not in strong:
                strong.append(canonical)
            if canonical in kw.weak_words and canonical not in weak:
                weak.append(canonical)
    for canonical, variant in _fuzzy_hits(norm, kw.tier3, tier3):
        tier3.append(canonical)
        fuzzy.append((canonical, variant))
    topics = [w for cat, ws in tier2.items()
              if cat not in BUDGET_CATEGORIES for w in ws]

    # 預算強詞型態：凍結10%、刪減5% 等（關鍵詞表抓不到的數字型態）
    import re as _re
    if _re.search(r"(凍結|刪減|減列|核減)\s*[0-9０-９]+\s*[%％]", norm):
        if "凍結%" not in strong:
            strong.append("凍結/刪減%")
    # 2026-12-16 裁決：數位發展部/數發部即時通報，人為判斷跟進。
    ministry = [w for w in tier3 if w in ("數位發展部", "數發部")]
    if strong and (tier1 or topics or ministry):
        level = "red"
    elif tier1 or topics or ministry or (strong and not tier3
            and not any(normalize(x) in norm for x in ("運輸安全調查委員會", "運安會",
                        "報告事項", "宣讀", "處理115年度", "處理114年度"))):
        # strong 單獨出現（主決議/書面報告/凍結%）也通報：
        # 預算審查脈絡下這類要求本身就是署業務，漏報代價高於誤報；
        # 第1階段已不分級，yellow 僅為內部標記。
        level = "yellow"
    elif tier3 or weak:
        level = "green"
    else:
        level = "none"

    negated = False
    if level in ("red", "yellow"):
        negated = _negated_near_hit(
            norm, tier1 + topics + ministry + strong + weak
            + [variant for _, variant in fuzzy],
            kw.negations or DEFAULT_NEGATIONS)
        if negated:
            level = _RANK_LEVEL[_LEVEL_RANK[level] - 1]

    divisions: list[str] = []
    if level in ("red", "yellow"):  # green: summary only, no assignment
        for d in DIVISIONS:
            if d in tier1 and d not in divisions:
                divisions.append(d)
        for cat in tier2:
            d = CATEGORY_DIVISION.get(cat)
            if d and d not in divisions:
                divisions.append(d)

    match = Match(level=level, tier1_hits=tier1, tier2_hits=tier2,
                  tier3_hits=tier3, divisions=divisions,
                  strong_hits=strong, weak_hits=weak, negated=negated,
                  fuzzy_hits=[f"{v}→{c}" for c, v in fuzzy],
                  reason=("fuzzy：" + "、".join(f"{v}→{c}" for c, v in fuzzy)
                          if fuzzy else ""))
    if apply_agency:
        _apply_agency_report(match, _detect_source(norm))
    return match


def match_with_context(previous_text: str, text: str, kw: KeywordSet,
                       tracker: SourceTracker | None = None) -> Match:
    """Match current segment with previous segment as sliding context.

    Fixes cross-segment red misses: agency named in the previous
    segment + strong demand word in this one still grades red.
    Caller keeps start_sec from the current segment.

    Speaking context (v4): when a SourceTracker is supplied (the
    pipeline holds one per session), it is fed the current segment
    only and its persistent state decides agency_report downgrade.
    Without a tracker, fall back to v3 single-shot detection on
    previous+current text.
    """
    current = match_text(text, kw, apply_agency=False)
    chosen = current
    if previous_text and current.level != "red":
        combined = match_text(previous_text + " " + text, kw,
                              apply_agency=False)
        if _LEVEL_RANK[combined.level] > _LEVEL_RANK[current.level]:
            chosen = combined
    if tracker is not None:
        source = tracker.update(text)
    else:
        context = normalize(apply_corrections(
            (previous_text + " " + text).strip(), kw.corrections))
        source = _detect_source(context)
    return _apply_agency_report(chosen, source)


class AlertDeduper:
    """Suppress repeats of the same topic+agency within a cooldown,
    unless the level escalates. Non-monotonic timestamps use abs()
    so an out-of-order segment is never silently swallowed."""

    def __init__(self, cooldown_seconds: float = 180.0):
        self.cooldown = cooldown_seconds
        self._seen: list[tuple[tuple, float, str]] = []

    def should_alert(self, match: Match, at_seconds: float) -> bool:
        if not match.is_alert:
            return False
        agency, cats = match.signature()
        for (p_agency, p_cats), prev_at, prev_level in self._seen:
            # Same agency and overlapping topic categories = same
            # topic, even if an extra keyword added a category.
            if p_agency != agency or not (set(cats) & set(p_cats)):
                continue
            escalated = _LEVEL_RANK[match.level] > _LEVEL_RANK[prev_level]
            if not escalated and abs(at_seconds - prev_at) < self.cooldown:
                return False
        self._seen.append(((agency, cats), at_seconds, match.level))
        return True
