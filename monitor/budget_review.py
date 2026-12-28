"""預算審查模式（meeting_type=budget，2026-12-28 交通委員會）。

預算審查與一般質詢不同：逐案／逐科目處理（提案說明→機關回應→凍結／刪減／
保留／主決議／照列→處理結果），沒有「一人一輪固定質詢時間」。
本模組不套質詢輪次邏輯，改以「預算案」為卡片單位：
- 以機關（數位產業署／工程會…）＋案件切分訊號切案；
- 偵測處理結果（凍結／刪減／保留送協商／主決議／附帶決議／照列…）；
- 有結果或換案／結束時發「預算審查完整卡」；本署相關案開始討論先發即時提示；
- 金額／%／條號護欄：卡上數字必須原文可溯源，否則標【待核對】；
- 雙通道（Google Chat 含內部應分派；LINE 只公開事實）；
- 寫回 SQLite alerts/line_pushes/gchat_pushes 供狀態 UI 顯示。
"""
from __future__ import annotations

import json
import re
from .budget_fsm import (StrictBudgetTracker as _FsmTracker,
                         build_card_from_case as _fsm_card)
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

MODE_LABEL = "預算審查"


def _hms(sec: float) -> str:
    t = int(max(0.0, sec))
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def _clock(ts: float | None = None, ms: bool = False) -> str:
    ts = time.time() if ts is None else ts
    dt = datetime.fromtimestamp(ts)
    if ms:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(dt.microsecond/1000):03d}"
    return dt.strftime("%H:%M:%S")


def _norm_num(text: str) -> str:
    """中文數字＋金額/百分比 → 阿拉伯數字（泛用量詞保留）。"""
    cn = {"一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6,
          "七": 7, "八": 8, "九": 9, "十": 10, "百": 100, "千": 1000}
    if not text:
        return ""
    out = text
    for k in ("一個", "一次", "一件", "一種", "一位", "一批", "一起", "一定"):
        out = out.replace(k, k.replace("一", "\u0001"))
    unit = r"(?:億|萬|千|元|%|％|年|月|日|條|項|款|倍|人|家|件|次|個|小時|分鐘|天|週)"
    def repl(m):
        raw = m.group(1)
        if raw == "十":
            return "10"
        if raw.startswith("十"):
            return str(10 + cn.get(raw[1], 0))
        if raw.endswith("十") and len(raw) == 2:
            return str(cn.get(raw[0], 0) * 10)
        total, cur = 0, 0
        for c in raw:
            v = cn[c]
            if v >= 10:
                total += (cur or 1) * v
                cur = 0
            else:
                cur += v
        return str(total + cur)
    out = re.sub(rf"([一二兩三四五六七八九十百千]+)(?={unit})", repl, out)
    return out.replace("\u0001", "一")


@dataclass
class BudgetConfig:
    raw: dict = field(default_factory=dict)
    mode_label: str = MODE_LABEL
    agencies: dict = field(default_factory=dict)
    primary_agency: str = "數位產業署"
    strong_signals: list = field(default_factory=list)
    results: list = field(default_factory=list)
    case_switch: list = field(default_factory=list)
    commitments: list = field(default_factory=list)
    relation_direct: list = field(default_factory=list)
    responders: list = field(default_factory=list)
    answer_cues: list = field(default_factory=list)
    catalog_path: str = ""
    legislators_file: str = ""

    @classmethod
    def load(cls, path: str | Path) -> "BudgetConfig":
        import yaml
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        cfg = cls.from_dict(data)
        cp = data.get("proposal_catalog")
        if cp:
            cfg.catalog_path = str(Path(path).resolve().parent / str(cp))
        lf = data.get("legislators_file")
        if lf:
            cfg.legislators_file = str(Path(path).resolve().parent / str(lf))
        return cfg

    @classmethod
    def from_dict(cls, data: dict) -> "BudgetConfig":
        cfg = cls(raw=data)
        cfg.mode_label = data.get("mode_label") or MODE_LABEL
        cfg.agencies = data.get("agencies") or {}
        cfg.primary_agency = data.get("primary_agency") or "數位產業署"
        cfg.strong_signals = [str(x) for x in data.get("strong_signals") or []]
        cfg.results = data.get("results") or []
        cfg.case_switch = [str(x) for x in data.get("case_switch_patterns") or []]
        cfg.commitments = [str(x) for x in data.get("commitment_patterns") or []]
        cfg.relation_direct = [str(x) for x in data.get("relation_direct") or []]
        cfg.responders = [str(x) for x in data.get("responder_officials") or []]
        cfg.answer_cues = [str(x) for x in data.get("answer_cues") or []]
        return cfg

    def agency_from_text(self, text: str) -> str:
        for agency, meta in self.agencies.items():
            if agency == "default":
                continue
            for a in meta.get("aliases") or []:
                if a and a in (text or ""):
                    return agency
        return ""

    def agency_meta(self, agency: str) -> dict:
        return self.agencies.get(agency) or self.agencies.get("default") or {}

    def detect_results(self, text: str) -> list[str]:
        found = []
        for item in self.results:
            key = item.get("key", "")
            for pat in item.get("patterns") or []:
                if re.search(pat, text or ""):
                    if key and key not in found:
                        found.append(key)
                    break
        return found

    def detect_commitments(self, text: str) -> list[str]:
        out = []
        for pat in self.commitments:
            m = re.search(pat, text or "")
            if m:
                s = m.group(0).strip()
                if s and s not in out:
                    out.append(s)
        return out


@dataclass
class BudgetCase:
    agency: str
    start_sec: float
    start_wall: float
    end_sec: float = 0.0
    end_wall: float = 0.0
    segments: list = field(default_factory=list)
    text: str = ""
    proposers: list = field(default_factory=list)
    responses: list = field(default_factory=list)
    results: list = field(default_factory=list)
    result_evidence: list = field(default_factory=list)
    commitments: list = field(default_factory=list)
    hint_sent: bool = False
    card_sent: bool = False
    strong_hit: bool = False
    proposal_numbers: list = field(default_factory=list)
    suggestions: list = field(default_factory=list)      # 建議凍結/刪減數
    adjustments: list = field(default_factory=list)      # 調整/取消/整併
    merges: list = field(default_factory=list)           # 提案整併
    cancelled: list = field(default_factory=list)        # 取消/撤案
    catalog_refs: dict = field(default_factory=dict)      # 會前預載提案資料
    group_label: str = ""          # 例如「第1-6案」
    topic: str = ""                # 例如「出國經費」
    final_detail: str = ""         # 例如「凍結200萬（以1128萬為基數，報告後始得動支）」
    skipped_nos: list = field(default_factory=list)
    important_seen: set = field(default_factory=set)
    last_card_sig: tuple = ()
    last_emit_wall: float = 0.0
    update_count: int = 0


class BudgetReviewSession:
    """預算審查主控；介面與 pipeline 的 `plenary=` 掛鉤相容。"""

    def __init__(self, cfg: BudgetConfig, *, store=None, session_id: int | None = None,
                 gchat_send=None, line_send=None, line_target: str = "",
                 out_dir: str | Path = "outputs/budget",
                 source_url: str = "", video_url: str = "",
                 meeting: str = "交通委員會 115/12/28 預算審查",
                 clock=time.time, heartbeat_seconds: float = 60.0,
                 llm_call=None):
        self.cfg = cfg
        self.store = store
        self.session_id = session_id
        self.gchat_send = gchat_send
        self.line_send = line_send
        self.line_target = line_target
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.source_url = source_url
        self.video_url = video_url or source_url
        self.meeting = meeting
        self.clock = clock
        self.heartbeat_seconds = heartbeat_seconds
        self.llm_call = llm_call
        self.observe_only = bool(cfg.raw.get("observe_only"))
        self.confirm_before_send = bool(cfg.raw.get("confirm_before_send"))
        self.current: BudgetCase | None = None
        self.cases: list[dict] = []
        self.card_log: list[dict] = []
        self.hint_log: list[dict] = []
        self.timing_rows: list[dict] = []
        self.asr_segments = 0
        self.cards_sent = 0
        self.hints_sent = 0
        self.heartbeat_last = 0.0
        self.paused = False
        self.heartbeat_path = self.out_dir / "heartbeat.log"
        self.timing_path = self.out_dir / "timing.csv"
        self.transcript_txt = self.out_dir / "transcript.txt"
        self.transcript_jsonl = self.out_dir / "transcript.jsonl"
        self.proposals_jsonl = self.out_dir / "proposals.jsonl"
        self.timeline_md = self.out_dir / "proposal_timeline.md"
        self.transcript_rows: list[dict] = []
        self.proposal_events: list[dict] = []
        self.important_log: list[dict] = []
        self.catalog: dict = {}
        self.catalog_mentioned: dict = {}
        self.legislators: set = set()
        try:
            if cfg.legislators_file and Path(cfg.legislators_file).exists():
                import yaml as _yaml
                _ld = _yaml.safe_load(Path(cfg.legislators_file).read_text(encoding="utf-8")) or {}
                self.legislators = set(str(x) for x in (_ld.get("all_members") or []))
        except Exception:
            pass
        self.target_agencies = list(cfg.raw.get("target_agencies")
                                    or [cfg.primary_agency])
        self.fsm = _FsmTracker(catalog=self.catalog,
                               legislators=self.legislators,
                               target_agencies=self.target_agencies)
        self._sent_card_texts: set = set()
        self.agenda_agencies = list(cfg.raw.get("agenda_agencies")
                                    or self.target_agencies)
        self.skipped_proposals: list[dict] = []
        self.last_introduced_member = ""
        self.current_agenda_agency = ""
        try:
            if cfg.catalog_path and Path(cfg.catalog_path).exists():
                self.catalog = json.loads(
                    Path(cfg.catalog_path).read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[預算審查] 會前提案目錄載入失敗：{exc!r}", file=sys.stderr)

    # --- pipeline hook interface ------------------------------------
    def on_visual(self, t: float, stage_text: str = "",
                  subtitle_text: str = "", left_strip: str = "",
                  wall: float | None = None) -> None:
        # 預算審查：畫面 OCR 僅作為字幕輔助（不覆寫 ASR），階段由主席宣告/時間控制
        pass

    def heartbeat(self, wall: float | None = None, force: bool = False) -> str:
        wall = self.clock() if wall is None else wall
        if not force and wall - self.heartbeat_last < self.heartbeat_seconds:
            return ""
        self.heartbeat_last = wall
        agency = self.current.agency if self.current else "—"
        line = (f"{_clock(wall, True)} stage=budget_review agency={agency} "
                f"asr_segments={self.asr_segments} cards_sent={self.cards_sent} "
                f"hints_sent={self.hints_sent} paused={self.paused}")
        with self.heartbeat_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return line

    def _write_transcript(self, start: float, end: float, wall: float,
                          member: str, raw: str, display: str) -> None:
        """即時寫入逐字稿（txt＋jsonl）；原文為 Breeze ASR，不改寫。"""
        rec = {
            "video_start": round(start, 2), "video_end": round(end, 2),
            "video_time": _hms(start),
            "wall_clock": _clock(wall),
            "wall_ts": round(wall, 3),
            "member": member or "",
            "text": raw or "",
            "display": display or "",
        }
        self.transcript_rows.append(rec)
        line = (f"[影片 {_hms(start)}｜牆鐘 {_clock(wall)}] "
                f"[{member or '未辨識'}] {raw or ''}")
        with self.transcript_txt.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        with self.transcript_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # 提案號碼／凍結刪減數建議／調整、取消、整併 解析（預算審查核心）
    _RE_PROPOSAL_NO = re.compile(
        r"(?:第\s*([0-9一二三四五六七八九十百]+)\s*案|"
        r"提案\s*第?\s*([0-9一二三四五六七八九十百]+)\s*號?|"
        r"案號\s*([0-9一二三四五六七八九十百]+)|"
        r"編號\s*([0-9一二三四五六七八九十百]+))")
    _AMOUNT = r"(?:新台幣)?\s*[0-9,]+(?:\.\d+)?\s*(?:億|萬|千|元|%|％)?"
    _RE_AMOUNT = re.compile(
        r"(凍結|刪減|減列|核減|刪除|保留)[^，。；\n]{0,12}?"
        r"([0-9,]+(?:\.\d+)?\s*(?:億|萬|千|元)?|[0-9]+(?:\.[0-9]+)?\s*[%％])")
    _RE_ADJUST = re.compile(
        r"(調整為|改為|修正為|降為|提高為|減為|增為)[^，。；\n]{0,8}?"
        r"([0-9,]+(?:\.\d+)?\s*(?:億|萬|千|元)?|[0-9]+(?:\.[0-9]+)?\s*[%％])")
    _RE_CANCEL = re.compile(
        r"(取消凍結|取消刪減|取消|撤案|撤回|不凍結|不刪減|免予刪減|免刪|"
        r"不予凍結|不予刪減|照列|照原列|一毛不刪)")
    _RE_MERGE = re.compile(r"(整併|合併|併案|併入|併同|統整|整合為一案|合併處理)")

    def _extract_proposal_events(self, case: BudgetCase, start: float,
                                 wall: float, member: str, text: str) -> list[dict]:
        events: list[dict] = []
        if not text:
            return events
        for m in self._RE_PROPOSAL_NO.finditer(text):
            num = next((g for g in m.groups() if g), "")
            if num and num not in case.proposal_numbers:
                case.proposal_numbers.append(num)
                events.append({"type": "proposal_no", "number": num,
                               "text": m.group(0), "t": start, "wall": wall,
                               "member": member})
        # 數產自編編號（數產45）→ 交委會序號 → 會前預載提案
        for m in re.finditer(r"數產\s*([0-9]{1,2})", text):
            zb = f"{int(m.group(1)):02d}"
            jn = (self.catalog.get("by_zibian") or {}).get(zb)
            if jn and jn not in case.proposal_numbers:
                case.proposal_numbers.append(jn)
                events.append({"type": "proposal_no", "number": jn,
                               "text": m.group(0) + f"（數產{zb}→第{jn}案）",
                               "t": start, "wall": wall, "member": member})
        # 與會前預載提案目錄對照
        by_no = self.catalog.get("by_no") or {}
        for num in list(case.proposal_numbers):
            rec = by_no.get(str(num))
            if rec and str(num) not in case.catalog_refs and (
                    not case.agency or case.agency == "數位產業署"
                    or "數產" in text or "數位產業署" in text):
                case.catalog_refs[str(num)] = rec
                self.catalog_mentioned[str(num)] = {
                    "t": start, "video_time": _hms(start),
                    "wall_clock": _clock(wall), "member": member,
                    "case_ref": id(case),
                }
        for m in self._RE_AMOUNT.finditer(text):
            action, amount = m.group(1), re.sub(r"\s+", "", m.group(2))
            ev = {"type": "suggestion", "action": action,
                  "amount": amount, "text": m.group(0), "t": start,
                  "wall": wall, "member": member}
            case.suggestions.append(ev)
            events.append(ev)
        for m in self._RE_ADJUST.finditer(text):
            action, amount = m.group(1), re.sub(r"\s+", "", m.group(2))
            ev = {"type": "adjustment", "action": action,
                  "amount": amount, "text": m.group(0), "t": start,
                  "wall": wall, "member": member}
            case.adjustments.append(ev)
            events.append(ev)
        for m in self._RE_CANCEL.finditer(text):
            ev = {"type": "cancel_or_pass", "text": m.group(0),
                  "t": start, "wall": wall, "member": member}
            case.cancelled.append(ev)
            events.append(ev)
        for m in self._RE_MERGE.finditer(text):
            ev = {"type": "merge", "text": m.group(0), "t": start,
                  "wall": wall, "member": member}
            case.merges.append(ev)
            events.append(ev)
        for ev in events:
            ev["video_time"] = _hms(start)
            ev["wall_clock"] = _clock(wall)
            self.proposal_events.append(ev)
            with self.proposals_jsonl.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        if events:
            self._write_timeline()
        return events

    def _write_timeline(self) -> None:
        lines = ["# 預算提案／凍結刪減數 事件時間軸（逐字稿對照用）", "",
                 "| 影片時間 | 牆鐘 | 委員 | 類型 | 內容 | 原文 |",
                 "|---|---|---|---|---|---|"]
        label = {"proposal_no": "提案號碼", "suggestion": "凍結／刪減建議",
                 "adjustment": "數額調整", "cancel_or_pass": "取消／照列",
                 "merge": "提案整併"}
        for ev in self.proposal_events:
            lines.append(
                f"| {ev.get('video_time','')} | {ev.get('wall_clock','')} | "
                f"{ev.get('member','')} | {label.get(ev.get('type'),ev.get('type'))} | "
                f"{ev.get('action','')}{ev.get('amount','')} "
                f"{ev.get('number','')} | {str(ev.get('text','')).replace('|','／')} |")
        lines += ["", "> 事件由 ASR 原文規則抽取；最終結果請以逐字稿前後文與主席宣布為準。"]
        self.timeline_md.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _new_case(self, agency: str, start: float, wall: float) -> BudgetCase:
        return BudgetCase(agency=agency, start_sec=start, start_wall=wall)

    _RE_RANGE = re.compile(
        r"第?\s*([0-9一二三四五六七八九十百]+)\s*(?:案)?\s*(?:[-~至到、,，]|到|至)\s*"
        r"第?\s*([0-9一二三四五六七八九十百]+)\s*案")
    _RE_SKIP = re.compile(
        r"第?\s*([0-9一二三四五六七八九十百]+)\s*案[^。；\n]{0,24}"
        r"(?:委員不在|不在場|未出席|請假|不處理|跳過|略過)")
    _RE_INTRO = re.compile(r"(?:請|有請|邀請)\s*([\u4e00-\u9fff]{2,4})\s*委員")
    _RE_THANKS = re.compile(r"(?:謝謝|感謝)\s*([\u4e00-\u9fff]{2,4})\s*委員")
    _AMT_PAT = r"[0-9,]+(?:\.\d+)?\s*(?:(?:億|萬|千)元?|元|%|％)?"
    _RE_BASE = re.compile(r"(?:以|用|按|就)?\s*(" + _AMT_PAT + r")\s*(?:當作|作為|為)?\s*基數")
    _RE_FREEZE_AMT = re.compile(r"凍結\s*(?:數額|金額)?\s*(?:新台幣)?\s*(" + _AMT_PAT + r")")
    _RE_COND = re.compile(r"(報告後始得動支|書面報告後始得動支|專案報告後始得動支|"
                          r"經[^，。]{0,8}同意後始得動支|始得動支|始得支用)")
    _PROC_RE = re.compile(
        r"開會|宣讀|議事錄|報告事項|討論事項|程序|散會|休息|列席|出席委員|"
        r"法定人數|上次會議|確認議事錄|宣讀上次|現在開會|會議開始|主席宣告")
    _SUBSTANCE_RE = re.compile(
        r"凍結|刪減|減列|核減|保留|主決議|附帶決議|合併|整併|併案|併入|"
        r"撤案|取消凍結|取消刪減|照列|照案通過|第\s*[0-9一二三四五六七八九十]+\s*案|"
        r"數產\s*[0-9]{1,2}|提案|業務費|委辦費|預算科目|單位預算|億元|萬元|"
        r"出國經費|經費編列|編列|疑義|質疑|口頭補充|補充說明|工作坊|基數|"
        r"數位產業署|數產署|數位發展部|數發部|工程會|公共工程委員會|"
        r"第\s*[0-9一二三四五六七八九十]+\s*(?:到|至|-|~|、)\s*[0-9一二三四五六七八九十]+\s*案")

    def _is_procedural(self, text: str) -> bool:
        return bool(self._PROC_RE.search(text or ""))

    def _has_substance(self, text: str) -> bool:
        return bool(self._SUBSTANCE_RE.search(text or ""))

    def feed_segment(self, start: float, end: float, text: str,
                     voice_member: str = "", ivod_speaking: str = "",
                     strip_confirmed: str = "", stage_text: str = "",
                     subtitle_text: str = "", wall: float | None = None) -> None:
        wall = self.clock() if wall is None else wall
        self.asr_segments += 1
        t = (text or "").strip()
        member = (voice_member or "").strip()
        raw_text = t
        # 逐字稿檔案（即時寫入，供提案號碼/凍結刪減數前後對照）：優先取
        # SQLite 內 Breeze ASR 原文（未套校正），保留證據不被摘要改寫。
        if self.store is not None and self.session_id is not None:
            try:
                row = self.store.conn.execute(
                    "SELECT id, start_sec, end_sec, text, member,"
                    " suspect_hallucination FROM segments WHERE session_id=?"
                    " ORDER BY id DESC LIMIT 1", (self.session_id,)).fetchone()
                if row and abs(float(row[1]) - start) < 1.5:
                    raw_text = row[3] or raw_text
            except Exception:
                pass
        # 主席唱名／致謝解析（ASR 唱名段落）
        m_intro = self._RE_INTRO.search(t)
        if m_intro:
            nm = m_intro.group(1)
            if not self.legislators or nm in self.legislators:
                self.last_introduced_member = nm
        m_thx = self._RE_THANKS.search(t)
        if m_thx and self.last_introduced_member == m_thx.group(1):
            self.last_introduced_member = ""
        self.current_agenda_agency = ""
        if (not member or member in ("委員（未辨識）", "未辨識", "主席")) \
                and self.last_introduced_member and not self._PROC_RE.search(t):
            member = self.last_introduced_member
        if not member or member in ("委員（未辨識）", "未辨識"):
            if self.store is not None and self.session_id is not None:
                try:
                    row = self.store.conn.execute(
                        "SELECT member FROM segments WHERE session_id=?"
                        " ORDER BY id DESC LIMIT 1",
                        (self.session_id,)).fetchone()
                    if row and row[0] and row[0] not in ("委員（未辨識）",):
                        member = row[0]
                except Exception:
                    pass
        self._write_transcript(start, end, wall, member, raw_text, t)
        if member in ("委員（未辨識）", "未辨識"):
            member = strip_confirmed or ""
        chair = member == "主席" or bool(re.search(
            r"主席|各位委員|開會|散會|現在休息|繼續開會|報告事項|討論事項", t))
        # P0-2 嚴格局級狀態機：主席開案／換案／裁示；closed case 產「定案草案」進待確認
        try:
            fsm_closed = self.fsm.feed(
                t=start, wall=wall, text=t, member=member, is_chair=chair,
                agency_now=agency_hint if (agency_hint := self.cfg.agency_from_text(t)) else "")
            if fsm_closed is not None and fsm_closed.phase == "chair_ruling":
                self._queue_fsm_card(fsm_closed, wall)
        except Exception as exc:
            print(f"[預算審查] FSM 錯誤：{exc!r}", file=sys.stderr)
        procedural = self._is_procedural(t)
        substance = self._has_substance(t)
        action_like = bool(re.search(
            r"凍結|刪減|減列|核減|保留|主決議|附帶決議|合併|整併|併案|撤案|取消|"
            r"照列|照案通過|提案|口頭補充|疑義|質疑|出國經費|工作坊|基數|"
            r"第\s*[0-9一二三四五六七八九十]+\s*(?:到|至|-|~|、)?\s*"
            r"[0-9一二三四五六七八九十]*\s*案", t or ""))
        # 程序發言（開會、宣讀議事錄、報告事項…）且無實質提案/凍結刪減 → 不建立案件、不發卡
        if procedural and not action_like and self.current is None:
            self.heartbeat(wall)
            return
        # 休息／散會暫停（不發卡）
        if re.search(r"現在休息|休息至|散會", t):
            self.paused = True
            if self.current:
                self._close_case(start, wall, emit=True)
        elif re.search(r"繼續開會|現在開始開會|會議開始", t):
            self.paused = False
        agency_now = self.cfg.agency_from_text(t) if (substance or self.current) else ""
        if agency_now in self.target_agencies and re.search(
                r"現在|進行|處理|審查|討論|接下來|進入", t or ""):
            self.current_agenda_agency = agency_now
        # 案號範圍（1-6案、8-12案）→ 群組與預設機關（依今日議程順序）
        m_range = self._RE_RANGE.search(t)
        range_nos = []
        range_label = ""
        if m_range:
            def _n(x):
                cn = {"一":1,"二":2,"兩":2,"三":3,"四":4,"五":5,"六":6,"七":7,"八":8,"九":9,"十":10}
                if x.isdigit(): return int(x)
                if x in cn: return cn[x]
                if x.startswith("十"): return 10 + cn.get(x[1:], 0)
                if x.endswith("十"): return cn.get(x[:-1], 0) * 10
                return 0
            a, b = _n(m_range.group(1)), _n(m_range.group(2))
            if 0 < a <= b <= 100:
                range_nos = [str(i) for i in range(a, b + 1)]
                range_label = f"第{a}-{b}案"
                if not agency_now and self.agenda_agencies:
                    if self.current_agenda_agency:
                        agency_now = self.current_agenda_agency
                    elif a <= 12:
                        agency_now = self.agenda_agencies[0]
                    elif len(self.agenda_agencies) > 1:
                        agency_now = self.agenda_agencies[1]
        # 第N案委員不在／不處理 → 記錄跳過，不建立案件
        m_skip = self._RE_SKIP.search(t)
        if m_skip:
            no = m_skip.group(1)
            num = {"一":"1","二":"2","三":"3","四":"4","五":"5","六":"6","七":"7","八":"8","九":"9","十":"10"}.get(no, no)
            self.skipped_proposals.append({"no": num, "t": start,
                                           "text": t[:120]})
            self.heartbeat(wall)
            return
        switch = any(re.search(p, t) for p in self.cfg.case_switch)

        # 換案／換機關：收掉目前的案子
        if self.current is not None:
            changed = bool(agency_now and self.current.agency and
                           agency_now != self.current.agency)
            if changed or (switch and (self.current.results or
                                       len(self.current.segments) >= 3)):
                self._close_case(start, wall, emit=True)
        if self.current is None:
            if not substance:
                self.heartbeat(wall)
                return
            self.current = self._new_case(agency_now or "", start, wall)
            self.current.group_label = range_label
            for n in range_nos:
                if n not in self.current.proposal_numbers:
                    self.current.proposal_numbers.append(n)
        elif agency_now and not self.current.agency:
            self.current.agency = agency_now
        case = self.current
        case.end_sec = end
        case.end_wall = wall
        case.segments.append({"start": start, "end": end, "text": t,
                              "member": member, "wall": wall})
        if t:
            case.text = (case.text + " " + t).strip()
        # 提案／發言委員
        officials = set(self.cfg.responders)
        if (member and not chair and member not in officials
                and (not self.legislators or member in self.legislators)
                and member not in case.proposers):
            case.proposers.append(member)
        stop_names = {"報告", "謝謝", "感謝", "請問", "主席", "本席", "各位",
                      "我們", "本案", "這個", "一個", "委員", "發言", "提案"}
        for m in re.finditer(r"([\u4e00-\u9fff]{2,4})委員", t):
            nm = m.group(1)
            if (nm and nm not in officials and nm not in case.proposers
                    and nm not in stop_names and len(nm) >= 2
                    and nm in self.legislators
                    and not any(w in nm for w in ("報告", "謝謝", "請問"))):
                case.proposers.append(nm)
        # 機關回應
        resp_cue = (any(cue in t for cue in self.cfg.answer_cues)
                    or any(o in t for o in officials)
                    or any(k in t for k in ("工作坊", "WTO", "本會", "說明如下")))
        question_like = bool(re.search(r"疑義|質疑|請問|為什麼|本席|要求", t))
        strong_answer = any(cue in t for cue in
                            ("報告委員", "跟委員報告", "我們會", "本會"))
        if resp_cue and (strong_answer or not question_like):
            line = t[:220]
            if line and line not in case.responses:
                case.responses.append(line)
        # 提案號碼／凍結刪減數建議／調整／取消／整併（前後對照事件）
        self._extract_proposal_events(case, start, wall, member, t)
        # 承諾與期限
        for c in self.cfg.detect_commitments(t):
            if c not in case.commitments:
                case.commitments.append(c)
        # 重要事件：凍結／刪減／合併／保留協商（出現即通報，並累積前後對照歷程）
        import re as _re
        important_patterns = {
            "凍結": r"凍結(?:數|預算|業務費|經費|支出)?[^，。；\n]{0,12}?(?:[0-9,]+(?:\.\d+)?\s*(?:億|萬|千|元|%|％)?)?",
            "刪減": r"(?:刪減|減列|核減|刪除)[^，。；\n]{0,12}?(?:[0-9,]+(?:\.\d+)?\s*(?:億|萬|千|元|%|％)?)?",
            "合併": r"(?:整併|合併|併案|併入|併同|統整|整合為一案|合併處理)(?:[^，。；\n]{0,10})?",
            "保留協商": r"(?:保留送協商|保留協商|送黨團協商|送協商|黨團協商|保留)(?:[^，。；\n]{0,10})?",
        }
        important_now = []
        for key, pat in important_patterns.items():
            for m in _re.finditer(pat, t):
                snippet = _re.sub(r"\s+", "", m.group(0))[:40]
                sig = (key, snippet)
                if sig in case.important_seen:
                    continue
                case.important_seen.add(sig)
                ev = {"type": "important", "key": key, "text": snippet,
                      "t": start, "wall": wall, "member": member,
                      "video_time": _hms(start), "wall_clock": _clock(wall)}
                important_now.append(ev)
                self.important_log.append({**ev, "agency": case.agency})
                with self.proposals_jsonl.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        if important_now:
            self._write_timeline()
            for ev in important_now:
                self._send_important(case, ev, start, wall)
        # 議題關鍵字（出國經費等）
        for kw in ("出國經費", "出國旅費", "工作坊", "WTO", "委辦費", "業務費", "資安", "AI", "平台"):
            if kw in t and not case.topic:
                case.topic = "出國經費" if "出國" in kw else kw
        # 最終裁示：以 X 為基數、凍結 Y、報告後始得動支
        m_base = self._RE_BASE.search(t)
        fr_all = list(self._RE_FREEZE_AMT.finditer(t))
        m_fr = fr_all[-1] if fr_all else None
        if m_fr and (m_base or "凍結" in t):
            base = re.sub(r"\s+", "", m_base.group(1)) if m_base else ""
            amt = re.sub(r"\s+", "", m_fr.group(1))
            # 若最後一次是「改凍結 / 調整為凍結」→ 以最後金額為現行結果
            if len(fr_all) >= 2:
                case.final_detail = ""
            cond = ""
            mc = self._RE_COND.search(t)
            if mc:
                cond = mc.group(1)
            detail = f"凍結{amt}"
            if base:
                detail += f"（以{base}為基數"
                detail += f"，{cond}）" if cond else "）"
            elif cond:
                detail += f"（{cond}）"
            case.final_detail = detail
            if cond and cond not in case.commitments:
                case.commitments.append(cond)
        # 結果（凍結／刪減／保留／合併／取消／主決議／附帶決議／照列）
        results = self.cfg.detect_results(t) if (substance or re.search(
            r"本案|決議|處理|預算|凍結|刪減|保留|照列", t or "")) else []
        if "書面報告" in (t or "") and "書面報告" not in results:
            results.append("書面報告")
        # 過濾法院/程序宣讀的「照列」：若無凍結/刪減/保留/主決議等實質動作且是程序朗讀 → 不採計
        if results == ["照列"] and procedural and case.agency in self.target_agencies \
                and not (m_fr or "本案" in t):
            results = []
        # 主席宣布結果時 t 常含「照列/通過/保留」，也要抓
        for r in results:
            if r not in case.results:
                case.results.append(r)
                case.result_evidence.append(t[:120])
        # 強訊號即時提示（本署案開始討論）
        strong = (any(s in t for s in self.cfg.strong_signals)
                  or agency_now == self.cfg.primary_agency) and substance
        if strong:
            case.strong_hit = True
        if case.strong_hit and not case.hint_sent and not self.paused:
            case.agency = case.agency or self.cfg.primary_agency
            self._send_hint(case, start, wall, t)
        # 有結果且已累積至少 2 段（提案＋機關回應或主席處理）→ 立即發卡，
        # 但保持同一案開啟；後續調整／合併／取消／新結果 → 發更新卡（前後對照）。
        event_sig = tuple(sorted(
            [f"{e.get('type')}:{e.get('text','')}" for e in
             case.suggestions + case.adjustments + case.merges +
             case.cancelled] + [f"imp:{ev.get('key')}:{ev.get('text','')}"
                                for ev in self.important_log
                                if ev.get("agency") in (case.agency, "", None)]
            + [f"res:{r}" for r in case.results]))
        has_real_events = bool(case.proposal_numbers or case.suggestions
                               or case.adjustments or case.merges
                               or case.cancelled or case.important_seen)
        # P0-2：寬鬆案件引擎不再直接產卡（改由 FSM 定案產待確認草案）；
        # 事件仍記入 timeline/proposals 供逐字稿對照。
        case.card_sent = True
        self.heartbeat(wall)

    def _send_important(self, case: BudgetCase, ev: dict, start: float,
                        wall: float) -> None:
        if self.observe_only or self.confirm_before_send:
            self.important_log.append({**ev, "agency": case.agency,
                                       "observe_only": True})
            return
        agency = case.agency or self.cfg.primary_agency
        hhmm = datetime.fromtimestamp(wall).strftime("%H:%M")
        no = ""
        if case.proposal_numbers:
            no = "（" + "、".join(f"第{n}案" for n in case.proposal_numbers) + "）"
        msg = (f"【預算審查重要】{hhmm} 交通委員會 {agency}{no}："
               f"{ev['key']}——「{ev['text']}」"
               f"（影片 {_hms(start)}）。完整卡／更新卡陸續送出，"
               f"逐字稿與數額歷程見 transcript.txt／proposal_timeline.md。")
        ok = self._send_both(msg, msg, alert_id=None, level="budget_important")
        self.hints_sent += 1
        self.hint_log.append({"t": start, "wall": wall, "agency": agency,
                              "kind": "important", "key": ev["key"],
                              "text": msg, "sent_ok": ok})

    def _send_hint(self, case: BudgetCase, start: float, wall: float,
                   text: str) -> None:
        if self.observe_only or self.confirm_before_send:
            case.hint_sent = True
            return
        case.hint_sent = True
        agency = case.agency or self.cfg.primary_agency
        hhmm = datetime.fromtimestamp(wall).strftime("%H:%M")
        msg = (f"【預算審查即時】{hhmm} 交通委員會開始處理{agency}預算"
               f"（{self.meeting.split('交通委員會')[-1].strip() or '115/12/28'}）。"
               f"完整卡於該案處理結果確認後送出。")
        ok = self._send_both(msg, msg, alert_id=None, level="budget_hint",
                             target=None)
        self.hints_sent += 1
        self.hint_log.append({"t": start, "wall": wall, "agency": agency,
                              "text": msg, "sent_ok": ok})

    def _send_both(self, gtext: str, ltext: str, *, alert_id: int | None,
                   level: str, target: str | None = None) -> bool:
        ok_gc = True
        if self.gchat_send is not None:
            try:
                res = self.gchat_send(gtext)
                ok_gc = bool(res) if res is not None else True
            except Exception as exc:
                print(f"[預算審查] Google Chat 失敗：{exc!r}", file=sys.stderr)
                ok_gc = False
            if self.store is not None and alert_id is not None:
                try:
                    self.store.add_gchat_push(
                        alert_id=alert_id,
                        status="sent" if ok_gc else "failed",
                        error=None if ok_gc else "send failed")
                except Exception:
                    pass
        ok_line = True
        if self.line_send is not None:
            try:
                res = self.line_send(ltext)
                ok_line = bool(res) if res is not None else True
            except Exception as exc:
                print(f"[預算審查] LINE 失敗：{exc!r}", file=sys.stderr)
                ok_line = False
            if self.store is not None:
                try:
                    self.store.add_line_push(
                        alert_id=alert_id, level=level,
                        target=target or self.line_target or "group",
                        status="sent" if ok_line else "failed",
                        error=None if ok_line else "send failed")
                except Exception:
                    pass
        return ok_gc and ok_line

    def _guard(self, card_text: str, source_text: str) -> tuple[str, list[str]]:
        marks = []
        src = re.sub(r"\s+", "", source_text or "")
        src_n = re.sub(r"\s+", "", _norm_num(source_text or ""))
        for m in re.finditer(r"\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%|％|億|萬|千|元|年|月|日|條)?",
                             card_text):
            tok = re.sub(r"\s+", "", m.group(0))
            if not tok or re.fullmatch(r"\d{1,2}:\d{2}", tok):
                continue
            base = re.sub(r"(億|萬|千|元|%|％|年|月|日|條)$", "", tok)
            if tok.replace(",", "") in src.replace(",", "") or \
                    base and base in src_n:
                continue
            if tok not in marks:
                marks.append(tok)
        if marks:
            card_text += f"\n【待核對：卡上數字原文查無 {'、'.join(marks)}】"
        return card_text, marks

    def _write_pending(self, case: BudgetCase, prefix: str,
                       llm_source: str, marks: list) -> None:
        p = self.out_dir / "pending_cards.md"
        txt = (f"\n\n---\n{prefix}［未發送：機關待確認］\n"
               f"案號：{case.group_label or '待確認'}｜委員："
               f"{'、'.join(case.proposers) or '待確認'}\n"
               f"內容：{case.text[:400]}\n"
               f"LLM：{llm_source or '無'}｜待核對：{'；'.join(marks[:3])}")
        with p.open("a", encoding="utf-8") as fh:
            fh.write(txt)
        self.card_log.append({"id": "PENDING", "kind": "budget_pending",
                              "agency": "", "result": "待確認",
                              "text": txt, "sent_ok": False})

    def _queue_fsm_card(self, case, wall: float) -> None:
        """FSM 定案 → 產生待確認草案（不直接送出；confirm_before_send 模式）。"""
        try:
            gtext, missing = _fsm_card(
                case, meeting=self.meeting, video_url=self.video_url)
        except Exception as exc:
            print(f"[預算審查] FSM 卡組失敗：{exc!r}", file=sys.stderr)
            return
        import hashlib
        h = hashlib.sha1((case.key[0] + case.key[1]).encode("utf-8")).hexdigest()
        if h in self._sent_card_texts:
            return
        self._sent_card_texts.add(h)
        pid = f"F{int(wall * 1000)}"
        pend_path = self.out_dir / "pending_cards.json"
        try:
            pend = json.loads(pend_path.read_text(encoding="utf-8"))
        except Exception:
            pend = []
        pend.append({"id": pid, "created_at": _clock(wall, True),
                     "status": "pending", "agency": case.agency,
                     "member": "、".join(case.members[:6]),
                     "case_no": f"第{case.group_label}案",
                     "result": (case.ruling_amount or case.ruling_action),
                     "missing": missing, "llm_source": "",
                     "kind": "fsm_ruling_card", "text": gtext})
        pend_path.write_text(json.dumps(pend, ensure_ascii=False, indent=1),
                             encoding="utf-8")
        self.card_log.append({"id": pid, "kind": "fsm_pending",
                              "agency": case.agency,
                              "result": case.ruling_amount or "",
                              "text": gtext, "sent_ok": False})

    def _close_case(self, end_sec: float, wall: float, emit: bool = True) -> None:
        case = self.current
        self.current = None
        if case is None:
            return
        case.end_sec = max(case.end_sec, end_sec)
        self.cases.append({"agency": case.agency, "start_sec": case.start_sec,
                           "end_sec": case.end_sec,
                           "results": case.results,
                           "proposers": case.proposers,
                           "proposal_numbers": case.proposal_numbers,
                           "suggestions": case.suggestions,
                           "adjustments": case.adjustments,
                           "merges": case.merges,
                           "cancelled": case.cancelled,
                           "text": case.text[:1000]})
        if not emit or case.card_sent:
            return
        primary = (case.agency in self.target_agencies or case.strong_hit
                   or case.agency == self.cfg.primary_agency)
        # 非目標機關（鐵道局、民航局、機場公司等）不發卡
        if not primary:
            return
        self._emit_card(case, wall)

    _LLM_PROMPT = (
        "你是立法院預算審查紀錄整理員。以下是一段交通委員會預算審查的 Breeze ASR 逐字稿"
        "（可能有同音錯字，發言者欄位可能缺失）。請依預算審查五段流程重新標註並只輸出 JSON：\n"
        "1) 主席敘明的討論案號／案次（例如第1-6案、第7案委員不在不處理）\n"
        "2) 委員發言：提案概述、經費調整/刪節/凍結數額與理由\n"
        "3) 預算編列單位的回應與說明\n"
        "4) 委員針對回應的回覆與最後建議\n"
        "5) 主席總體裁示（個案或跨案彙整：凍結/刪減/保留協商/合併/照列/取消，含金額、"
        "基數、動支條件）\n"
        "嚴格規則：只能使用逐字稿出現的內容，不得猜測；金額/百分比/案號/人名必須原文有；"
        "不可把委員的話當成機關回應；不可把目前未審查的機關寫進來（沒有機關證據就寫「待確認」）。\n"
        "只輸出 JSON：{\"agency\":\"\",\"case_no\":\"\",\"topic\":\"\","
        "\"proposers\":[\"\"],\"proposal_points\":[\"\"],\"agency_response\":[\"\"],"
        "\"member_followup\":[\"\"],\"chair_ruling\":\"\",\"result_text\":\"\","
        "\"commitments\":[\"\"],\"skipped_cases\":[\"\"],\"evidence\":\"\","
        "\"confidence\":\"high|medium|low\"}\n逐字稿：\n"
    )

    def _call_budget_llm(self, prompt: str):
        if self.llm_call is not None:
            out = self.llm_call(prompt)
            if isinstance(out, tuple):
                return out
            return (out, "LLM") if isinstance(out, dict) else (None, "")
        # 退回鏈：GLM-5.3 → Gemini Flash → 本機 Qwen
        try:
            from .plenary import _glm_plenary, _gemini_plenary, _ollama_plenary
            for name, fn in (("GLM-5.3", _glm_plenary),
                             ("Gemini Flash", _gemini_plenary),
                             ("本機 Qwen", _ollama_plenary)):
                try:
                    out = fn(prompt)
                except Exception:
                    out = None
                if isinstance(out, dict) and (out.get("chair_ruling")
                                              or out.get("proposal_points")
                                              or out.get("agency_response")):
                    return out, name
        except Exception as exc:
            print(f"[預算審查] LLM 呼叫失敗：{exc!r}", file=sys.stderr)
        return None, ""

    def _validate_llm(self, data: dict, source: str, case: BudgetCase) -> dict:
        """LLM 欄位護欄：機關/人名/金額/裁示須有原文錨點，否則降為待確認。"""
        src = re.sub(r"\s+", "", source or "")
        src_n = re.sub(r"\s+", "", _norm_num(source or ""))
        marks = []
        out = dict(data or {})
        agency = str(out.get("agency") or "").strip()
        if agency in ("", "待確認", "無", "未確認"):
            agency = ""
        known_agency = self.cfg.agency_from_text(agency) if agency else ""
        # 機關必須在原文出現，或屬於本場 agenda 已聲明且有逐字稿佐證；不得 fallback 預設機關
        agency_in_src = bool(agency and (agency in source or any(
            a in source for a in (self.cfg.agency_meta(agency).get("aliases") or []))))
        if agency and not (agency_in_src or known_agency or agency == case.agency):
            marks.append(f"LLM機關無原文錨點已刪除：{agency}")
            agency = ""
        if agency == self.cfg.primary_agency and not any(
                x in source for x in ("數位產業署", "數產署", "數位發展部", "數發部")):
            marks.append("LLM機關誤植數位產業署（原文未出現）已刪除")
            agency = ""
        out["agency"] = agency
        # 提案委員須在委員名冊且原文可對照（或語音已辨識 member）
        props = []
        for nm in out.get("proposers") or []:
            nm = str(nm).strip()
            if nm and nm in self.legislators and (
                    nm in source or nm in (case.proposers or [])):
                if nm not in props:
                    props.append(nm)
        out["proposers"] = props
        # 裁示須原文可對照（去空白後包含），否則不採信
        ruling = str(out.get("chair_ruling") or "").strip()
        if ruling:
            rn = re.sub(r"\s+", "", _norm_num(ruling))
            if rn not in src_n and not any(
                    re.sub(r"\s+", "", s) in src_n for s in ruling.split("，") if len(s) > 3):
                marks.append("LLM主席裁示無原文錨點，標待核對")
                ruling = ""
        out["chair_ruling"] = ruling
        # 案號須原文有
        cno = str(out.get("case_no") or "").strip()
        if cno:
            nums = re.findall(r"\d+", cno)
            if nums and not all(n in src for n in nums):
                marks.append(f"LLM案號無原文錨點：{cno}")
                cno = ""
        out["case_no"] = cno
        # 金額欄位須原文有
        numeric_fields = []
        for k in ("proposal_points", "agency_response", "member_followup",
                  "commitments"):
            vals = []
            for item in out.get(k) or []:
                item = _norm_num(str(item).strip())
                for tok in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%|％|億|萬|千|元)?", item):
                    t = re.sub(r"\s+", "", tok)
                    if t and t not in src_n and t.rstrip("元%％") not in src_n:
                        numeric_fields.append(t)
                if item:
                    vals.append(item)
            out[k] = vals
        if numeric_fields:
            marks.append(f"LLM數字無原文依據：{'、'.join(dict.fromkeys(numeric_fields))}")
        out["result_text"] = _norm_num(str(out.get("result_text") or "").strip())
        out["marks"] = marks
        return out

    def _llm_relabel(self, case: BudgetCase, rule_result: str):
        if not (case.text or "").strip():
            return None, ""
        prompt = self._LLM_PROMPT + (case.text[-6000:])
        data, source = self._call_budget_llm(prompt)
        if not data:
            return None, ""
        return self._validate_llm(data, case.text, case), source

    def _emit_card(self, case: BudgetCase, wall: float,
                   prefix: str = "【預算審查】") -> None:
        if self.observe_only:
            case.card_sent = True
            return
        is_update = case.card_sent
        if is_update:
            case.update_count += 1
        case.card_sent = True
        cid = f"B{self.cards_sent + 1:04d}"
        t0 = wall
        agency = case.agency or ""
        # 送出前先送 LLM 重新標註（角色/案號/機關/回應/裁示）；失敗退回規則
        llm_data, llm_source = self._llm_relabel(case, "")
        llm_marks = []
        if llm_data:
            llm_marks = llm_data.get("marks") or []
            if llm_data.get("agency"):
                agency = llm_data["agency"]
            if llm_data.get("case_no"):
                case.group_label = llm_data["case_no"]
            if llm_data.get("topic"):
                case.topic = llm_data["topic"]
            if llm_data.get("proposers"):
                case.proposers = llm_data["proposers"]
            if llm_data.get("chair_ruling"):
                case.final_detail = llm_data["chair_ruling"]
            if llm_data.get("result_text"):
                case.results = [llm_data["result_text"]]
            if llm_data.get("commitments"):
                case.commitments = llm_data["commitments"]
        # 機關未確認 → 不可 fallback 成數位產業署；不發卡，只存待確認草稿
        if not agency:
            self._write_pending(case, prefix, llm_source, llm_marks)
            return
        result = (case.final_detail or "、".join(case.results)
                  if case.results else "（討論中／待確認）")
        text = _norm_num(case.text)
        # 質詢重點／案由：挑含預算/金額/動詞/要求的句子
        points = []
        for seg in case.segments:
            seg_txt = (seg.get("text") or "").strip()
            seg_mem = seg.get("member") or ""
            if not seg_txt:
                continue
            is_member = (seg_mem and seg_mem not in ("主席", "委員（未辨識）", "")
                         and (not self.legislators or seg_mem in self.legislators))
            is_chair = (not is_member)
            for sent in re.split(r"[。！？!?\n]", seg_txt):
                sent = sent.strip()
                if len(sent) < 8:
                    continue
                if self._PROC_RE.search(sent) and not re.search(
                        r"凍結|刪減|減列|保留|主決議|附帶決議|出國經費|工作坊|基數|疑義|質疑|編列", sent):
                    continue
                if is_chair and not re.search(
                        r"凍結|刪減|減列|保留|基數|始得動支|照列|照案通過|主決議|附帶決議|出國經費", sent):
                    continue
                if re.search(r"報告委員|跟委員報告|本會|工作坊|WTO|說明如下", sent) and not is_member:
                    continue  # 機關回應另列
                if len(sent) > 110:
                    sent = sent[:110]
                if sent not in points:
                    points.append(sent)
                if len(points) >= 5:
                    break
            if len(points) >= 5:
                break
        if not points and text and text.strip():
            points = [text[:110]]
        responses = [r for r in case.responses if r][:4]
        commitments = case.commitments or []
        meta = self.cfg.agency_meta(agency)
        assign = (meta.get("assignments") or ["政策規劃組"])[0]
        proposers = case.proposers or ["（未辨識）"]
        head_extra = ""
        if case.group_label:
            head_extra += f"｜{case.group_label}"
        if case.topic:
            head_extra += f"｜議題：{case.topic}"
        lines = [
            f"{prefix}交通委員會 115/12/28 預算審查"
            + (f"（更新 #{case.update_count}）" if is_update else ""),
            f"【機關】{agency}",
            f"【案號／案次】{case.group_label or '待確認'}",
            f"【提案／發言委員】{'、'.join(proposers)}",
        ]
        if case.topic:
            lines.append(f"【議題】{case.topic}")
        lines.append("【委員提案與質疑】")
        if llm_data and llm_data.get("proposal_points"):
            lines += [f"- {p}" for p in llm_data["proposal_points"]]
        else:
            lines += [f"- {p}" for p in points] or ["- （待核對）"]
        if llm_data and llm_data.get("member_followup"):
            lines.append("【委員後續意見】")
            lines += [f"- {p}" for p in llm_data["member_followup"]]
        lines.append("【預算編列單位回應】")
        if llm_data and llm_data.get("agency_response"):
            lines += [f"- {agency}：{r}" for r in llm_data["agency_response"]]
        else:
            lines += [f"- {agency}：{r}" for r in responses] or [f"- {agency}：（逐字稿未見回應）"]
        lines.append("【主席裁示】")
        lines.append(f"- {case.final_detail or result}")
        lines.append(f"【處理結果】{result}")
        lines.append("【承諾與期限】" + ("；".join(commitments) if commitments else "無"))
        lines.append(f"【應分派】{assign}")
        if case.proposal_numbers:
            lines.append("提案號碼：" + "、".join(f"第{n}案" for n in case.proposal_numbers))
        if case.catalog_refs:
            lines.append("會前提案資料（預載對照，非最終結果）：")
            for num, rec in list(case.catalog_refs.items())[:4]:
                subj = (rec.get("subject") or "").strip()
                title = (rec.get("summary") or "").split("。")[0][:70]
                lines.append(
                    f"- 第{num}案 {rec.get('proposer','') or '（未標）'}："
                    f"{rec.get('proposed_action','') or title}"
                    + (f"（{subj[:40]}）" if subj else ""))
        if (case.important_seen or case.suggestions or case.adjustments
                or case.merges or case.cancelled):
            lines.append("重要歷程（前後對照，完整見逐字稿）：")
            hist = []
            for ev in self.important_log:
                if ev.get("t", 0) >= 0 and ev.get("agency") in (case.agency, "", None):
                    pass
            for ev in (case.suggestions + case.adjustments + case.merges +
                       case.cancelled)[:8]:
                hist.append((ev.get("t", 0), ev))
            for tsec, ev in sorted(hist, key=lambda x: x[0]):
                lines.append(f"- {_hms(tsec)} {ev.get('type')}："
                             f"{ev.get('action','')}{ev.get('amount','')} "
                             f"{ev.get('text','')}".strip())
            for ev in self.important_log[-6:]:
                if ev.get("agency") in (case.agency, "", None):
                    lines.append(f"- {ev.get('video_time','')} 重要/{ev.get('key')}："
                                 f"{ev.get('text','')}（{ev.get('wall_clock','')}）")
        link = ""
        if self.video_url:
            from .notify import youtube_timestamp_link
            link = youtube_timestamp_link(self.video_url, case.start_sec)
        sent_wall = self.clock()
        lines.append(
            f"【時間】影片 {link or '（影片連結）'}｜{_hms(case.start_sec)}–"
            f"{_hms(case.end_sec)}｜送出 {_clock(sent_wall)}｜模式 {self.cfg.mode_label}")
        lines.append(
            "【來源】Breeze ASR＋"
            + (f"{llm_source} 重新標註" if llm_source else "（規則式摘錄；LLM 未回傳）"))
        gtext = "\n".join(lines)
        content_check = " ".join(points + responses + case.results +
                                 case.commitments + proposers) + " " + \
            " ".join(f"{e.get('action','')}{e.get('amount','')}{e.get('number','')}"
                     for e in case.suggestions + case.adjustments)
        _, marks = self._guard(content_check, case.text)
        if marks:
            gtext += f"\n【待核對：卡上數字原文查無 {'、'.join(marks)}】"
        # LINE 版：只公開會議事實（移除應分派與內部判斷）
        ltext = "\n".join(l for l in lines if not l.startswith("應分派"))
        if marks:
            ltext += f"\n【待核對：卡上數字原文查無 {'、'.join(marks)}】"
        # 完全相同內容不重送（防止重複卡）
        import hashlib
        h = hashlib.sha1(gtext.encode("utf-8")).hexdigest()
        if h in self._sent_card_texts:
            case.card_sent = True
            return
        self._sent_card_texts.add(h)
        if self.confirm_before_send:
            import json as _json
            pend_path = self.out_dir / "pending_cards.json"
            try:
                pend = _json.loads(pend_path.read_text(encoding="utf-8"))
            except Exception:
                pend = []
            pid = f"P{int(sent_wall * 1000)}"
            pend.append({"id": pid, "created_at": _clock(sent_wall, True),
                         "status": "pending", "agency": agency,
                         "member": "、".join(proposers),
                         "case_no": case.group_label,
                         "topic": case.topic, "result": result,
                         "llm_source": llm_source,
                         "text": gtext, "line_text": ltext})
            with __import__("threading").Lock():
                pend_path.write_text(_json.dumps(pend, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
            case.card_sent = True
            case.last_card_sig = tuple(sorted(
                [f"{e.get('type')}:{e.get('text','')}" for e in
                 case.suggestions + case.adjustments + case.merges +
                 case.cancelled] + [f"imp:{ev.get('key')}:{ev.get('text','')}"
                                    for ev in self.important_log
                                    if ev.get("agency") in (case.agency, "", None)]
                + [f"res:{r}" for r in case.results]))
            case.last_emit_wall = sent_wall
            self.card_log.append({"id": pid, "agency": agency, "result": result,
                                  "text": gtext, "sent_ok": False,
                                  "kind": "budget_pending_confirm"})
            return
        alert_id = None
        if self.store is not None and self.session_id is not None:
            try:
                alert_id = self.store.add_alert(
                    self.session_id, None, "budget", case.start_sec,
                    [agency, *case.results], [assign], gtext, link,
                    source="budget:rule",
                    reason="預算審查案件卡（規則式）",
                    member=proposers[0] if proposers else None,
                    request=result, deadline="；".join(commitments) or None,
                    summary="；".join(points[:2]))
            except Exception as exc:
                print(f"[預算審查] 寫入 DB 失敗：{exc!r}", file=sys.stderr)
        ok = self._send_both(gtext, ltext, alert_id=alert_id, level="budget")
        sent_end = self.clock()
        self.cards_sent += 1
        self.timing_rows.append({
            "card_id": cid, "kind": "budget_card", "agency": agency,
            "source": "rule", "video_start": _hms(case.start_sec),
            "video_end": _hms(case.end_sec),
            "start_wall": _clock(t0, True), "sent_wall": _clock(sent_end, True),
            "duration_ms": round((sent_end - t0) * 1000, 1),
        })
        case.last_card_sig = tuple(sorted(
            [f"{e.get('type')}:{e.get('text','')}" for e in
             case.suggestions + case.adjustments + case.merges +
             case.cancelled] + [f"imp:{ev.get('key')}:{ev.get('text','')}"
                                for ev in self.important_log
                                if ev.get("agency") in (case.agency, "", None)]
            + [f"res:{r}" for r in case.results]))
        case.last_emit_wall = sent_end
        self.card_log.append({
            "id": cid, "agency": agency, "result": result, "update": is_update,
            "proposers": proposers, "start_sec": case.start_sec,
            "end_sec": case.end_sec, "sent_wall": sent_wall,
            "end_wall": wall, "latency_sec": round(sent_wall - wall, 3),
            "text": gtext, "line_text": ltext, "sent_ok": ok,
            "marks": marks, "alert_id": alert_id,
        })

    def flush(self, wall: float | None = None) -> None:
        wall = self.clock() if wall is None else wall
        try:
            for case in self.fsm.flush(wall):
                if case.phase == "chair_ruling":
                    self._queue_fsm_card(case, wall)
        except Exception:
            pass
        if self.current is not None:
            self._close_case(self.current.end_sec, wall, emit=True)
        self.heartbeat(wall, force=True)
        self.write_outputs()

    def write_outputs(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        (self.out_dir / "cards.md").write_text(
            "\n\n---\n\n".join(f"<!-- {c['id']} -->\n{c['text']}"
                               for c in self.card_log) or "（無預算審查卡）\n",
            encoding="utf-8")
        (self.out_dir / "instant_hints.md").write_text(
            "\n\n".join(h["text"] for h in self.hint_log) or "（無即時提示）\n",
            encoding="utf-8")
        with (self.out_dir / "important_events.jsonl").open("w", encoding="utf-8") as fh:
            for ev in self.important_log:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        with (self.out_dir / "budget_cards.jsonl").open("w", encoding="utf-8") as fh:
            for c in self.card_log:
                fh.write(json.dumps(c, ensure_ascii=False) + "\n")
        if self.timing_rows:
            import csv
            with self.timing_path.open("w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(self.timing_rows[0].keys()))
                w.writeheader()
                w.writerows(self.timing_rows)
        stats = []
        if self.timing_rows:
            vals = [r["duration_ms"] for r in self.timing_rows]
            stats = [f"卡片 {len(vals)} 張，平均 {statistics.mean(vals):.0f} ms，"
                     f"最大 {max(vals):.0f} ms"]
        # 56 案提案目錄 × 會議討論狀態（本地對照；內參欄位僅留本機）
        if self.catalog.get("by_no"):
            lines = ["# 116數產署預算提案 56 案｜會前預載與會議討論狀態", "",
                     "| 案號 | 提案委員 | 主題/摘要 | 會前溝通情形（內參，勿外流） | 會議狀態 | 逐字稿時間 | 目前結果 |",
                     "|---|---|---|---|---|---|---|"]
            final_by_no = {}
            for c in self.card_log:
                for ln in (c.get("text") or "").splitlines():
                    if ln.startswith("提案號碼："):
                        nums = re.findall(r"第(\d+)案", ln)
                        for n in nums:
                            final_by_no[n] = (c.get("result", ""),
                                              _hms(c.get("start_sec", 0)))
            for k in sorted(self.catalog["by_no"], key=lambda x: int(x)):
                rec = self.catalog["by_no"][k]
                seen = self.catalog_mentioned.get(k)
                status = "已討論" if k in self.catalog_mentioned else "未討論"
                if any(str(sk.get("no")) == k for sk in self.skipped_proposals):
                    status = "委員不在／不處理"
                if k in final_by_no:
                    status = "已定案／有結果"
                summ = (rec.get("summary") or rec.get("subject") or "").replace("|", "／")[:80]
                comm = (rec.get("communication") or "").replace("|", "／")
                lines.append(
                    f"| {k} | {rec.get('proposer','')} | {summ} | {comm} | "
                    f"{status} | {seen.get('video_time','') if seen else ''} | "
                    f"{final_by_no.get(k, ('',''))[0]} |")
            (self.out_dir / "proposal_status.md").write_text(
                "\n".join(lines) + "\n", encoding="utf-8")
            with (self.out_dir / "proposal_status.json").open("w", encoding="utf-8") as fh:
                json.dump({"total": len(self.catalog["by_no"]),
                           "mentioned": self.catalog_mentioned,
                           "final": final_by_no,
                           "by_no": self.catalog["by_no"]}, fh, ensure_ascii=False)
        # 會後逐字稿（依案件分段；原文＋牆鐘對照）
        md = ["# 交通委員會 115/12/28 預算審查逐字稿", "",
              f"- 產生時間：{_clock()}", f"- ASR 段數：{self.asr_segments}", ""]
        if self.transcript_rows:
            md.append("## 全程逐字稿（影片時間｜牆鐘｜發言者）")
            for r in self.transcript_rows:
                md.append(f"- **{r['video_time']}｜{r['wall_clock']}｜{r['member'] or '未辨識'}**：{r['text']}")
            md.append("")
        if self.proposal_events:
            md.append("## 提案／凍結刪減數事件")
            for ev in self.proposal_events:
                md.append(f"- {ev.get('video_time')} {ev.get('type')}："
                          f"{ev.get('action','')}{ev.get('amount','')} {ev.get('text','')}")
        (self.out_dir / "transcript.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        (self.out_dir / "report.md").write_text(
            f"# 預算審查模式執行報告\n\n- 會議：{self.meeting}\n"
            f"- ASR 段數：{self.asr_segments}\n- 完整卡：{len(self.card_log)} 張\n"
            f"- 即時提示：{len(self.hint_log)} 則\n- 案件紀錄：{len(self.cases)} 案\n"
            + ("\n- " + "\n- ".join(stats) if stats else "") + "\n",
            encoding="utf-8")
