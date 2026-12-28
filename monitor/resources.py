"""本機推論資源佇列：ASR、姓名條 OCR、本機摘錄／順稿共用同一把鎖。

目的（017）：本機 qwen3.5:9b-mlx 摘錄與 ASR/OCR 同時跑會互搶 GPU/CPU，
造成摘錄逾時。所有本機推論動作一律串行排隊，一次只做一件。
雲端 Gemini 不走這把鎖（不佔本機推論資源）。
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

_LOCAL_INFER_LOCK = threading.Lock()
# 簡易稽核數字（測試／報告可讀）：等待次數、目前是否有人持有。
_stats = {"acquired": 0, "wait_ms_total": 0.0}


@contextmanager
def local_inference_lock(label: str = ""):
    """取得本機推論資源；等待期間其他本機工作會排隊。"""
    t0 = time.monotonic()
    _LOCAL_INFER_LOCK.acquire()
    try:
        _stats["acquired"] += 1
        _stats["wait_ms_total"] += (time.monotonic() - t0) * 1000.0
        yield
    finally:
        _LOCAL_INFER_LOCK.release()


def local_inference_busy() -> bool:
    """目前是否有本機推論工作正在執行。"""
    return _LOCAL_INFER_LOCK.locked()


def local_inference_stats() -> dict:
    return dict(_stats)
