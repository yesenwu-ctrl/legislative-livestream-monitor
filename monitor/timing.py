"""逐動作計時（牆鐘毫秒）：寫入 CSV，供每卡耗時與逐段耗時統計。"""
from __future__ import annotations

import csv
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path


class TimingRecorder:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.rows: list[dict] = []
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["action", "start_ms", "end_ms", "duration_ms",
                            "source", "start_sec", "member", "detail",
                            "started_at", "ended_at"])

    @contextmanager
    def measure(self, action: str, *, source: str = "", start_sec: float = 0.0,
                member: str = "", detail: str = ""):
        t0 = time.time()
        try:
            yield
        finally:
            t1 = time.time()
            start_ms = int(t0 * 1000)
            end_ms = int(t1 * 1000)
            row = {"action": action,
                   "start_ms": start_ms,
                   "end_ms": end_ms,
                   "duration_ms": end_ms - start_ms,
                   "source": source, "start_sec": f"{start_sec:.3f}",
                   "member": member, "detail": detail,
                   "started_at": datetime.fromtimestamp(t0).isoformat(
                       timespec="milliseconds"),
                   "ended_at": datetime.fromtimestamp(t1).isoformat(
                       timespec="milliseconds")}
            self.rows.append(row)
            if self.path:
                with self.path.open("a", newline="", encoding="utf-8") as fh:
                    csv.writer(fh).writerow([
                        row["action"], row["start_ms"], row["end_ms"],
                        row["duration_ms"], row["source"], row["start_sec"],
                        row["member"], row["detail"],
                        row["started_at"], row["ended_at"]])

    def summary(self):
        import statistics
        buckets: dict[str, list[int]] = {}
        for r in self.rows:
            key = f"{r['action']}|{r.get('source') or 'n/a'}"
            buckets.setdefault(key, []).append(int(r["duration_ms"]))
        out = []
        for key, vals in sorted(buckets.items()):
            vals = sorted(vals)
            p95 = vals[min(len(vals) - 1, int(round(0.95 * (len(vals) - 1))))]
            out.append({"key": key, "n": len(vals),
                        "avg_ms": round(statistics.mean(vals), 2),
                        "median_ms": statistics.median(vals),
                        "p95_ms": p95, "max_ms": max(vals)})
        return out
