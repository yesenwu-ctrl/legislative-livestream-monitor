"""摘錄逾時設定載入（017a）。

預設值與依據寫在專案根目錄 `excerpt-config.yaml`；環境變數可覆寫，
方便測試或現場臨時調整，但文件／報告的預設依據一律以設定檔為準。
"""
from __future__ import annotations

import os
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent.parent / "excerpt-config.yaml"

_DEFAULTS = {
    "gemini_timeout_sec": 45.0,
    "gemini_max_attempts": 2,
    "gemini_retry_sleep_sec": 0.8,
    "local_timeout_sec": 180.0,
    "local_max_attempts": 2,
    "local_serial_queue": True,
    "structured_budget_sec": 420.0,
}

_ENV_KEYS = {
    "gemini_timeout_sec": "MONITOR_GEMINI_TIMEOUT",
    "local_timeout_sec": "MONITOR_OLLAMA_TIMEOUT",
    "local_max_attempts": "MONITOR_OLLAMA_MAX_ATTEMPTS",
    "structured_budget_sec": "MONITOR_STRUCTURED_BUDGET",
}


def load_excerpt_config(path: str | Path | None = None) -> dict:
    """讀取設定檔並套用環境變數覆寫；缺檔／壞檔退回內建預設值。"""
    cfg = dict(_DEFAULTS)
    p = Path(path) if path is not None else CONFIG_PATH
    try:
        import yaml
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        section = raw.get("excerpt") if isinstance(raw, dict) else None
        if isinstance(section, dict):
            for key in cfg:
                if key in section and section[key] is not None:
                    cfg[key] = section[key]
    except Exception:
        pass
    for key, env in _ENV_KEYS.items():
        val = os.environ.get(env)
        if val is None or not str(val).strip():
            continue
        try:
            if isinstance(_DEFAULTS[key], bool):
                cfg[key] = str(val).strip().lower() not in ("0", "false", "no")
            elif isinstance(_DEFAULTS[key], int):
                cfg[key] = int(float(val))
            else:
                cfg[key] = float(val)
        except (TypeError, ValueError):
            pass
    for key, default in _DEFAULTS.items():
        if isinstance(default, bool):
            cfg[key] = bool(cfg[key])
        elif isinstance(default, int):
            cfg[key] = int(cfg[key])
        else:
            cfg[key] = float(cfg[key])
    return cfg


CONFIG = load_excerpt_config()
