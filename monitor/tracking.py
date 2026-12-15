"""第 3 階段：管考表與期限提醒（正確優先；2026-12-15 三階段規格）。

- 管考表存本機 SQLite（`followups` 表；之後可匯出 Google Sheets）。
- 從 alerts 的期限字串解析到期日（兩週內／一個月內／N日內／年底／M月D日前／
  民國年…），解析不出者 due_date=NULL（只列表不提醒）。
- 提醒規則：到期前 3 天、到期當天 → Google Chat 提醒；逾期未結 → 每週一提醒
  一次直到標記結案；同一天同項目同類別不重複（`reminders` 唯一鍵）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
from pathlib import Path

from .notify import format_timestamp


def parse_deadline(text: str, base_date: dt.date) -> dt.date | None:
    """把「兩週內／一個月內／3日內／年底／12月31日前／115年12月31日前」
    轉成日期；認不出就 None。"""
    t = (text or "").strip()
    if not t:
        return None
    m = re.search(r"([0-9一二兩三四五六七八九十]{1,3})\s*(日|天|週|星期|個月|月)內", t)
    if m:
        n = {"一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}.get(
                 m.group(1), None)
        if n is None:
            try:
                n = int(m.group(1))
            except ValueError:
                return None
        unit = m.group(2)
        days = {"日": 1, "天": 1, "週": 7, "星期": 7, "個月": 30, "月": 30}[unit]
        return base_date + dt.timedelta(days=n * days)
    m = re.search(r"(\d{1,2})月(\d{1,2})日", t)
    if m:
        mm, dd = int(m.group(1)), int(m.group(2))
        year = base_date.year
        try:
            d = dt.date(year, mm, dd)
        except ValueError:
            return None
        if d < base_date:
            d = dt.date(year + 1, mm, dd)
        return d
    m = re.search(r"(?:民國|中華民國)?\s*(1[0-9]{2})\s*年\s*(\d{1,2})月(\d{1,2})日",
                  t)
    if m:
        year = int(m.group(1)) + 1911
        try:
            return dt.date(year, int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    if "年底" in t:
        return dt.date(base_date.year, 12, 31)
    return None


SCHEMA = """
CREATE TABLE IF NOT EXISTS followups (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL,
    alert_id INTEGER,
    member TEXT,
    item TEXT NOT NULL,
    deadline_text TEXT,
    due_date TEXT,
    division TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY,
    followup_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    sent_key TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    UNIQUE(followup_id, kind, sent_key)
);
"""


def ensure_schema(store) -> None:
    store.conn.executescript(SCHEMA)
    store.conn.commit()


def sync_followups(store, session_id: int, base_date: dt.date) -> int:
    """把該場有期限的提醒寫進管考表（已存在則不重覆）。"""
    ensure_schema(store)
    rows = store.conn.execute(
        "SELECT id, member, request, deadline, divisions, summary FROM alerts"
        " WHERE session_id = ? AND deadline IS NOT NULL AND deadline != ''",
        (session_id,)).fetchall()
    added = 0
    for aid, member, req, dl, divs, summ in rows:
        exists = store.conn.execute(
            "SELECT 1 FROM followups WHERE alert_id = ?", (aid,)).fetchone()
        if exists:
            continue
        due = parse_deadline(dl, base_date)
        item = (req or summ or dl)[:200]
        store.conn.execute(
            "INSERT INTO followups (session_id, alert_id, member, item,"
            " deadline_text, due_date, division, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)",
            (session_id, aid, member, item, dl,
             due.isoformat() if due else None, divs or "",
             dt.datetime.now().isoformat(timespec="seconds")))
        added += 1
    store.conn.commit()
    return added


def due_reminders(store, today: dt.date) -> list[dict]:
    """今天應發的提醒（未去重）：到期前 3 天、到期當天、逾期每週一。"""
    ensure_schema(store)
    rows = store.conn.execute(
        "SELECT id, member, item, due_date, division FROM followups"
        " WHERE status = 'open' AND due_date IS NOT NULL").fetchall()
    out = []
    for fid, member, item, due_s, div in rows:
        due = dt.date.fromisoformat(due_s)
        delta = (due - today).days
        if delta == 3:
            out.append({"followup_id": fid, "kind": "due_in_3",
                        "member": member, "item": item, "due_date": due_s,
                        "division": div,
                        "sent_key": today.isoformat()})
        elif delta == 0:
            out.append({"followup_id": fid, "kind": "due_today",
                        "member": member, "item": item, "due_date": due_s,
                        "division": div,
                        "sent_key": today.isoformat()})
        elif delta < 0 and today.weekday() == 0:
            out.append({"followup_id": fid, "kind": "overdue_weekly",
                        "member": member, "item": item, "due_date": due_s,
                        "division": div,
                        "sent_key": today.isoformat()})
    return out


def record_reminder(store, item: dict) -> bool:
    """寫入提醒記錄；已存在（同項目/類別/日期）回 False（冪等）。"""
    try:
        store.conn.execute(
            "INSERT INTO reminders (followup_id, kind, sent_key, sent_at)"
            " VALUES (?, ?, ?, ?)",
            (item["followup_id"], item["kind"], item["sent_key"],
             dt.datetime.now().isoformat(timespec="seconds")))
        store.conn.commit()
        return True
    except Exception:
        store.conn.rollback()
        return False


def format_reminder_text(item: dict) -> str:
    label = {"due_in_3": "⏰ 到期前 3 天提醒",
             "due_today": "🔔 今日到期提醒",
             "overdue_weekly": "⚠️ 逾期未結（每週提醒）"}[item["kind"]]
    return (f"{label}\n委員：{item['member'] or '未辨識'}\n"
            f"事項：{item['item']}\n到期日：{item['due_date']}\n"
            f"負責組別：{item['division'] or '未分派（待確認）'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="monitor.tracking")
    parser.add_argument("--db", required=True)
    parser.add_argument("--session", type=int, default=1)
    parser.add_argument("--base-date", required=True,
                        help="會議日期 YYYY-MM-DD（期限解析基準）")
    parser.add_argument("--today", required=True, help="模擬今天 YYYY-MM-DD")
    parser.add_argument("--gchat-dry-run", action="store_true")
    args = parser.parse_args(argv)
    from .gchat import GChatClient, load_webhook_url
    from .storage import Store
    store = Store(args.db)
    sync_followups(store, args.session,
                   dt.date.fromisoformat(args.base_date))
    today = dt.date.fromisoformat(args.today)
    client = GChatClient("" if args.gchat_dry_run else load_webhook_url(),
                         dry_run=args.gchat_dry_run)
    sent = 0
    for item in due_reminders(store, today):
        text = format_reminder_text(item)
        if record_reminder(store, item):
            client.send(text, thread_key="followup-" + str(item["followup_id"]))
            print(text.replace("\n", " | "))
            sent += 1
    print(f"今天 {today} 應發提醒 {sent} 則（已去重）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
