"""P0-1 護欄：順稿版 vs 原文（不可改事實）程式檢查 + 原文雜湊確認。

用法：python3 check_guard.py
輸出：事實檢查報告.md
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent
ORIG = BASE / "原文"
CLEAN = BASE / "順稿"

FACT_PATTERNS = [
    ("數字", r"[0-9０-９]+(?:\.[0-9]+)?"),
    ("中文數字", r"[一二兩三四五六七八九十半幾數]{1,4}(?:億|萬|千|百|元|%)"),
    ("期限", r"(?:[0-9一二兩三四五六七八九十半幾數]{1,3}\s*(?:週|星期|個月|月|日|天)內"
             r"|年底前?|本會期|下週|明天|今日|\d{1,2}月\d{1,2}日)"),
    ("機關", r"(?:數位發展部|數位產業署|數產署|資通安全署|國家通訊傳播委員會|"
             r"行政院公共工程委員會|交通部|NCC)"),
    ("承諾語", r"(?:我們會|我們將|一定會|保證|承諾|限期|依法|立即|馬上)"),
]


def body(text: str) -> str:
    """去掉 meta 標題段，只留逐字稿本文。"""
    parts = text.split("逐字稿", 1)
    return parts[1] if len(parts) > 1 else text


def facts(text: str) -> list[tuple[str, str]]:
    out = []
    for label, pat in FACT_PATTERNS:
        for m in re.finditer(pat, text):
            out.append((label, m.group(0)))
    return out


def main() -> int:
    hashes = json.loads((BASE / "原文_sha256.json").read_text())
    lines = ["# P0-1 事實檢查報告", ""]
    # 1) 原文檔未被修改
    bad_hash = []
    for name, digest in hashes.items():
        p = ORIG / name
        if not p.exists():
            bad_hash.append(f"{name} 不見了")
        elif hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            bad_hash.append(f"{name} 已被修改")
    lines.append(f"## 原文檔完整性：{'通過（9/9 未修改）' if not bad_hash else '失敗'}")
    lines += [f"- {b}" for b in bad_hash] or []

    # 2) 順稿版必須存在且事實不得超出原文
    clean_files = sorted(CLEAN.glob("alert-*.md"))
    lines += ["", f"## 順稿檔數：{len(clean_files)}"]
    total_missing = 0
    for cf in clean_files:
        of = ORIG / cf.name
        if not of.exists():
            lines.append(f"- {cf.name}: 找不到對應原文")
            continue
        ofacts = {f for _, f in facts(body(of.read_text(encoding="utf-8")))}
        cfacts = facts(body(cf.read_text(encoding="utf-8")))
        missing = sorted({f for _, f in cfacts if f not in ofacts})
        total_missing += len(missing)
        lines.append(f"- {cf.name}: 順稿事實 token {len(cfacts)} 個，"
                     f"原文找不到的 {len(missing)} 個"
                     + (f" → {missing[:8]}" if missing else "（通過）"))
    lines += ["", f"**事實差異總數：{total_missing}**"
              f"（門檻 0 → {'通過' if total_missing == 0 else '不通過'}）"]
    report = BASE / "事實檢查報告.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if total_missing == 0 and not bad_hash else 1


if __name__ == "__main__":
    raise SystemExit(main())
