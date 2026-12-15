#!/usr/bin/env python3
"""發言者標註評測：用公報回合（ground truth）比對 SpeakerTracker 的預測。

不需重跑 ASR：直接拿 DB 的 segments.text 依時間順序重放 SpeakerTracker，
再和公報的發言者（嚴格對位：整段落在同一公報回合內）比較。

用法：
  python scripts/eval_speaker.py --db data/db/1118-full2.db \
      --gazette data/measurements/gazette-1118-turns.json
"""
from __future__ import annotations
import argparse, json, sqlite3, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from monitor.extract import NameRoster, SpeakerTracker  # noqa: E402
from monitor.keywords import apply_corrections, load_keywords  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--gazette", required=True)
    ap.add_argument("--roster", default=str(ROOT / "legislators.yaml"))
    ap.add_argument("--keywords", default=str(ROOT / "keywords.yaml"))
    args = ap.parse_args()

    kw = load_keywords(args.keywords)
    roster = NameRoster.load(args.roster, committee="交通委員會")
    turns = [t for t in json.load(open(args.gazette, encoding="utf-8"))
             if t["t"] > 0]
    turns.sort(key=lambda x: x["t"])
    for i, t in enumerate(turns):
        t["end"] = turns[i + 1]["t"] if i + 1 < len(turns) else 10 ** 6

    con = sqlite3.connect(args.db)
    segs = con.execute(
        "select start_sec, end_sec, text from segments order by start_sec"
    ).fetchall()

    tracker = SpeakerTracker(roster)
    ok = bad = skipped = 0
    errors = []
    preds = []
    unlabeled = []
    for s, e, text in segs:
        pred = tracker.update(apply_corrections(text or "", kw.corrections))
        preds.append(pred)
        # 模擬 pipeline 的「主席致謝回填」：本回合未辨識/主席段改成該委員
        if pred not in ("主席", "委員（未辨識）", ""):
            unlabeled.clear()
        else:
            unlabeled.append(len(preds) - 1)
        if tracker.just_thanked:
            for i in unlabeled:
                if i < len(preds):
                    preds[i] = tracker.just_thanked
            unlabeled.clear()
            tracker.just_thanked = None
        pred = preds[-1]
        g = next((t for t in turns if t["t"] <= s + 1 and e <= t["end"] + 1),
                 None)
        if g is None:
            skipped += 1
            continue
        title = g["title"] or ""
        if "立法委員" in title:
            want = g["name"]
        elif "主席" in title:
            want = "主席"
        else:
            skipped += 1
            continue
        if pred == want:
            ok += 1
        elif pred in ("委員（未辨識）", "") and want == "主席":
            ok += 1          # 主席段標未辨識：不影響委員歸屬，計入容忍
        else:
            bad += 1
            errors.append((round(s), pred, want, (text or "")[:34]))
    total = ok + bad
    print(f"評測段數 {total}（略過 {skipped}）｜正確 {ok}"
          f"（{ok / max(1, total) * 100:.0f}%）｜錯誤 {bad}")
    print("錯誤型態 Top：", Counter((p, w) for _, p, w, _ in errors)
          .most_common(10))
    for e in errors[:15]:
        print("  ", e)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
