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
    summary TEXT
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
                  summary: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO alerts (session_id, segment_id, level, start_sec,"
            " keywords, divisions, text, youtube_link, source, reason,"
            " member, request, deadline, summary)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, segment_id, level, start,
             json.dumps(keywords, ensure_ascii=False),
             json.dumps(divisions, ensure_ascii=False),
             text, youtube_link, source, reason, member, request, deadline,
             summary),
        )
        self.conn.commit()
        return int(cur.lastrowid)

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

    def close(self) -> None:
        self.conn.close()
