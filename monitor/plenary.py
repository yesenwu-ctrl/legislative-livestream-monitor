"""院會總質詢模式（meeting_type=plenary，2026-12-18）。

不重寫共用核心：收音／Breeze ASR／姓名條 OCR／IVOD 發言名單／
摘錄／通報／儲存都沿用既有模組；本模組只加院會設定、階段守門、
左右相反裁切方向、兩層卡片（即時提示＋輪末完整卡）、備詢者
候選名單、弱訊號分層、LLM 護欄、字幕仲裁、動作計時與心跳。

設計邊界（見 plenary-mode.yaml）：
- 委員會與法案審查既有行為不動；預設過濾規則下弱訊號單獨不發
  即時提示（12/18 正式測試可用 no_filter 覆蓋）。
- 國是論壇、討論事項、休息只記錄不發質詢卡。
- 只送公開會議文字到雲端；金鑰只在 macOS Keychain。
"""
from __future__ import annotations

import csv
import json
import math
import re
import statistics
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

MODE_LABEL = "院會總質詢"

STAGE_LABELS = {
    "national_forum": "國是論壇",
    "policy_qa": "施政質詢",
    "discussion": "討論事項",
    "recess": "休息",
    "farewell": "委員臨別感言",
    "unknown": "階段未定（降級只記錄）",
}

SOURCE_GEMINI = "Gemini Flash"
SOURCE_GLM = "GLM-5.3"
SOURCE_LOCAL = "本機 Qwen"
SOURCE_RULE = "（規則式摘錄）"

_CN_NUM = {"一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6,
           "七": 7, "八": 8, "九": 9, "十": 10, "百": 100, "千": 1000,
           "萬": 10000, "億": 100000000}
_KEEP_COLLOCATIONS = ("一個", "一次", "一件", "一種", "一位", "一批",
                      "一起", "一定", "一樣", "一直", "一般", "一切")
_NUM_TOKEN_RE = re.compile(
    r"\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%|％|億|萬|千|年|月|日|條|項|款|倍|人|家|件|次|小時|分鐘|個月|天|週)?")


# ---------------------------------------------------------------- utils
def format_hms(seconds: float) -> str:
    total = int(max(0.0, seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def format_clock(ts: float | None = None, with_ms: bool = False) -> str:
    ts = time.time() if ts is None else ts
    dt = datetime.fromtimestamp(ts)
    if with_ms:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(dt.microsecond / 1000):03d}"
    return dt.strftime("%H:%M:%S")


def _overlap(a: float, b0: float, b1: float) -> bool:
    return abs(a - b0) <= 0.15


def normalize_num_text(text: str) -> str:
    """數字用阿拉伯數字，泛用量詞保留「一個／一次」等（規格 2026-12-16）。"""
    if not text:
        return ""
    out = text
    for keep in _KEEP_COLLOCATIONS:
        out = out.replace(keep, keep.replace("一", "\u0001"))
    # 中文數字＋單位/量詞 → 阿拉伯數字（只轉有數量意義者）
    unit = r"(?:億|萬|千|百|年|月|日|條|項|款|倍|人|家|件|次|個|小時|分鐘|天|週|%)"
    def repl(m):
        raw = m.group(1)
        if raw in ("一",):
            return raw
        if raw == "十":
            return "10"
        if raw.startswith("十"):
            return str(10 + _CN_NUM.get(raw[1], 0))
        if len(raw) == 2 and raw[0].isdigit() is False and raw[1] == "十":
            return str(_CN_NUM.get(raw[0], 0) * 10)
        if raw == "百":
            return "100"
        if len(raw) <= 3 and all(c in _CN_NUM for c in raw):
            total, cur = 0, 0
            for c in raw:
                v = _CN_NUM[c]
                if v >= 10:
                    total += (cur or 1) * v
                    cur = 0
                else:
                    cur = cur * 10 + v if False else cur + v
            total += cur
            return str(total)
        return raw
    out = re.sub(rf"([一二兩三四五六七八九十百千]+)(?={unit})", repl, out)
    out = out.replace("\u0001", "一")
    return out


# ---------------------------------------------------------------- config
@dataclass
class PlenaryConfig:
    raw: dict = field(default_factory=dict)
    mode_label: str = MODE_LABEL
    crops: dict = field(default_factory=dict)
    officials: dict = field(default_factory=dict)
    officials_flat: list[dict] = field(default_factory=list)
    officials_names: list[str] = field(default_factory=list)
    agency_aliases: dict = field(default_factory=dict)
    director_generals: dict = field(default_factory=dict)
    strong: list[str] = field(default_factory=list)
    strong_patterns: list[str] = field(default_factory=list)
    weak: list[str] = field(default_factory=list)
    weak_anchors: list[str] = field(default_factory=list)
    stages: dict = field(default_factory=dict)
    relation_topics: list[str] = field(default_factory=list)
    assignment_default: str = "政策規劃組"
    assignment_rules: dict = field(default_factory=dict)
    overrides: dict = field(default_factory=dict)
    parties: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path) -> "PlenaryConfig":
        import yaml
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict) -> "PlenaryConfig":
        cfg = cls(raw=data)
        cfg.mode_label = data.get("mode_label") or MODE_LABEL
        layout = data.get("layout") or {}
        cfg.crops = layout.get("crops") or {}
        cfg.officials = data.get("officials") or {}
        flat = []
        for agency, roles in cfg.officials.items():
            if isinstance(roles, dict):
                for title, name in roles.items():
                    flat.append({"agency": agency, "title": title,
                                 "name": str(name), "level": "cabinet"})
        cfg.officials_flat = flat
        cfg.officials_names = [x["name"] for x in flat]
        cfg.agency_aliases = {str(k): str(v)
                              for k, v in (data.get("agency_aliases") or {}).items()}
        cfg.director_generals = data.get("director_generals") or {}
        sig = data.get("signals") or {}
        cfg.strong = [str(x) for x in sig.get("strong") or []]
        cfg.strong_patterns = [str(x) for x in sig.get("strong_patterns") or []]
        cfg.weak = [str(x) for x in sig.get("weak") or []]
        cfg.weak_anchors = [str(x) for x in sig.get("weak_context_anchors") or []]
        cfg.stages = data.get("stages") or {}
        cfg.relation_topics = [str(x) for x in
                               (data.get("relation") or {}).get("direct_topics") or []]
        assign = data.get("assignment") or {}
        cfg.assignment_default = assign.get("default") or "政策規劃組"
        cfg.assignment_rules = assign.get("rules") or {}
        cfg.overrides = data.get("session_overrides") or {}
        cfg.parties = data.get("parties") or {}
        return cfg

    def crop(self, name: str, layout: str = "plenary") -> tuple:
        box = (self.crops.get(layout) or {}).get(name) \
            or self.crops.get(name) or (0, 0, 1, 1)
        return tuple(float(x) for x in box)

    def left_title_map(self) -> dict:
        """左側備詢者姓名條只有職稱可讀時（例：行政院長）→ 唯一首長姓名。"""
        out = {}
        for o in self.officials_flat:
            agency = o["agency"]
            title = o["title"]
            out[f"{agency}{title}"] = o["name"]
            if agency.endswith("部"):
                out[f"{agency[:-1]}{title}"] = o["name"]
            out[title] = o["name"] if sum(
                1 for x in self.officials_flat if x["title"] == title) == 1 \
                else out.get(title, "")
        aliases = {"數位發展部": "數位部", "交通部": "交通部",
                   "行政院": "行政院"}
        for agency, short in aliases.items():
            for o in self.officials_flat:
                if o["agency"] == agency:
                    out[f"{short}{o['title']}"] = o["name"]
        if self.raw.get("premier"):
            out["行政院長"] = self.raw["premier"]
        if self.raw.get("vice_premier"):
            out["行政院副院長"] = self.raw["vice_premier"]
        return {k: v for k, v in out.items() if k and v}

    def agency_of(self, name: str) -> str:
        for o in self.officials_flat:
            if o["name"] == name or o["name"].replace("（代理）", "") == name:
                return o["agency"]
        for agency, roles in self.director_generals.items():
            for title, nm in (roles or {}).items():
                if str(nm) == name:
                    return agency
        return ""

    def title_of(self, name: str) -> str:
        for o in self.officials_flat:
            if o["name"] == name or o["name"].replace("（代理）", "") == name:
                return o["title"]
        return ""

    def official_record(self, name: str) -> dict:
        for o in self.officials_flat:
            if o["name"] == name or o["name"].replace("（代理）", "") == name:
                return o
        for agency, roles in self.director_generals.items():
            for title, nm in (roles or {}).items():
                if str(nm) == name:
                    return {"agency": agency, "title": title,
                            "name": name, "level": "director_general"}
        return {}


# ---------------------------------------------------------------- stage gate
def detect_stage(text: str, cfg: PlenaryConfig) -> tuple[str, str]:
    """回傳 (stage, 命中依據)。同時命中多階段 → ('unknown', 依據)。"""
    t = (text or "").strip()
    if not t:
        return "", ""
    labels = cfg.stages.get("labels") or {}
    hits: list[tuple[str, str]] = []
    for stage, words in labels.items():
        for w in words or []:
            if w and w in t:
                hits.append((stage, str(w)))
    if not hits:
        # OCR 對低解析度標籤常只讀到部分字：用 2 字詞根模糊判階段
        coarse = {
            "national_forum": ("國是", "論壇"),
            "policy_qa": ("施政", "備詢", "質詢", "總質詢"),
            "discussion": ("討論事項", "表決", "宣讀"),
            "recess": ("休息", "休會"),
            "farewell": ("臨別", "感言"),
        }
        found = [(st, tok) for st, toks in coarse.items()
                 for tok in toks if tok in t]
        if found:
            stages2 = {st for st, _ in found}
            if len(stages2) == 1:
                return found[0]
            if "farewell" in stages2:
                return next((st, tok) for st, tok in found if st == "farewell")
            return "unknown", "、".join(f"{st}:{tok}" for st, tok in found)
        return "", ""
    stages = {s for s, _ in hits}
    if len(stages) > 1:
        # 12/18：主席宣讀黨團協商結論時同時提到「討論事項」與「臨別感言」，
        # 實際進行的是臨別感言（非質詢）→ 優先 farewell。
        if "farewell" in stages:
            return next((s, w) for s, w in hits if s == "farewell")
        return "unknown", "、".join(f"{s}:{w}" for s, w in hits)
    return hits[0]


@dataclass
class StageEvent:
    t: float
    wall: float
    stage: str
    basis: str
    notice: str = ""


class StageGate:
    """依左上標籤＋主席宣告切議程階段，記錄時間與依據。"""

    def __init__(self, cfg: PlenaryConfig, clock=time.time):
        self.cfg = cfg
        self.clock = clock
        self.current = "unknown"
        self.basis = ""
        self.since_t = 0.0
        self.history: list[StageEvent] = []
        self.degraded_notes: list[str] = []
        self._allowed = set(cfg.stages.get("card_allowed") or ["policy_qa"])

    def update(self, t: float, visual_text: str = "", speech_text: str = "",
               wall: float | None = None) -> tuple[StageEvent | None, str]:
        """回傳 (階段切換事件或 None, 階段提示文字)。不確定 → 降級 unknown。"""
        wall = self.clock() if wall is None else wall
        v_stage, v_basis = detect_stage(visual_text, self.cfg)
        s_stage, s_basis = detect_stage(speech_text, self.cfg)
        stage, basis = "", ""
        if v_stage and s_stage and v_stage != s_stage:
            stage, basis = "unknown", f"視覺={v_stage}({v_basis})／語音={s_stage}({s_basis})"
        elif v_stage:
            stage, basis = v_stage, f"畫面標籤「{v_basis}」"
        elif s_stage:
            stage, basis = s_stage, f"主席宣告「{s_basis}」"
        if not stage:
            # 議程表時間守門（2026-12-18）：標籤 OCR 未讀到時，10:00 國是論壇
            # 結束／休息結束即切施政質詢；只作降級保護，仍寫依據。
            try:
                lt = datetime.fromtimestamp(wall)
                if (lt.hour == 10 and lt.minute < 5
                        and self.current in ("national_forum", "recess")):
                    stage = "policy_qa"
                    basis = "議程表 10:00 國是論壇／休息結束（標籤 OCR 未讀到，降級切換）"
            except Exception:
                pass
            if not stage:
                return None, ""
        if stage == self.current:
            if basis and basis != self.basis:
                self.basis = basis
            return None, ""
        if stage == "unknown":
            # 降級：記錄但不發卡；保留前一個明確階段為 current? 規格：
            # 判定不確定降級只記錄不發卡，標。這裡 current 設 unknown。
            self.degraded_notes.append(
                f"{format_hms(t)} 階段判定不確定（{basis}）→ 降級只記錄不發卡")
        prev = self.current
        notice = ""
        if prev != "unknown":
            prev_label = STAGE_LABELS.get(prev, prev)
            notice += f"【階段】{prev_label}結束 {format_hms(t)}\n"
        new_label = STAGE_LABELS.get(stage, stage)
        notice += f"【階段】{new_label}開始 {format_hms(t)}（{basis}）"
        if stage == "unknown":
            notice += "【待核對：階段判定不確定，只記錄不發卡】"
        ev = StageEvent(t=t, wall=wall, stage=stage, basis=basis, notice=notice)
        self.current = stage
        self.basis = basis
        self.since_t = t
        self.history.append(ev)
        return ev, notice

    def cards_allowed(self) -> tuple[bool, str]:
        if self.current in self._allowed:
            return True, f"階段={STAGE_LABELS[self.current]}"
        if self.current == "unknown":
            return False, "階段判定不確定，降級只記錄不發卡"
        return False, f"階段={STAGE_LABELS.get(self.current, self.current)} 不發質詢卡"

    def listening(self) -> bool:
        """休息時暫停 OCR 與 ASR 觸發。"""
        return self.current != "recess"


# ---------------------------------------------------------------- identity
class IdentityLock:
    """身分優先序：IVOD 發言名單 > 右姓名條 60 秒一致 > 主席唱名。整輪鎖定。"""

    def __init__(self):
        from .ivod_speech import arbitrate_priority
        self._arbitrate = arbitrate_priority
        self.current = ""
        self.evidence = ""
        self.locked_members: list[str] = []
        self.unidentified: list[dict] = []
        self.records: list[dict] = []

    def resolve(self, t: float, voice_member: str = "",
                strip_confirmed: str = "", ivod_speaking: str = "",
                boundary: bool = False) -> tuple[str, str]:
        name, evidence = self._arbitrate(
            ivod_speaking, strip_confirmed, voice_member, boundary=boundary)
        if not name or name in ("主席", "委員（未辨識）"):
            name = "委員（未辨識）"
            evidence = evidence or "無 IVOD／姓名條／唱名證據"
            self.unidentified.append({"t": t, "evidence": evidence})
        if name != self.current:
            self.current = name
            self.evidence = evidence
            if name != "委員（未辨識）" and name not in self.locked_members:
                self.locked_members.append(name)
        self.records.append({"t": t, "member": name,
                             "evidence": evidence})
        return name, evidence


# ---------------------------------------------------------------- responders
_TITLE_WORDS = ("部長", "院長", "副院長", "主任委員", "主委", "總裁",
                "主計長", "人事長", "委員長", "署長", "副署長")


def parse_point_names(text: str, cfg: PlenaryConfig) -> list[dict]:
    """委員點名／開場字幕點名（「請卓院長、數位部林部長、交通部陳部長」）。"""
    out: list[dict] = []
    t = text or ""
    # 1) 全名直接命中（院長、部長、代理首長）
    for rec in cfg.officials_flat:
        raw = rec["name"]
        clean = raw.replace("（代理）", "")
        if raw in t or (len(clean) >= 2 and clean in t):
            out.append({"name": clean, "title": rec["title"],
                        "agency": rec["agency"], "evidence": "點名全名"})
    # 2) 部會簡稱＋姓＋職稱，如 數位部林部長、交通部陳部長
    aliases = sorted(cfg.agency_aliases, key=len, reverse=True)
    alias_re = "|".join(re.escape(a) for a in aliases) if aliases else r"(?!x)x"
    pat = re.compile(
        rf"(?:(?P<agency>{alias_re}|行政院)?)(?P<surname>[\u4e00-\u9fff])"
        rf"(?P<title>{'|'.join(_TITLE_WORDS)})")
    for m in pat.finditer(t):
        agency_raw = m.group("agency") or ""
        agency = cfg.agency_aliases.get(agency_raw, agency_raw)
        surname = m.group("surname")
        title = m.group("title")
        cand = _resolve_surname(surname, title, agency, cfg)
        if cand:
            out.append({"name": cand["name"], "title": cand["title"],
                        "agency": cand["agency"],
                        "evidence": f"點名「{m.group(0)}」"})
    # 3) 只寫姓＋職稱（請林部長）
    if not out:
        pat2 = re.compile(
            rf"(?:請|有請|邀請)?(?P<surname>[\u4e00-\u9fff])"
            rf"(?P<title>部長|院長|副院長|主委|總裁|主計長|人事長|委員長)")
        for m in pat2.finditer(t):
            cand = _resolve_surname(m.group("surname"), m.group("title"),
                                    "", cfg)
            if cand:
                out.append({"name": cand["name"], "title": cand["title"],
                            "agency": cand["agency"],
                            "evidence": f"點名「{m.group(0)}」"})
    seen, uniq = set(), []
    for x in out:
        key = (x["name"], x["title"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(x)
    return uniq


def _resolve_surname(surname: str, title: str, agency: str,
                     cfg: PlenaryConfig) -> dict | None:
    pool = []
    for rec in cfg.officials_flat:
        name = rec["name"].replace("（代理）", "")
        if not name.startswith(surname):
            continue
        if title and not (rec["title"] == title
                          or rec["title"].endswith(title)
                          or title in rec["title"]):
            continue
        if agency and rec["agency"] != agency:
            continue
        pool.append(rec)
    if len(pool) == 1:
        return pool[0]
    return None


class ResponderTracker:
    """備詢者判定：候選名單＝全體部會首長＋院長／副院長，署長級出現才標。

    主要／輔助順序：委員點名 ＞ 主席請答復 ＞ 左姓名條 ＞ 實際答話內容。
    """

    def __init__(self, cfg: PlenaryConfig):
        self.cfg = cfg
        self.candidates: list[dict] = []
        self.handovers: list[dict] = []
        self.speakers: list[str] = []
        self._current: dict | None = None

    def preload(self, text: str, t: float, source: str = "開場點名") -> list[dict]:
        found = parse_point_names(text, self.cfg)
        out = []
        for item in found:
            self._add_candidate(item, t, source)
            out.append(item)
        return out

    def _add_candidate(self, item: dict, t: float, reason: str):
        name = item["name"]
        for c in self.candidates:
            if c["name"] == name:
                if reason not in c["reasons"]:
                    c["reasons"].append(reason)
                return
        rec = self.cfg.official_record(name) or {}
        entry = {
            "name": name,
            "title": item.get("title") or rec.get("title", ""),
            "agency": item.get("agency") or rec.get("agency", ""),
            "level": rec.get("level", "cabinet"),
            "reasons": [reason],
            "first_t": t,
            "marked": rec.get("level") == "director_general",
        }
        self.candidates.append(entry)

    def observe_chair_invite(self, text: str, t: float,
                             reason: str = "主席請答復") -> list[dict]:
        if not re.search(r"(請|有請|邀請).{0,10}(部長|院長|副院長|主委|"
                         r"主任委員|總裁|主計長|人事長|委員長|署長|"
                         r"答復|說明|回答)", text or ""):
            return []
        found = parse_point_names(text, self.cfg)
        out = []
        for item in found:
            self._add_candidate(item, t, reason)
            self._handover(item, t, reason)
            out.append(item)
        return out

    def observe_left_strip(self, name: str, t: float) -> dict | None:
        if not name:
            return None
        rec = self.cfg.official_record(name)
        if not rec:
            # 姓名條讀到署長級或名冊外 → 出現才標
            for agency, roles in self.cfg.director_generals.items():
                for title, nm in (roles or {}).items():
                    if str(nm) == name:
                        rec = {"name": name, "title": title,
                               "agency": agency, "level": "director_general"}
                        break
        if not rec:
            return None
        item = {"name": rec["name"], "title": rec["title"],
                "agency": rec["agency"]}
        self._add_candidate(item, t, "左側備詢者姓名條")
        self._handover(item, t, "左側備詢者姓名條")
        return item

    def observe_content(self, text: str, t: float) -> list[dict]:
        """實際答話內容（第一人稱機關自述）＋交接語（請X部長說明）。"""
        out = []
        if re.search(r"請[^，。]{0,6}(部長|院長|主委|署長)[^，。]{0,4}(說明|回答|答復)",
                     text or "") or re.search(r"請[^，。]{0,8}(部長|院長|主委|署長)", text or ""):
            for item in parse_point_names(text, self.cfg):
                self._add_candidate(item, t, "實際答話交接語")
                self._handover(item, t, "交接語（委員／主席請其說明）")
                out.append(item)
        if re.search(r"跟委員報告|報告委員|謝謝委員|本部|本署|我們會|我們已經",
                     text or ""):
            for cand in self.candidates:
                agency = cand["agency"]
                short = next((a for a, full in self.cfg.agency_aliases.items()
                              if full == agency), agency)
                if (agency and (agency in text or short in text)) or \
                        re.search(r"本署|本部", text or ""):
                    if cand["name"] not in self.speakers:
                        self.speakers.append(cand["name"])
                    self._handover(cand, t, "實際答話內容（第一人稱回應）")
                    out.append({"name": cand["name"], "title": cand["title"],
                                "agency": agency,
                                "evidence": "實際答話內容"})
        return out

    def _handover(self, item: dict, t: float, reason: str):
        name = item["name"]
        if self._current and self._current["name"] == name:
            return
        self._current = {"name": name}
        if name not in self.speakers:
            self.speakers.append(name)
        self.handovers.append({
            "name": name, "title": item.get("title", ""),
            "agency": item.get("agency", ""), "t": t, "reason": reason,
        })

    def responder_roles(self, strong_hits: list[str],
                        round_members: list[str] | None = None) -> list[dict]:
        """主要／輔助：被點名部會部長為主要（細節），院長為輔助（原則）；
        無部長時院長為主要。院長答原則、部長答細節時兩者都列。"""
        seen, ordered = set(), []
        for h in self.handovers:
            if h["name"] in seen:
                continue
            seen.add(h["name"])
            ordered.append(dict(h))
        if not ordered:
            return []
        premier = (self.cfg.raw.get("premier") or "卓榮泰")
        vice = (self.cfg.raw.get("vice_premier") or "鄭麗君")
        ministers = [h for h in ordered
                     if h["name"] not in (premier, vice)
                     and h.get("title") not in ("院長", "副院長")]
        result = []
        if ministers:
            for i, h in enumerate(ministers):
                result.append({**h, "role": "主要" if i == 0 else "輔助"})
            for h in ordered:
                if h["name"] in (premier, vice):
                    result.append({**h, "role": "輔助",
                                   "reason_note": f"{h['reason']}；院長答原則、部長答細節"})
        else:
            for i, h in enumerate(ordered):
                result.append({**h, "role": "主要" if i == 0 else "輔助"})
        return result


# ---------------------------------------------------------------- signals
@dataclass
class SignalResult:
    strong: list[str] = field(default_factory=list)
    weak: list[str] = field(default_factory=list)
    escalated: list[str] = field(default_factory=list)
    unescalated: list[str] = field(default_factory=list)
    reasons: dict = field(default_factory=dict)

    @property
    def instant(self) -> bool:
        return bool(self.strong or self.escalated)

    @property
    def any_hit(self) -> bool:
        return bool(self.strong or self.weak)


def match_signals(text: str, cfg: PlenaryConfig) -> SignalResult:
    """強訊號（即時提示）／弱訊號（只記錄，須與數位部業務脈絡連結才升級）。"""
    raw = text or ""
    norm = re.sub(r"\s+", "", raw)
    strong: list[str] = []
    for w in cfg.strong:
        wn = re.sub(r"\s+", "", w)
        if wn and wn in norm and w not in strong:
            strong.append(w)
    for pat in cfg.strong_patterns:
        if re.search(pat, norm):
            strong.append(f"regex:{pat}")
    weak: list[str] = []
    for w in cfg.weak:
        wn = re.sub(r"\s+", "", w)
        if not wn:
            continue
        if w.isascii() and len(w) <= 3:
            hit = re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])",
                            raw, flags=re.IGNORECASE)
        else:
            hit = wn in norm
        if hit and w not in weak:
            weak.append(w)
    res = SignalResult(strong=strong, weak=weak)
    sentences = [s for s in re.split(r"[。！？!?\n]", raw) if s.strip()]
    for w in weak:
        if strong:
            res.escalated.append(w)
            res.reasons[w] = "同段有強訊號（數位部業務脈絡）"
            continue
        linked = False
        ctx = ""
        for s in sentences:
            if w.lower() in s.lower() or w in s:
                if any(a in s for a in cfg.weak_anchors):
                    linked = True
                    ctx = next(a for a in cfg.weak_anchors if a in s)
                    break
        if linked:
            res.escalated.append(w)
            res.reasons[w] = f"同句脈絡錨點「{ctx}」"
        else:
            res.unescalated.append(w)
            res.reasons[w] = "弱訊號單獨出現，未與數位發展部業務脈絡連結"
    return res


# ---------------------------------------------------------------- subtitles
class SubtitleArbiter:
    """字幕 OCR 與 Breeze ASR 對照人名、數字、條號：只標不一致，不覆寫原文。"""

    _ARTICLE_RE = re.compile(r"第\s*[0-9一二三四五六七八九十百]+\s*條(?:之[一二三四五六七八九十]+)?")
    _NUM_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%|％|億|萬|千|年|月|日|小時|分鐘|個月|天)?")

    def __init__(self, cfg: PlenaryConfig):
        self.cfg = cfg

    def _names(self, text: str) -> set[str]:
        found = set()
        for n in list(self.cfg.officials_names) + self.known_members:
            clean = n.replace("（代理）", "")
            if clean and clean in text:
                found.add(clean)
        return found

    known_members: list[str] = []

    def compare(self, asr_text: str, subtitle_text: str) -> dict:
        asr = asr_text or ""
        sub = subtitle_text or ""
        if not sub.strip():
            return {"status": "no_subtitle", "matches": [], "mismatches": [],
                    "confidence_delta": 0}
        matches, mismatches = [], []
        # 條號
        a_art = set(self._ARTICLE_RE.findall(asr))
        s_art = set(self._ARTICLE_RE.findall(sub))
        for x in a_art & s_art:
            matches.append(f"條號:{re.sub(r'\\s+', '', x)}")
        for x in a_art ^ s_art:
            mismatches.append(f"條號:ASR={x if x in a_art else '—'}/字幕={x if x in s_art else '—'}")
        # 數字
        a_num = {re.sub(r"\s+", "", x) for x in self._NUM_RE.findall(asr)}
        s_num = {re.sub(r"\s+", "", x) for x in self._NUM_RE.findall(sub)}
        for x in a_num & s_num:
            matches.append(f"數字:{x}")
        for x in a_num ^ s_num:
            mismatches.append(f"數字:ASR={x if x in a_num else '—'}/字幕={x if x in s_num else '—'}")
        # 人名
        a_name = self._names(asr)
        s_name = self._names(sub)
        for x in a_name & s_name:
            matches.append(f"人名:{x}")
        for x in a_name ^ s_name:
            mismatches.append(f"人名:ASR={x if x in a_name else '—'}/字幕={x if x in s_name else '—'}")
        delta = 1 if matches and not mismatches else 0
        return {"status": "ok", "matches": matches, "mismatches": mismatches,
                "confidence_delta": delta, "asr_text": asr,
                "subtitle_text": sub}


# ---------------------------------------------------------------- LLM guard
_AGENCY_NAMES = ("數位產業署", "數產署", "數位發展部", "數發部", "數位部",
                 "交通部", "經濟部", "內政部", "外交部", "國防部", "財政部",
                 "教育部", "法務部", "勞動部", "農業部", "衛生福利部",
                 "環境部", "文化部", "運動部", "國家發展委員會",
                 "國家科學及技術委員會", "大陸委員會", "金融監督管理委員會",
                 "海洋委員會", "僑務委員會", "國軍退除役官兵輔導委員會",
                 "原住民族委員會", "客家委員會", "行政院公共工程委員會",
                 "行政院主計總處", "行政院人事行政總處", "中央銀行",
                 "國立故宮博物院", "中央選舉委員會", "公平交易委員會",
                 "資通安全署", "行政院")


def guard_agency_names(text: str, source_text: str,
                       strong_hits: list[str]) -> tuple[str, list[str]]:
    """摘要不得寫入原文未出現的機關名；數位產業署／數位發展部須有原文錨點。"""
    marks = []
    out = text or ""
    src = re.sub(r"\s+", "", source_text or "")
    src_norm = (src.replace("數位部", "數位發展部")
                   .replace("數發部", "數位發展部"))
    for name in sorted(_AGENCY_NAMES, key=len, reverse=True):
        if name not in out:
            continue
        norm_name = name.replace("數位部", "數位發展部") \
                        .replace("數發部", "數位發展部") \
                        .replace("數產署", "數位產業署")
        anchored = (name in src or norm_name in src_norm)
        if name in ("數位產業署", "數產署", "數位發展部", "數發部", "數位部"):
            anchored = anchored and bool(strong_hits)
        if not anchored:
            out = out.replace(name, "")
            marks.append(f"機關名無原文錨點已刪除：{name}")
    return out, marks


def extract_numbers(text: str) -> list[str]:
    out = []
    for m in _NUM_TOKEN_RE.finditer(text or ""):
        tok = re.sub(r"\s+", "", m.group(0))
        if tok and tok not in out:
            out.append(tok)
    return out


def guard_numbers(card_text: str, source_text: str) -> tuple[list[str], list[str]]:
    """卡上數字（億／萬／%／年／條號）必須能在原文找到；找不到標記。"""
    src = re.sub(r"\s+", "", source_text or "")
    src = re.sub(r"\s+", "", normalize_num_text(source_text or ""))
    allowed_or_unit = re.compile(r"^\d+$")
    missing = []
    for tok in extract_numbers(card_text):
        if ":" in tok:
            continue
        t = tok.replace(",", "")
        candidates = [tok, t, tok.rstrip("%％")]
        base = re.sub(r"(億|萬|千|年|月|日|條|項|款|倍|人|家|件|次|小時|分鐘|個月|天|週|%|％)$", "", t)
        candidates.append(base)
        if not any(c and c in src for c in candidates):
            # 時間欄位（HH:MM）不列入
            if re.fullmatch(r"\d{1,2}:\d{2}", tok):
                continue
            missing.append(tok)
    return missing, [f"【待核對：數字無原文依據 {'、'.join(missing)}】"] if missing else []


def guard_card(card: dict, source_text: str, strong_hits: list[str]) -> dict:
    """對 LLM/規則卡片做機關名與數字護欄；回傳同物件加 marks。"""
    marks: list[str] = []
    card["topics"] = card.get("topics") or []
    for topic in card["topics"]:
        ag = topic.get("agency", "")
        if ag:
            ag2, m2 = guard_agency_names(ag, source_text, strong_hits)
            marks += m2
            topic["agency"] = ag2
        t = normalize_num_text(topic.get("title", ""))
        t, m = guard_agency_names(t, source_text, strong_hits)
        marks += m
        topic["title"] = t
        pts = []
        for p in topic.get("points") or []:
            p = normalize_num_text(p)
            p, m = guard_agency_names(p, source_text, strong_hits)
            marks += m
            if p.strip():
                pts.append(p.strip())
        topic["points"] = pts
    resp = []
    for r in card.get("responders") or []:
        rr = dict(r)
        for k in ("name", "title", "note", "handover_reason"):
            if rr.get(k):
                rr[k], m = guard_agency_names(str(rr[k]), source_text,
                                              strong_hits)
                marks += m
        rr["points"] = []
        for p in r.get("points") or []:
            p = normalize_num_text(p)
            p, m = guard_agency_names(p, source_text, strong_hits)
            marks += m
            if p.strip():
                rr["points"].append(p.strip())
        resp.append(rr)
    card["responders"] = resp
    card["commitments"] = [normalize_num_text(x) for x in
                           (card.get("commitments") or [])]
    flat = json.dumps({
        "topics": card.get("topics") or [],
        "responders": card.get("responders") or [],
        "commitments": card.get("commitments") or [],
    }, ensure_ascii=False)
    missing, nmarks = guard_numbers(flat, source_text)
    marks += nmarks
    card["number_missing"] = missing
    card["marks"] = list(dict.fromkeys(marks))
    return card


# ---------------------------------------------------------------- timing
class TimingRecorder:
    """動作計時（牆鐘含毫秒）：每段起迄、本機 vs 雲端分開、逐卡統計。"""

    FIELDS = ["card_id", "kind", "stage", "source", "member", "video_time",
              "phase", "local_or_cloud", "start_wall", "end_wall",
              "duration_ms", "note"]

    def __init__(self, path: str | Path | None = None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.rows: list[dict] = []

    def span(self, *, card_id: str, kind: str, phase: str,
             local_or_cloud: str, start: float, end: float,
             stage: str = "", source: str = "", member: str = "",
             video_time: str = "", note: str = "") -> dict:
        row = {
            "card_id": card_id, "kind": kind, "stage": stage,
            "source": source, "member": member, "video_time": video_time,
            "phase": phase, "local_or_cloud": local_or_cloud,
            "start_wall": format_clock(start, True),
            "end_wall": format_clock(end, True),
            "duration_ms": round(max(0.0, (end - start) * 1000), 1),
            "note": note,
        }
        self.rows.append(row)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            exists = self.path.exists()
            with self.path.open("a", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=self.FIELDS)
                if not exists:
                    w.writeheader()
                w.writerow(row)
        return row

    def total(self, card_id: str, phase_names: list[str]) -> float:
        vals = [r["duration_ms"] for r in self.rows
                if r["card_id"] == card_id and r["phase"] in phase_names]
        return round(sum(vals), 1)

    @staticmethod
    def _p95(values: list[float]) -> float:
        if not values:
            return 0.0
        s = sorted(values)
        idx = min(len(s) - 1, int(math.ceil(0.95 * len(s))) - 1)
        return s[max(0, idx)]

    def stats(self) -> dict:
        groups: dict[tuple, list[float]] = {}
        for r in self.rows:
            key = (r["kind"], r["source"] or "—", r["local_or_cloud"])
            groups.setdefault(key, []).append(r["duration_ms"])
        out = {}
        for (kind, source, loc), vals in groups.items():
            out[f"{kind}|{source}|{loc}"] = {
                "n": len(vals),
                "mean": round(statistics.mean(vals), 1),
                "median": round(statistics.median(vals), 1),
                "p95": round(self._p95(vals), 1),
                "max": round(max(vals), 1),
            }
        return out


# ---------------------------------------------------------------- card
def _party_of(member: str, cfg: PlenaryConfig) -> str:
    p = cfg.parties.get(member)
    return p if p else "黨籍待核對"


def assignment_for(text: str, cfg: PlenaryConfig) -> str:
    for group, words in (cfg.assignment_rules or {}).items():
        for w in words or []:
            if w and w in (text or ""):
                return group
    return cfg.assignment_default


def relation_for(signal: SignalResult, text: str, cfg: PlenaryConfig) -> str:
    if signal.strong or any(t in (text or "") for t in cfg.relation_topics):
        return "直接相關"
    if signal.escalated or signal.weak:
        return "間接相關"
    return "無關"


def _topic_blocks(card: dict) -> list[dict]:
    topics = card.get("topics") or []
    if len(topics) > 2:
        topics = topics[:2]
    return topics


def build_card_text(card: dict, *, mode_label: str = MODE_LABEL,
                    stage: str = "policy_qa", source_label: str = SOURCE_RULE,
                    include_internal: bool = True,
                    sent_wall: float | None = None,
                    video_link: str = "") -> str:
    """輪末完整卡（單一委員／聯合質詢共用）。"""
    member = card.get("member") or "委員（未辨識）"
    party = card.get("party") or "黨籍待核對"
    joint = card.get("joint_members") or []
    joint_txt = ""
    if len(joint) > 1:
        joint_txt = f"（聯合質詢：{'、'.join(joint)}）"
    lines = [
        f"【{mode_label}】{member}委員（{party}）{joint_txt}｜"
        f"{format_hms(card.get('start_sec', 0))}–{format_hms(card.get('end_sec', 0))}｜"
        f"與本署關係：{card.get('relation', '無關')}"
    ]
    if card.get("stage"):
        lines.append(f"階段：{STAGE_LABELS.get(card['stage'], card['stage'])}")
    idx = 0
    for topic in _topic_blocks(card):
        idx += 1
        agency = topic.get("agency", "")
        title = topic.get("title", "")
        head = f"議題{'一二三四五六七八九十'[idx-1]}：{title}"
        if agency:
            head += f"（{agency}"
            if (not include_internal and card.get("relation") == "無關"):
                head += "，與本署無關，僅列題名"
            elif card.get("relation") == "無關":
                head += "，與本署無關"
            head += "）"
        lines.append(head)
        lines.append("質詢重點：")
        pts = topic.get("points") or []
        if pts:
            lines += [f"- {p}" for p in pts]
        else:
            lines.append("- （待核對）")
    if not card.get("topics"):
        lines.append("質詢重點：")
        pts = card.get("points") or []
        lines += [f"- {p}" for p in pts] if pts else ["- （待核對）"]
    responders = card.get("responders") or []
    if responders:
        lines.append("受質詢人回應：")
        for r in responders:
            role = r.get("role", "主要")
            name = r.get("name", "")
            title = r.get("title", "")
            when = r.get("handover_time") or r.get("handover_time_str") or ""
            why = r.get("handover_reason") or r.get("note") or ""
            extra = ""
            if when or why:
                extra = "（" + "，".join(x for x in [when, why] if x) + "）"
            lines.append(f"- {role} {title}{name}{extra}："
                         + ("；".join(r.get("points") or []) or "（待核對）"))
    else:
        lines.append("受質詢人回應：")
        lines.append("- （待核對：無答詢證據）")
    commits = card.get("commitments") or []
    lines.append("承諾與期限：" + ("；".join(commits) if commits else "無"))
    if include_internal:
        lines.append("應分派：" + (card.get("assignment") or "政策規劃組"))
    if include_internal and joint:
        for seg in card.get("member_sections") or []:
            lines.append(f"共同質詢委員段落｜{seg.get('member')}：")
            for p in seg.get("points") or []:
                lines.append(f"- {p}")
    end_str = format_clock(card.get("end_wall"), False) if card.get("end_wall") else "—"
    sent_str = format_clock(sent_wall, False) if sent_wall else format_clock(None, False)
    lines.append(
        f"時間：{video_link or '（影片連結）'}｜質詢結束 {end_str}｜送出 {sent_str}"
        f"｜模式 {mode_label}｜階段 {STAGE_LABELS.get(stage, stage)}")
    lines.append(f"來源：Breeze ASR＋{source_label}")
    for mark in card.get("marks") or []:
        lines.append(f"【{mark}】" if not mark.startswith("【") else mark)
    return "\n".join(lines)


def build_instant_hint(card: dict, signal: SignalResult, topic: str,
                       t: float, wall: float, mode_label: str = MODE_LABEL,
                       stage: str = "policy_qa",
                       sentence: str = "") -> str:
    member = card.get("member") or "委員（未辨識）"
    hits = signal.strong or signal.escalated or signal.weak
    hit_txt = "、".join(hits[:3]) if hits else "數位議題"
    what = sentence or f"提及{hit_txt}"
    if topic:
        what += f"，議題：{topic}"
    return (f"【院會即時】{format_clock(wall)[:5]} {member}委員質詢中，{what}。"
            f"完整卡輪末送出。\n"
            f"時間：影片 {format_hms(t)}｜送出 {format_clock(wall)}｜"
            f"模式 {mode_label}｜階段 {STAGE_LABELS.get(stage, stage)}")


# ---------------------------------------------------------------- LLM
_PLENARY_PROMPT = (
    "你是立法院院會總質詢紀錄摘要員。以下是一輪質詢的逐字稿（ASR 原文，"
    "可能有同音誤字；黃色括號是字幕不一致標記）。\n"
    "只輸出 JSON：{\"topics\":[{\"title\":\"議題標題\",\"agency\":\"主管部會\","
    "\"points\":[\"質詢重點每點一句\"]}],"
    "\"responders\":[{\"name\":\"姓名\",\"title\":\"職稱\",\"role\":\"主要或輔助\","
    "\"handover_time\":\"HH:MM\",\"handover_reason\":\"交接原因\",\"points\":[\"回應要點\"]}],"
    "\"commitments\":[\"承諾與期限；沒有就空陣列\"],"
    "\"relation\":\"直接相關或間接相關或無關\"}\n"
    "規則：一輪最多 2 個議題；數字一律阿拉伯數字（年度、金額、百分比、日期），"
    "泛用量詞保留「一個／一次」；不得寫入原文未出現的機關名，"
    "寫入「數位產業署／數位發展部」前必須原文有該詞；"
    "人名照抄原文；受質詢人分主要／輔助，院長答原則、部長答細節時兩者都列；"
    "沒有承諾就空陣列，不硬湊；無明確要求不硬湊。\n逐字稿：\n"
)


OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
GLM_MODEL = "z-ai/glm-5.3"
GLM_KEYCHAIN_SERVICES = ("openrouter-api-key", "glm-api-key")


def load_glm_key() -> str:
    """GLM-5.3 金鑰只從環境變數或 macOS Keychain 讀，不進程式碼與 git。"""
    import os
    import subprocess
    key = (os.environ.get("GLM_API_KEY")
           or os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if key:
        return key
    for svc in GLM_KEYCHAIN_SERVICES:
        try:
            out = subprocess.run(
                ["security", "find-generic-password", "-s", svc, "-w"],
                capture_output=True, text=True, timeout=10, errors="replace")
            if out.returncode == 0 and (out.stdout or "").strip():
                return (out.stdout or "").strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return ""


def _glm_plenary(prompt: str, timeout: int = 90) -> dict | None:
    """摘錄主模型：GLM-5.3（OpenRouter OpenAI-compatible）；失敗回 None。"""
    key = load_glm_key()
    if not key:
        from .alert_format import _log_llm
        _log_llm("GLM-5.3 金鑰未設定（Keychain openrouter-api-key）→ 退回本機")
        return None
    last_err = ""
    for model in (GLM_MODEL, GLM_MODEL + ":free", GLM_MODEL + ":free"):
        payload = json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }).encode()
        req = urllib.request.Request(
            OPENROUTER_URL, data=payload, headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            }, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
            out = json.loads(content)
            if isinstance(out, dict):
                return out
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {str(exc)[:120]}"
            continue
    from .alert_format import _log_llm
    _log_llm(f"GLM-5.3 失敗：{last_err} → 退回本機")
    return None


def _gemini_plenary(prompt: str, timeout: int = 60) -> dict | None:
    from .alert_format import (GEMINI_MODEL, GEMINI_URL, _log_llm,
                               load_gemini_api_key, _http_reason)
    key = load_gemini_api_key()
    if not key:
        return None
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2,
                             "responseMimeType": "application/json",
                             "thinkingConfig": {"thinkingBudget": 0}},
    }).encode()
    req = urllib.request.Request(
        GEMINI_URL.format(model=GEMINI_MODEL), data=payload,
        headers={"Content-Type": "application/json", "x-goog-api-key": key})
    import urllib.error
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        raw = data["candidates"][0]["content"]["parts"][0]["text"]
        out = json.loads(raw)
        return out if isinstance(out, dict) else None
    except Exception as exc:
        reason = _http_reason(exc) if isinstance(exc, urllib.error.HTTPError) \
            else f"{type(exc).__name__}: {str(exc)[:120]}"
        _log_llm(f"院會 Gemini 失敗：{reason} → 退回本機")
        return None


def _ollama_plenary(prompt: str, timeout: int = 180) -> dict | None:
    from .alert_format import OLLAMA_MODEL, OLLAMA_URL, _log_llm
    payload = json.dumps({"model": OLLAMA_MODEL, "prompt": prompt,
                          "stream": False, "think": False,
                          "format": "json"}).encode()
    req = urllib.request.Request(OLLAMA_URL, data=payload,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        out = json.loads(data.get("response") or "{}")
        return out if isinstance(out, dict) else None
    except Exception as exc:
        _log_llm(f"院會 Ollama 失敗：{type(exc).__name__}: {str(exc)[:120]}")
        return None


def _rule_structure(text: str, cfg: PlenaryConfig, responders: list[dict],
                    relation: str, signal: SignalResult) -> dict:
    from .extract import summarize, extract_deadline
    topic_hit = next((k for k in cfg.strong if k in text), "")
    weak_hit = next((k for k in cfg.weak if k.lower() in text.lower()), "")
    agency = ""
    if "數位發展部" in topic_hit or "數位部" in topic_hit or "數發部" in topic_hit:
        agency = "數位發展部"
    elif topic_hit == "數位產業署" or topic_hit == "數產署":
        agency = "數位產業署"
    elif topic_hit:
        agency = cfg.agency_of(topic_hit)
    points = []
    for sent in re.split(r"[。！？!?\n]", text):
        sent = sent.strip()
        if len(sent) < 8:
            continue
        if any(w in sent for w in ("要求", "應該", "希望", "請", "檢討", "提出",
                                   "多久", "為什麼", "怎麼", "多少", "?")):
            points.append(normalize_num_text(sent[:90]))
        if len(points) >= 5:
            break
    if not points:
        s = summarize(text, list(cfg.strong))
        if s:
            points = [normalize_num_text(s)]
    title = (weak_hit or topic_hit or "質詢議題")
    deadline = extract_deadline(text)
    commitments = [deadline] if deadline else []
    return {
        "topics": [{"title": title, "agency": agency,
                    "points": points or ["（待核對）"]}],
        "responders": [{
            "name": r["name"], "title": r.get("title", ""),
            "role": r.get("role", "主要"),
            "handover_time": format_hms(r["t"]) if r.get("t") is not None else "",
            "handover_reason": r.get("reason", ""),
            "points": r.get("points") or [],
        } for r in responders],
        "commitments": commitments,
        "relation": relation,
    }


def structure_turn(text: str, cfg: PlenaryConfig, responders: list[dict],
                   relation: str, signal: SignalResult, *,
                   call_glm=_glm_plenary,
                   call_gemini=_gemini_plenary,
                   call_ollama=_ollama_plenary,
                   primary: str = "glm") -> tuple[dict, str]:
    """退回鏈（今日主模型 GLM-5.3）：GLM-5.3 → 本機 Ollama → 規則式摘錄。

    保留 Gemini 介面參數（committee 模式未動；plenary 今日指定 GLM-5.3）。
    """
    prompt = _PLENARY_PROMPT + text[:8000]
    out = call_glm(prompt)
    source = SOURCE_GLM
    if not out and primary == "gemini":
        out = call_gemini(prompt)
        source = SOURCE_GEMINI
    if not out:
        out = call_ollama(prompt)
        source = SOURCE_LOCAL
    if not out:
        return _rule_structure(text, cfg, responders, relation, signal), SOURCE_RULE
    data = {
        "topics": out.get("topics") or [],
        "responders": out.get("responders") or responders,
        "commitments": out.get("commitments") or [],
        "relation": out.get("relation") or relation,
    }
    if not data["topics"]:
        return _rule_structure(text, cfg, responders, relation, signal), SOURCE_RULE
    return data, source


# ---------------------------------------------------------------- session
class PlenarySession:
    """院會模式主控：階段守門、身分鎖定、訊號、兩層卡片、計時、心跳。"""

    def __init__(self, cfg: PlenaryConfig, *,
                 gchat_send=None, line_send=None, gchat_text=None,
                 out_dir: str | Path = "outputs/plenary",
                 source_url: str = "", video_url: str = "",
                 no_filter: bool | None = None,
                 clock=time.time, enable_llm: bool = True,
                 heartbeat_seconds: float = 60.0,
                 incremental_seconds: float = 180.0,
                 call_glm=_glm_plenary,
                 call_gemini=_gemini_plenary, call_ollama=_ollama_plenary):
        self.cfg = cfg
        self.gchat_send = gchat_send
        self.line_send = line_send
        self.gchat_text = gchat_text
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.source_url = source_url
        self.video_url = video_url or source_url
        self.no_filter = (bool(cfg.overrides.get("no_filter"))
                          if no_filter is None else bool(no_filter))
        self.line_enabled = bool(cfg.overrides.get("line_channel_enabled"))
        self.clock = clock
        self.enable_llm = enable_llm
        self.heartbeat_seconds = heartbeat_seconds
        self.incremental_seconds = incremental_seconds
        self.call_glm = call_glm
        self.call_gemini = call_gemini
        self.call_ollama = call_ollama

        self.stage_gate = StageGate(cfg, clock=clock)
        self.identity = IdentityLock()
        self.responders = ResponderTracker(cfg)
        self.subtitles = SubtitleArbiter(cfg)
        self.timing = TimingRecorder(self.out_dir / "timing.csv", clock=clock)
        self.heartbeat_path = self.out_dir / "heartbeat.log"
        self.heartbeat_last = 0.0
        self.asr_segments = 0
        self.cards_sent = 0
        self.hints_sent = 0

        self.stage_log: list[dict] = []
        self.signal_log: list[dict] = []
        self.hint_log: list[dict] = []
        self.card_log: list[dict] = []
        self.unidentified_log: list[dict] = []
        self.subtitle_log: list[dict] = []
        self.discussion_log: list[dict] = []
        self.incremental_log: list[dict] = []
        self.rounds: list[dict] = []
        self.current_round: dict | None = None
        self.last_subtitle = ""
        self.last_subtitle_t = 0.0
        self._last_stage_notice_t = -1e9
        self.started_wall = clock()

    # -- notifications ------------------------------------------------
    def send_text(self, text: str) -> bool:
        ok = True
        if self.gchat_send is not None:
            try:
                res = self.gchat_send(text)
                ok = bool(res) if res is not None else True
            except Exception as exc:
                print(f"[院會] Google Chat 發送失敗：{exc!r}", file=sys.stderr)
                ok = False
        else:
            print(text)
        return ok

    # -- heartbeat ----------------------------------------------------
    def heartbeat(self, wall: float | None = None, force: bool = False) -> str:
        wall = self.clock() if wall is None else wall
        if not force and wall - self.heartbeat_last < self.heartbeat_seconds:
            return ""
        self.heartbeat_last = wall
        member = self.identity.current or "—"
        line = (f"{format_clock(wall, True)} stage={self.stage_gate.current}"
                f" member={member} asr_segments={self.asr_segments}"
                f" cards_sent={self.cards_sent} hints_sent={self.hints_sent}")
        with self.heartbeat_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return line

    # -- visual feed --------------------------------------------------
    def on_visual(self, t: float, stage_text: str = "",
                  subtitle_text: str = "", left_strip: str = "",
                  wall: float | None = None) -> None:
        wall = self.clock() if wall is None else wall
        ev, notice = self.stage_gate.update(
            t, visual_text=stage_text, wall=wall)
        if ev is not None:
            self.stage_log.append({"t": t, "wall": wall, "stage": ev.stage,
                                   "basis": ev.basis})
            if notice and self.cfg.stages.get("notice_on_transition", True):
                self.send_text(notice)
                self._last_stage_notice_t = t
            if ev.stage == "recess":
                # 進入休息：收尾目前輪次（若有）但不發新卡
                pass
        if subtitle_text:
            self.last_subtitle = subtitle_text
            self.last_subtitle_t = t
        if left_strip:
            item = self.responders.observe_left_strip(left_strip, t)
            if item and self.current_round is not None:
                self.current_round.setdefault("left_strip_seen", []).append(
                    {"t": t, "name": item["name"]})

    # -- segment feed -------------------------------------------------
    def feed_segment(self, start: float, end: float, text: str,
                     voice_member: str = "", ivod_speaking: str = "",
                     strip_confirmed: str = "", stage_text: str = "",
                     subtitle_text: str = "", wall: float | None = None) -> None:
        wall = self.clock() if wall is None else wall
        self.asr_segments += 1
        ev, notice = self.stage_gate.update(
            start, visual_text=stage_text, speech_text=text, wall=wall)
        if ev is not None:
            self.stage_log.append({"t": start, "wall": wall,
                                   "stage": ev.stage, "basis": ev.basis})
            if notice:
                self.send_text(notice)
            if ev.stage in ("discussion", "national_forum", "recess"):
                # 非質詢階段：收掉目前輪次但不發完整卡
                if self.current_round is not None:
                    self._close_round(start, wall, emit=False)
        allowed, reason = self.stage_gate.cards_allowed()
        if not allowed:
            if self.stage_gate.current == "discussion" and re.search(
                    r"決議|照案通過|保留|送協商|表決|通過", text or ""):
                self.discussion_log.append({
                    "t": start, "wall": wall,
                    "conclusion": (text or "")[:120],
                })
            if self.stage_gate.current == "unknown":
                self.discussion_log.append({
                    "t": start, "wall": wall, "stage": "unknown",
                    "note": "階段未定，只記錄不發卡",
                    "text": (text or "")[:120],
                })
            self.heartbeat(wall)
            return

        if subtitle_text:
            self.last_subtitle = subtitle_text
            self.last_subtitle_t = start

        # 身分：IVOD／右姓名條／唱名
        member, evidence = self.identity.resolve(
            start, voice_member=voice_member,
            strip_confirmed=strip_confirmed,
            ivod_speaking=ivod_speaking)
        chair_name = self.cfg.raw.get("chair") or "韓國瑜"
        chair_cues = bool(re.search(
            r"現在休息|請各黨團|國是論壇|登記.*發言.*委員|會議議程|"
            r"現在開始開會|散會|繼續開會|請議事人員|宣讀", text or ""))
        if (member == "主席" or member in (chair_name, "韓國瑜", "江啟臣")
                or (chair_cues and (voice_member in ("主席", "")
                                    or not strip_confirmed))):
            member = f"主席（立法院長{chair_name}）"
            self.identity.current = member
            self.identity.evidence = "主席宣告／主持（院長）"
            if self.current_round is not None:
                self._close_round(start, wall, emit=True)
            self.heartbeat(wall)
            return
        if member == "委員（未辨識）":
            self.unidentified_log.append({
                "t": start, "wall": wall, "evidence": evidence,
                "text": (text or "")[:80]})
        else:
            self.subtitles.known_members = list(self.identity.locked_members)

        # 開場點名預載本輪備詢者候選（前 15 分鐘或本輪尚未有候選）
        if len(self.identity.records) <= 3 or not self.responders.candidates:
            for item in self.responders.preload(text, start, "點名／開場預載"):
                if self.current_round is not None:
                    self.current_round.setdefault("pointed", []).append(item)

        # 委員點名、主席請答復、實際答話內容
        pointed = self.responders.preload(text, start, "委員點名") \
            if re.search(r"(請|點名|有請|邀請)[^。]{0,20}(部長|院長|副院長|主委|"
                         r"主任委員|總裁|主計長|人事長|委員長)", text or "") \
            else []
        self.responders.observe_chair_invite(text or "", start)
        self.responders.observe_content(text or "", start)

        # 新委員＝新的一輪（長輪次增量，輪末才組裝）
        if member != "委員（未辨識）":
            if self.current_round is None or \
                    self.current_round["member"] != member:
                if self.current_round is not None:
                    self._close_round(start, wall, emit=True)
                self._open_round(member, start, wall, evidence)
        if self.current_round is None:
            # 尚未辨識委員但已在施政質詢：先暫存不發卡
            self.heartbeat(wall)
            return
        rnd = self.current_round
        rnd["end_sec"] = end
        rnd["end_wall"] = wall
        rnd["segments"].append({"start": start, "end": end, "text": text or "",
                                "wall": wall})
        rnd["text"] = (rnd.get("text", "") + " " + (text or "")).strip()
        for item in pointed:
            if item not in rnd.setdefault("pointed", []):
                rnd["pointed"].append(item)

        # 字幕仲裁：只標不一致，不覆寫 ASR
        sub = subtitle_text or self.last_subtitle
        if sub and text:
            cmp = self.subtitles.compare(text, sub)
            if cmp.get("mismatches") or cmp.get("matches"):
                self.subtitle_log.append({
                    "t": start, "member": member,
                    "matches": cmp["matches"],
                    "mismatches": cmp["mismatches"],
                })
                if cmp["mismatches"]:
                    rnd.setdefault("subtitle_marks", []).append(
                        f"【字幕不一致 {format_hms(start)}："
                        + "、".join(cmp["mismatches"][:4]) + "】")
                if cmp["confidence_delta"]:
                    rnd["confidence"] = rnd.get("confidence", 1.0) + 0.1

        # 訊號分層
        sig = match_signals(text or "", self.cfg)
        if sig.any_hit:
            self.signal_log.append({
                "t": start, "wall": wall, "member": member,
                "strong": sig.strong, "weak": sig.weak,
                "escalated": sig.escalated,
                "unescalated": sig.unescalated,
                "reasons": sig.reasons,
                "text": (text or "")[:120],
            })
            rnd["signals"].append((start, sig))
            should_hint = (sig.any_hit if self.no_filter else sig.instant)
            if should_hint:
                self._send_hint(rnd, sig, text or "", start, wall)
        # 議題切分訊號
        if re.search(r"接下來問|下一個問題|再請教|請[^。]{0,6}(部長|院長)"
                     r"|時間.{0,4}(提醒|到|剩)|主席", text or "") and \
                rnd.get("last_incremental_t", 0) and \
                start - rnd["last_incremental_t"] >= 10:
            self._incremental(rnd, start, wall, reason="議題／部會切換訊號")
        elif start - rnd.get("last_incremental_t", rnd["start_sec"]) \
                >= self.incremental_seconds:
            self._incremental(rnd, start, wall, reason="3–5 分鐘增量")
        self.heartbeat(wall)

    def _open_round(self, member: str, start: float, wall: float,
                    evidence: str) -> None:
        self.responders.speakers = []
        self.responders._current = None
        self.responders.handovers = []
        self.current_round = {
            "member": member, "start_sec": start, "end_sec": start,
            "start_wall": wall, "end_wall": wall, "evidence": evidence,
            "segments": [], "text": "", "signals": [],
            "subtitle_marks": [], "pointed": [],
            "last_incremental_t": start, "incremental": [],
            "hint_sent": set(), "confidence": 1.0,
        }

    def _send_hint(self, rnd: dict, sig: SignalResult, text: str,
                   t: float, wall: float) -> None:
        key = tuple(sig.strong or sig.escalated or sig.weak)
        if not key or (key, int(t // 60)) in rnd["hint_sent"]:
            return
        rnd["hint_sent"].add((key, int(t // 60)))
        cid = f"H{len(self.hint_log) + 1:04d}"
        t_hit = wall
        # 身分確認（已鎖定）
        t_identity = self.clock()
        self.timing.span(card_id=cid, kind="instant_hint", phase="signal_hit→identity",
                         local_or_cloud="local", start=t_hit, end=t_identity,
                         stage=self.stage_gate.current, member=rnd["member"],
                         video_time=format_hms(t),
                         note="強訊號命中→身分確認")
        t_gen0 = self.clock()
        topic = next((w for w in self.cfg.weak if w.lower() in text.lower()), "")
        if not topic:
            topic = (sig.strong[0] if sig.strong else "")
        agency_text = ""
        if sig.strong:
            agency_text = f"點名{sig.strong[0]}"
        elif sig.escalated:
            agency_text = f"提及{'、'.join(sig.escalated[:2])}"
        sentence = agency_text
        hint = build_instant_hint(
            {"member": rnd["member"]}, sig, topic, t, wall,
            mode_label=self.cfg.mode_label, stage=self.stage_gate.current,
            sentence=sentence)
        t_gen1 = self.clock()
        self.timing.span(card_id=cid, kind="instant_hint", phase="hint_generate",
                         local_or_cloud="local", start=t_gen0, end=t_gen1,
                         stage=self.stage_gate.current, member=rnd["member"],
                         video_time=format_hms(t))
        t_send0 = self.clock()
        ok = self.send_text(hint)
        t_send1 = self.clock()
        self.timing.span(card_id=cid, kind="instant_hint", phase="send",
                         local_or_cloud="network", start=t_send0, end=t_send1,
                         stage=self.stage_gate.current, member=rnd["member"],
                         video_time=format_hms(t))
        self.hints_sent += 1
        self.hint_log.append({
            "id": cid, "t": t, "wall": wall, "member": rnd["member"],
            "strong": sig.strong, "weak": sig.weak,
            "escalated": sig.escalated, "text": hint, "sent_ok": ok,
            "timing_total_ms": round((t_send1 - wall) * 1000, 1),
        })

    def _incremental(self, rnd: dict, t: float, wall: float,
                     reason: str) -> None:
        rnd["last_incremental_t"] = t
        cid = f"I{len(self.incremental_log) + 1:04d}"
        text = rnd.get("text") or ""
        t0 = self.clock()
        if self.enable_llm and text:
            sig = SignalResult()
            struct, source = structure_turn(
                text[-6000:], self.cfg, [], relation_for(sig, text, self.cfg),
                sig, call_glm=self.call_glm, call_gemini=self.call_gemini,
                call_ollama=self.call_ollama)
            local = "cloud" if source in (SOURCE_GEMINI, SOURCE_GLM) else "local"
        else:
            struct = {"summary": text[-300:]}
            source = SOURCE_RULE
            local = "local"
        t1 = self.clock()
        self.timing.span(card_id=cid, kind="incremental", phase="summarize",
                         local_or_cloud=local, start=t0, end=t1,
                         stage=self.stage_gate.current, source=source,
                         member=rnd["member"], video_time=format_hms(t),
                         note=reason)
        rec = {"id": cid, "t": t, "wall": wall, "reason": reason,
               "source": source, "summary": struct, "start": rnd["start_sec"],
               "end": rnd["end_sec"]}
        rnd.setdefault("incremental", []).append(rec)
        self.incremental_log.append(rec)

    # -- round close / cards ------------------------------------------
    def _close_round(self, end_sec: float, wall: float, emit: bool = True) -> None:
        rnd = self.current_round
        self.current_round = None
        if rnd is None:
            return
        rnd["end_sec"] = max(rnd["end_sec"], end_sec)
        rnd["text"] = (rnd.get("text") or "").strip()
        self.rounds.append({k: v for k, v in rnd.items()
                            if k not in ("signals",)})
        if not emit:
            return
        sig_all = SignalResult()
        for _t, s in rnd.get("signals", []):
            sig_all.strong += [x for x in s.strong if x not in sig_all.strong]
            sig_all.weak += [x for x in s.weak if x not in sig_all.weak]
            sig_all.escalated += [x for x in s.escalated
                                  if x not in sig_all.escalated]
            sig_all.unescalated += [x for x in s.unescalated
                                    if x not in sig_all.unescalated]
        relation = relation_for(sig_all, rnd.get("text", ""), self.cfg)
        if not self.no_filter and relation == "無關":
            # 無關輪次不發完整卡，僅會後彙整列題名
            self.card_log.append({
                "kind": "round_turn_skipped", "member": rnd["member"],
                "start_sec": rnd["start_sec"], "end_sec": rnd["end_sec"],
                "reason": "與本署無關（過濾中，會後彙整列題名）",
                "title": (rnd.get("text") or "")[:40],
            })
            return
        self._emit_card(rnd, sig_all, relation, end_sec, wall)

    def _emit_card(self, rnd: dict, sig_all: SignalResult, relation: str,
                   end_sec: float, wall: float) -> None:
        cid = f"C{self.cards_sent + 1:04d}"
        t_end_video = rnd["end_sec"]
        t_end_wall = rnd.get("end_wall") or wall
        # 質詢結束→ASR 完成（本機；Breeze 已即時完成）
        t_asr_done = self.clock()
        self.timing.span(card_id=cid, kind="round_card", phase="turn_end→asr_done",
                         local_or_cloud="local", start=t_end_wall, end=t_asr_done,
                         stage=self.stage_gate.current, member=rnd["member"],
                         video_time=format_hms(t_end_video))
        t_id0 = self.clock()
        t_id1 = self.clock()
        self.timing.span(card_id=cid, kind="round_card", phase="identity_lock",
                         local_or_cloud="local", start=t_id0, end=t_id1,
                         stage=self.stage_gate.current, member=rnd["member"],
                         video_time=format_hms(t_end_video))
        roles = self.responders.responder_roles(sig_all.strong)
        t_llm0 = self.clock()
        source = SOURCE_RULE
        struct = None
        text = rnd.get("text") or ""
        if self.enable_llm and text:
            struct, source = structure_turn(
                text, self.cfg, roles, relation, sig_all,
                call_glm=self.call_glm, call_gemini=self.call_gemini,
                call_ollama=self.call_ollama)
        else:
            struct = _rule_structure(text, self.cfg, roles, relation, sig_all)
            source = SOURCE_RULE
        t_llm1 = self.clock()
        self.timing.span(
            card_id=cid, kind="round_card", phase="summarize",
            local_or_cloud=("cloud" if source in (SOURCE_GEMINI, SOURCE_GLM) else "local"),
            start=t_llm0, end=t_llm1, stage=self.stage_gate.current,
            source=source, member=rnd["member"],
            video_time=format_hms(t_end_video), note=f"source={source}")
        # 組裝：合併 responder 交接時間／原因
        role_by_name = {r["name"]: r for r in roles}
        responders = []
        for r in struct.get("responders") or []:
            rr = dict(r)
            role = role_by_name.get(rr.get("name", ""))
            if role:
                rr.setdefault("role", role.get("role"))
                if role.get("t") is not None and not rr.get("handover_time"):
                    rr["handover_time"] = format_hms(role["t"])
                if role.get("reason") and not rr.get("handover_reason"):
                    rr["handover_reason"] = role["reason"]
            responders.append(rr)
        card = {
            "member": rnd["member"],
            "party": _party_of(rnd["member"], self.cfg),
            "joint_members": rnd.get("joint_members") or [rnd["member"]],
            "start_sec": rnd["start_sec"], "end_sec": rnd["end_sec"],
            "stage": self.stage_gate.current,
            "relation": struct.get("relation") or relation,
            "topics": struct.get("topics") or [],
            "responders": responders,
            "commitments": struct.get("commitments") or [],
            "assignment": assignment_for(text, self.cfg),
            "marks": list(rnd.get("subtitle_marks") or []),
            "end_wall": t_end_wall,
            "source": source,
        }
        t_guard0 = self.clock()
        card = guard_card(card, text, sig_all.strong)
        t_guard1 = self.clock()
        self.timing.span(card_id=cid, kind="round_card", phase="guardrail",
                         local_or_cloud="local", start=t_guard0, end=t_guard1,
                         stage=self.stage_gate.current, source=source,
                         member=rnd["member"], video_time=format_hms(t_end_video),
                         note="機關名＋數字護欄")
        link = ""
        if self.video_url:
            from .notify import youtube_timestamp_link
            link = youtube_timestamp_link(self.video_url, rnd["start_sec"])
        # 送出（先算文字時間，再送 Google Chat / 選用 LINE）
        t_send0 = self.clock()
        gtext = build_card_text(
            card, mode_label=self.cfg.mode_label, stage=self.stage_gate.current,
            source_label=source, include_internal=True, sent_wall=t_send0,
            video_link=link)
        ok = self.send_text(gtext) if self.gchat_send is not None else True
        t_send1 = self.clock()
        self.timing.span(card_id=cid, kind="round_card", phase="send_gchat",
                         local_or_cloud="network", start=t_send0, end=t_send1,
                         stage=self.stage_gate.current, source=source,
                         member=rnd["member"], video_time=format_hms(t_end_video))
        line_text = None
        line_sent_wall = None
        if self.line_enabled and self.line_send is not None:
            line_text = build_card_text(
                card, mode_label=self.cfg.mode_label,
                stage=self.stage_gate.current, source_label=source,
                include_internal=False, sent_wall=self.clock(),
                video_link=link)
            t_l0 = self.clock()
            try:
                self.line_send(line_text)
            except Exception as exc:
                print(f"[院會] LINE 發送失敗：{exc!r}", file=sys.stderr)
            t_l1 = self.clock()
            line_sent_wall = t_l0
            self.timing.span(card_id=cid, kind="round_card", phase="send_line",
                             local_or_cloud="network", start=t_l0, end=t_l1,
                             stage=self.stage_gate.current, source=source,
                             member=rnd["member"],
                             video_time=format_hms(t_end_video))
        self.cards_sent += 1
        self.card_log.append({
            "id": cid, "kind": "round_card", "member": rnd["member"],
            "stage": self.stage_gate.current, "source": source,
            "relation": card.get("relation"),
            "start_sec": rnd["start_sec"], "end_sec": rnd["end_sec"],
            "end_wall": t_end_wall, "sent_wall": t_send0,
            "latency_sec": round(t_send0 - t_end_wall, 3),
            "text": gtext,
            "line_text": line_text,
            "line_sent_wall": line_sent_wall,
            "timing_total_ms": self.timing.total(
                cid, ["turn_end→asr_done", "identity_lock", "summarize",
                      "guardrail", "send_gchat"]),
            "card": card,
        })

    # -- flush / reports ---------------------------------------------
    def flush(self, wall: float | None = None) -> None:
        wall = self.clock() if wall is None else wall
        if self.current_round is not None:
            self._close_round(self.current_round.get("end_sec", 0.0),
                              wall, emit=True)
        self.heartbeat(wall, force=True)
        self.write_outputs()

    def write_outputs(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        # 即時提示
        hint_lines = [h["text"] for h in self.hint_log]
        (self.out_dir / "instant_hints.md").write_text(
            "\n\n---\n\n".join(hint_lines) or "（無即時提示）\n",
            encoding="utf-8")
        with (self.out_dir / "instant_hints.jsonl").open(
                "w", encoding="utf-8") as fh:
            for h in self.hint_log:
                fh.write(json.dumps(h, ensure_ascii=False) + "\n")
        # 輪末卡
        cards = [c for c in self.card_log if c.get("kind") == "round_card"]
        (self.out_dir / "cards.md").write_text(
            "\n\n---\n\n".join(
                f"<!-- {c['id']} -->\n{c['text']}" for c in cards)
            or "（無輪末卡）\n", encoding="utf-8")
        with (self.out_dir / "cards.jsonl").open("w", encoding="utf-8") as fh:
            for c in self.card_log:
                fh.write(json.dumps(c, ensure_ascii=False) + "\n")
        # 階段紀錄
        with (self.out_dir / "stage_log.jsonl").open("w", encoding="utf-8") as fh:
            for e in self.stage_log:
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        # 訊號清單
        with (self.out_dir / "signals.jsonl").open("w", encoding="utf-8") as fh:
            for e in self.signal_log:
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        strong_hits = [e for e in self.signal_log if e.get("strong")]
        unesc = [e for e in self.signal_log if e.get("unescalated")]
        esc = [e for e in self.signal_log if e.get("escalated")]
        (self.out_dir / "signals_report.md").write_text(
            "# 訊號清單\n\n"
            f"- 強訊號命中段落數：{len(strong_hits)}\n"
            + "\n".join(f"  - {format_hms(e['t'])} {e['member']}："
                        f"{'、'.join(e['strong'])}｜{(e.get('text') or '')[:50]}"
                        for e in strong_hits) + "\n\n"
            f"- 弱訊號升級（{len(esc)} 段）：\n"
            + ("\n".join(f"  - {format_hms(e['t'])} {e['member']}："
                         f"{'、'.join(e['escalated'])}｜"
                         + "；".join(f"{k}={v}" for k, v in
                                     (e.get('reasons') or {}).items()
                                     if k in e.get('escalated', []))
                         for e in esc) or "  - （無）") + "\n\n"
            f"- 弱訊號未升級（{len(unesc)} 段）：\n"
            + ("\n".join(f"  - {format_hms(e['t'])} {e['member']}："
                         f"{'、'.join(e['unescalated'])}｜"
                         "弱訊號單獨出現，不發即時提示"
                         for e in unesc) or "  - （無）") + "\n",
            encoding="utf-8")
        # 未辨識清單
        (self.out_dir / "unidentified.md").write_text(
            "# 委員未辨識段落\n\n"
            + ("\n".join(f"- {format_hms(x['t'])}：{x['evidence']}｜"
                         f"{x.get('text', '')}" for x in self.unidentified_log)
               or "（無）") + "\n", encoding="utf-8")
        # 討論事項結論
        with (self.out_dir / "discussion_log.jsonl").open(
                "w", encoding="utf-8") as fh:
            for e in self.discussion_log:
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        # 增量摘要
        with (self.out_dir / "incremental.jsonl").open(
                "w", encoding="utf-8") as fh:
            for e in self.incremental_log:
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        self.write_prep_report()
        stats = self.timing.stats()
        (self.out_dir / "timing_stats.json").write_text(
            json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
        (self.out_dir / "report.md").write_text(
            self.build_report(), encoding="utf-8")

    def write_prep_report(self) -> None:
        pass

    def build_report(self) -> str:
        cards = [c for c in self.card_log if c.get("kind") == "round_card"]
        lat = [c["latency_sec"] for c in cards]
        within = [x for x in lat if x <= 120]
        lines = [
            "# 院會模式執行報告（本機產出）", "",
            f"- 模式：{self.cfg.mode_label}",
            f"- 階段切換 {len(self.stage_log)} 次；輪末卡 {len(cards)} 張；"
            f"即時提示 {len(self.hint_log)} 則；ASR 段數 {self.asr_segments}",
            f"- 質詢結束→Google Chat 送出：{len(within)}/{len(lat)} 張 ≤2 分鐘"
            + (f"（平均 {statistics.mean(lat):.1f}s、最大 {max(lat):.1f}s）"
               if lat else "（無卡）"),
            f"- 未辨識段落：{len(self.unidentified_log)} 段",
            "",
            "## 卡片與耗時",
        ]
        for c in cards:
            lines.append(
                f"- {c['id']} {c['member']}｜結束 {format_clock(c['end_wall'])}"
                f"｜送出 {format_clock(c['sent_wall'])}"
                f"｜差 {c['latency_sec']:.2f}s｜來源 {c['source']}")
        lines += ["", "## 即時提示",
                  f"共 {len(self.hint_log)} 則"]
        for h in self.hint_log:
            lines.append(f"- {h['id']} 影片 {format_hms(h['t'])}"
                         f"｜送出 {format_clock(h['wall'])}"
                         f"｜總耗時 {h['timing_total_ms']} ms")
        lines += ["", "## 階段切換"]
        for e in self.stage_log:
            lines.append(f"- {format_hms(e['t'])} → {e['stage']}（{e['basis']}）")
        return "\n".join(lines) + "\n"
