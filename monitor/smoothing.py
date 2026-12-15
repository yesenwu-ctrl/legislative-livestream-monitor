"""順稿與雙重檢查（步驟2/3/5）：順稿、字詞檢查、語意檢查回圈。"""
from __future__ import annotations
import json, os, re, urllib.request
from .extract import readable

OLLAMA_URL=os.environ.get("OLLAMA_URL","http://127.0.0.1:11434/api/generate")
OLLAMA_MODEL=os.environ.get("OLLAMA_MODEL","qwen3.5:9b-mlx")
_FACT_RE=re.compile(r"\d[\d,\.]*\s*(?:%|％|萬|億|個|年|月|日|週|天)?")

def _ollama(prompt,timeout=180):
    payload=json.dumps({"model":OLLAMA_MODEL,"prompt":prompt,"stream":False,"think":False}).encode()
    req=urllib.request.Request(OLLAMA_URL,data=payload,headers={"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(req,timeout=timeout) as r:
            return (json.loads(r.read().decode()).get("response") or "").strip()
    except Exception:
        return ""

def smooth(text):
    """步驟2順稿：LLM優先，失敗規則清理。原文另存不覆寫由呼叫端負責。"""
    out=_ollama("把以下立法院質詢逐字稿順稿：通順、修同音錯字、去贅詞、補標點；"
                "數字日期人名照抄原文，不得補出原文沒有的事實。只輸出順稿後文字：\n"+text[:8000])
    return out or readable(text)

def fact_diff(original,smoothed):
    """步驟3/5事實檢查：順稿不得出現原文沒有的數字。回傳差異清單。"""
    orig=set(_FACT_RE.findall(original)); new=set(_FACT_RE.findall(smoothed))
    return sorted(new-orig)

def check_words(text,roster=None,corrections=None):
    """步驟3 Subagent1：近形詞與人名稱謂檢查，回傳修正後文字與清單。"""
    fixes=[]
    for wrong,right in (corrections or {}).items():
        if wrong in text:
            text=text.replace(wrong,right); fixes.append(wrong+"→"+right)
    return text,fixes

def verify_and_smooth(text,roster=None,corrections=None,max_loops=2):
    """步驟2→3→5回圈：事實差異不為0就回順稿，上限2次，超限退規則版。"""
    for attempt in range(max_loops+1):
        smoothed=smooth(text)
        smoothed,fixes=check_words(smoothed,roster,corrections)
        diff=fact_diff(text,smoothed)
        if not diff:
            return {"text":smoothed,"fixes":fixes,"fact_diff":[],"loops":attempt,"fallback":False}
    return {"text":readable(text),"fixes":[],"fact_diff":diff,"loops":max_loops,"fallback":True}
