"""Whisper 幻聽防護：黑名單、重複偵測、壓縮比檢查。"""
from __future__ import annotations
import re, zlib
from collections import Counter

BLACKLIST=("請不吝點讚","點讚訂閱","訂閱頻道","開啟小鈴鐺","謝謝觀看","感謝收看",
           "請訂閱","按讚分享","字幕由","Amara","謝謝大家收看")

def is_hallucination(text):
    t=(text or "").strip()
    if not t:
        return True
    if any(b in t for b in BLACKLIST):
        return True
    # 重複句：同子句出現>=3次且佔比過半
    clauses=[c for c in re.split(r"[，。；！？,;!?\n]",t) if len(c)>=4]
    if clauses:
        most=Counter(clauses).most_common(1)[0][1]
        if most>=3 and most>len(clauses)/2:
            return True
    # 壓縮比：重複文字壓縮異常好（社群門檻2.0，長文才判）
    raw=t.encode()
    if len(raw)>120 and len(raw)/max(1,len(zlib.compress(raw)))>2.0:
        # 正常中文壓縮比約1.5-1.7；>2.0疑似重複迴圈
        if clauses and Counter(clauses).most_common(1)[0][1]>=2:
            return True
    return False

def clean(text):
    """回傳清理後文字；幻聽段回空字串（呼叫端標記重轉/略過）。"""
    return "" if is_hallucination(text) else (text or "").strip()
