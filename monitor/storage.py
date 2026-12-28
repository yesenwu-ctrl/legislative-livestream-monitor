"""SQLite storage for sessions, transcript segments, and alerts.

Internal notes / public-opinion judgments are deliberately NOT stored in
the same tables as the public transcript (design decision from README);
a separate notes table can be added later without mixing the two.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    model TEXT
);
CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    start_sec REAL NOT NULL,
    end_sec REAL NOT NULL,
    text TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'none',
    source TEXT NOT NULL DEFAULT 'unknown',
    member TEXT,
    suspect_hallucination INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS line_pushes (
    id INTEGER PRIMARY KEY,
    alert_id INTEGER REFERENCES alerts(id),
    level TEXT NOT NULL,
    target TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    messages INTEGER NOT NULL DEFAULT 1,
    sent_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS line_quota (
    month TEXT PRIMARY KEY,
    count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS line_quota_flags (
    month TEXT NOT NULL,
    threshold INTEGER NOT NULL,
    notified_at TEXT NOT NULL,
    PRIMARY KEY (month, threshold)
);
CREATE TABLE IF NOT EXISTS gchat_pushes (
    id INTEGER PRIMARY KEY,
    alert_id INTEGER REFERENCES alerts(id),
    status TEXT NOT NULL,
    error TEXT,
    sent_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    segment_id INTEGER REFERENCES segments(id),
    level TEXT NOT NULL,
    start_sec REAL NOT NULL,
    keywords TEXT NOT NULL,
    divisions TEXT NOT NULL,
    text TEXT NOT NULL,
    youtube_link TEXT,
    source TEXT NOT NULL DEFAULT 'unknown',
    reason TEXT,
    member TEXT,
    request TEXT,
    deadline TEXT,
    summary TEXT,
    points TEXT,
    responders TEXT,
    structured_source TEXT,
    fallback_reason TEXT,
    cross_card_flags TEXT
);
CREATE TABLE IF NOT EXISTS committee_turns (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    member TEXT,
    role TEXT,
    start_sec REAL NOT NULL,
    end_sec REAL NOT NULL,
    card_id INTEGER REFERENCES alerts(id),
    card_start_sec REAL,
    reason TEXT,
    evidence TEXT
);
CREATE TABLE IF NOT EXISTS committee_suppressed (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    start_sec REAL NOT NULL,
    member TEXT,
    role TEXT,
    keywords TEXT,
    reason TEXT
);
"""

# Columns added after v2; migrated in-place so old monitor.db files
# keep working (v3 agency-report tagging).
_MIGRATIONS = (
    ("segments", "source", "TEXT NOT NULL DEFAULT 'unknown'"),
    ("segments", "member", "TEXT"),
    ("segments", "suspect_hallucination", "INTEGER NOT NULL DEFAULT 0"),
    ("alerts", "source", "TEXT NOT NULL DEFAULT 'unknown'"),
    ("alerts", "reason", "TEXT"),
    ("alerts", "member", "TEXT"),
    ("alerts", "request", "TEXT"),
    ("alerts", "deadline", "TEXT"),
    ("alerts", "summary", "TEXT"),
    ("alerts", "points", "TEXT"),
    ("alerts", "responders", "TEXT"),
    ("alerts", "structured_source", "TEXT"),
    ("alerts", "fallback_reason", "TEXT"),
    ("alerts", "cross_card_flags", "TEXT"),
)


class Store:
    def __init__(self, db_path: str | Path):
        self.conn = sqlite3.connect(str(db_path))
        self.conn.executescript(SCHEMA)
        for table, column, decl in _MIGRATIONS:
            cols = {row[1] for row in
                    self.conn.execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                self.conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
        self.conn.commit()

    def start_session(self, source: str, model: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO sessions (source, started_at, model) VALUES (?, ?, ?)",
            (source, datetime.now(timezone.utc).isoformat(), model),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def add_segment(self, session_id: int, start: float, end: float,
                    text: str, level: str = "none",
                    source: str = "unknown", member: str | None = None,
                    suspect: bool = False) -> int:
        cur = self.conn.execute(
            "INSERT INTO segments (session_id, start_sec, end_sec, text,"
            " level, source, member, suspect_hallucination)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, start, end, text, level, source, member,
             1 if suspect else 0),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def relabel_member(self, seg_ids: list[int], member: str) -> int:
        """主席致謝「感謝X委員」時，回填前面未辨識/誤標主席的委員段與提醒。"""
        if not seg_ids or not member:
            return 0
        q = ",".join("?" for _ in seg_ids)
        cur = self.conn.execute(
            f"UPDATE segments SET member = ? WHERE id IN ({q})",
            (member, *seg_ids))
        self.conn.execute(
            f"UPDATE alerts SET member = ? WHERE segment_id IN ({q})",
            (member, *seg_ids))
        self.conn.commit()
        return cur.rowcount

    def mark_segments_member(self, seg_ids: list[int], member: str) -> int:
        """保留原文，只把指定段落標成待核對／指定委員。"""
        if not seg_ids or not member:
            return 0
        q = ",".join("?" for _ in seg_ids)
        cur = self.conn.execute(
            f"UPDATE segments SET member = ? WHERE id IN ({q})",
            (member, *seg_ids))
        self.conn.commit()
        return cur.rowcount

    def suspect_segments(self, session_id: int) -> list[tuple]:
        """疑似 ASR 幻聽（重複迴圈/黑名單句）的段落，供會後核對清單。"""
        return self.conn.execute(
            "SELECT start_sec, text FROM segments"
            " WHERE session_id = ? AND suspect_hallucination = 1"
            " ORDER BY start_sec", (session_id,)).fetchall()

    def add_alert(self, session_id: int, segment_id: int | None, level: str,
                  start: float, keywords: list[str], divisions: list[str],
                  text: str, youtube_link: str | None = None,
                  source: str = "unknown", reason: str | None = None,
                  member: str | None = None, request: str | None = None,
                  deadline: str | None = None,
                  summary: str | None = None,
                  points: list[str] | None = None,
                  responders: list[dict] | None = None,
                  structured_source: str | None = None,
                  fallback_reason: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO alerts (session_id, segment_id, level, start_sec,"
            " keywords, divisions, text, youtube_link, source, reason,"
            " member, request, deadline, summary, points, responders,"
            " structured_source, fallback_reason)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, segment_id, level, start,
             json.dumps(keywords, ensure_ascii=False),
             json.dumps(divisions, ensure_ascii=False),
             text, youtube_link, source, reason, member, request, deadline,
             summary,
             json.dumps(points or [], ensure_ascii=False),
             json.dumps(responders or [], ensure_ascii=False),
             structured_source, fallback_reason),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def set_alert_cross_card_flags(self, alert_id: int,
                                    notes: list[str] | None = None) -> None:
        """記錄跨卡矛盾待核對標記（供出卡／事實核對稽核）。"""
        self.conn.execute(
            "UPDATE alerts SET cross_card_flags = ? WHERE id = ?",
            (json.dumps(notes or [], ensure_ascii=False), int(alert_id)))
        self.conn.commit()

    def counts(self, session_id: int) -> dict[str, int]:
        seg = self.conn.execute(
            "SELECT COUNT(*) FROM segments WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        alerts = self.conn.execute(
            "SELECT COUNT(*) FROM alerts WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        return {"segments": seg, "alerts": alerts}

    def add_gchat_push(self, *, alert_id: int | None, status: str,
                       error: str | None = None) -> int:
        from datetime import datetime, timezone
        cur = self.conn.execute(
            "INSERT INTO gchat_pushes (alert_id, status, error, sent_at)"
            " VALUES (?, ?, ?, ?)",
            (alert_id, status, error,
             datetime.now(timezone.utc).isoformat()))
        self.conn.commit()
        return int(cur.lastrowid)

    # --- LINE 推播（v5）--------------------------------------------
    def add_line_push(self, *, alert_id: int | None, level: str, target: str,
                      status: str, error: str | None, messages: int = 1,
                      month: str | None = None) -> int:
        """Record one push attempt and update the monthly quota counter.

        Only successful pushes consume quota; failures are kept for
        diagnosis but never inflate the counter."""
        month = month or datetime.now(timezone.utc).strftime("%Y-%m")
        cur = self.conn.execute(
            "INSERT INTO line_pushes (alert_id, level, target, status, error,"
            " messages, sent_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (alert_id, level, target, status, error, messages,
             datetime.now(timezone.utc).isoformat()),
        )
        if status == "sent":
            self.conn.execute(
                "INSERT INTO line_quota (month, count) VALUES (?, ?)"
                " ON CONFLICT(month) DO UPDATE SET count = count + ?",
                (month, messages, messages),
            )
        self.conn.commit()
        return int(cur.lastrowid)

    def line_push_exists(self, alert_id: int | None, level: str) -> bool:
        """冪等：同一 alert 已成功推播過就不再推（重試/重跑不重複）。"""
        if alert_id is None:
            return False
        row = self.conn.execute(
            "SELECT 1 FROM line_pushes WHERE alert_id = ? AND level = ?"
            " AND status = 'sent' LIMIT 1", (alert_id, level)).fetchone()
        return row is not None

    def line_quota_flag(self, threshold: int, month: str | None = None) -> bool:
        month = month or datetime.now(timezone.utc).strftime("%Y-%m")
        row = self.conn.execute(
            "SELECT 1 FROM line_quota_flags WHERE month = ? AND threshold = ?",
            (month, threshold)).fetchone()
        return row is not None

    def mark_line_quota_flag(self, threshold: int,
                             month: str | None = None) -> None:
        month = month or datetime.now(timezone.utc).strftime("%Y-%m")
        self.conn.execute(
            "INSERT OR REPLACE INTO line_quota_flags (month, threshold,"
            " notified_at) VALUES (?, ?, ?)",
            (month, threshold, datetime.now(timezone.utc).isoformat()))
        self.conn.commit()

    def line_quota_count(self, month: str | None = None) -> int:
        month = month or datetime.now(timezone.utc).strftime("%Y-%m")
        row = self.conn.execute(
            "SELECT count FROM line_quota WHERE month = ?", (month,)
        ).fetchone()
        return int(row[0]) if row else 0

    # --- 委員會輪次／抑制／對帳（第一輪修法）-----------------------
    def record_committee_turn(self, session_id: int, member: str, role: str,
                              start: float, end: float,
                              card_id: int | None = None,
                              card_start: float | None = None,
                              reason: str = "", evidence: str = "") -> int:
        cur = self.conn.execute(
            "INSERT INTO committee_turns (session_id, member, role,"
            " start_sec, end_sec, card_id, card_start_sec, reason, evidence)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, member, role, start, end, card_id, card_start,
             reason, evidence))
        self.conn.commit()
        return int(cur.lastrowid)

    def update_committee_turn(self, turn_id: int, *, end: float | None = None,
                              card_id: int | None = None,
                              card_start: float | None = None,
                              reason: str | None = None,
                              evidence: str | None = None) -> None:
        fields, vals = [], []
        for k, v in (("end_sec", end), ("card_id", card_id),
                     ("card_start_sec", card_start), ("reason", reason),
                     ("evidence", evidence)):
            if v is not None:
                fields.append(f"{k} = ?")
                vals.append(v)
        if not fields:
            return
        vals.append(turn_id)
        self.conn.execute(
            f"UPDATE committee_turns SET {', '.join(fields)} WHERE id = ?",
            vals)
        self.conn.commit()

    def suppress_segment(self, session_id: int, start: float, member: str,
                         role: str, keywords: list[str], reason: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO committee_suppressed (session_id, start_sec, member,"
            " role, keywords, reason) VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, start, member, role,
             json.dumps(keywords or [], ensure_ascii=False), reason))
        self.conn.commit()
        return int(cur.lastrowid)

    def merge_same_member_alerts(self, session_id: int) -> list[dict]:
        """同委員多張提醒卡合併為一張（一人一卡；只併同 member）。"""
        from .alert_format import merge_same_member_cards
        rows = self.conn.execute(
            "SELECT id, member, start_sec, keywords, divisions, text,"
            " youtube_link, source, reason, request, deadline, summary,"
            " points, responders, structured_source, fallback_reason,"
            " cross_card_flags FROM alerts WHERE session_id = ?"
            " ORDER BY start_sec, id", (session_id,)).fetchall()
        cols = ("id", "member", "start_sec", "keywords", "divisions", "text",
                "youtube_link", "source", "reason", "request", "deadline",
                "summary", "points", "responders", "structured_source",
                "fallback_reason", "cross_card_flags")
        by_member: dict[str, list[dict]] = {}
        for row in rows:
            card = dict(zip(cols, row))
            member = str(card.get("member") or "").strip()
            if not member or "未辨識" in member or "待核對" in member \
                    or "主席" in member or "官員" in member:
                continue
            by_member.setdefault(member, []).append(card)
        merged_log = []
        for member, group in by_member.items():
            if len(group) < 2:
                continue
            merged = merge_same_member_cards(group)
            old_ids = [int(c["id"]) for c in group]
            primary = old_ids[0]
            extra = [i for i in old_ids[1:]]
            self.conn.execute(
                "UPDATE alerts SET start_sec = ?, keywords = ?, divisions = ?,"
                " text = ?, source = ?, reason = ?, request = ?, deadline = ?,"
                " summary = ?, points = ?, responders = ?,"
                " structured_source = ?, fallback_reason = ? WHERE id = ?",
                (merged.get("start_sec"), json.dumps(
                    merged.get("keywords") or [], ensure_ascii=False),
                 json.dumps(merged.get("divisions") or [], ensure_ascii=False),
                 merged.get("text") or "", merged.get("source") or "unknown",
                 merged.get("reason") or "",
                 merged.get("request") or "", merged.get("deadline") or "",
                 merged.get("summary") or "",
                 json.dumps(merged.get("points") or [], ensure_ascii=False),
                 json.dumps(merged.get("responders") or [], ensure_ascii=False),
                 merged.get("structured_source") or "",
                 merged.get("fallback_reason") or "", primary))
            if extra:
                q = ",".join("?" for _ in extra)
                self.conn.execute(
                    f"UPDATE committee_turns SET card_id = ?,"
                    f" card_start_sec = COALESCE(card_start_sec, ?)"
                    f" WHERE card_id IN ({q})",
                    (primary, merged.get("start_sec"), *extra))
                self.conn.execute(
                    f"UPDATE line_pushes SET alert_id = ?"
                    f" WHERE alert_id IN ({q})", (primary, *extra))
                self.conn.execute(
                    f"DELETE FROM alerts WHERE id IN ({q})", extra)
            merged_log.append({"member": member, "merged_ids": old_ids,
                               "primary": primary,
                               "points": len(merged.get("points") or [])})
        self.conn.commit()
        return merged_log

    def reconcile_committee_turns(self, session_id: int) -> dict:
        """會後輪次與卡片自動對帳：未綁卡的委員輪次以同委員時間窗補綁，
        仍找不到就保留 reason（不產卡理由）。"""
        turns = self.conn.execute(
            "SELECT id, member, role, start_sec, end_sec, card_id, reason"
            " FROM committee_turns WHERE session_id = ? ORDER BY start_sec",
            (session_id,)).fetchall()
        alerts = self.conn.execute(
            "SELECT id, member, start_sec FROM alerts WHERE session_id = ?"
            " ORDER BY start_sec", (session_id,)).fetchall()
        used = {a[0] for a in alerts if a[0] in
                {t[5] for t in turns if t[5]}}
        bound = 0
        for tid, member, role, start, end, card_id, reason in turns:
            if card_id:
                continue
            if role != "member":
                continue
            cand = None
            for aid, amember, astart in alerts:
                if aid in used:
                    continue
                if amember != member:
                    continue
                if start - 30 <= astart <= max(end, start) + 180:
                    cand = (aid, astart)
                    break
            if cand:
                self.update_committee_turn(
                    tid, card_id=cand[0], card_start=cand[1],
                    reason=(reason or "reconciled"))
                used.add(cand[0])
                bound += 1
        total = len(turns)
        cards = sum(1 for t in self.conn.execute(
            "SELECT card_id FROM committee_turns WHERE session_id = ?",
            (session_id,)).fetchall() if t[0])
        return {"turns": total, "cards": cards, "unmatched": total - cards,
                "reconciled": bound}

    def committee_report(self, session_id: int) -> dict:
        turns = self.conn.execute(
            "SELECT id, member, role, start_sec, end_sec, card_id,"
            " card_start_sec, reason, evidence FROM committee_turns"
            " WHERE session_id = ? ORDER BY start_sec",
            (session_id,)).fetchall()
        suppressed = self.conn.execute(
            "SELECT start_sec, member, role, keywords, reason"
            " FROM committee_suppressed WHERE session_id = ?"
            " ORDER BY start_sec", (session_id,)).fetchall()
        return {"turns": [dict(zip(
            ("id", "member", "role", "start_sec", "end_sec", "card_id",
             "card_start_sec", "reason", "evidence"), r)) for r in turns],
            "suppressed": [dict(zip(
                ("start_sec", "member", "role", "keywords", "reason"), r))
                for r in suppressed]}

    def close(self) -> None:
        self.conn.close()
