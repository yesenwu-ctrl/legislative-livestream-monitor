"""順稿與雙重檢查（步驟2/3/5）：順稿、字詞檢查、語意檢查回圈。"""
from __future__ import annotations
from .resources import local_inference_lock
import functools, json, os, re, unicodedata, urllib.request
from .extract import readable

OLLAMA_URL=os.environ.get("OLLAMA_URL","http://127.0.0.1:11434/api/generate")
OLLAMA_MODEL=os.environ.get("OLLAMA_MODEL","qwen3.5:9b-mlx")

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_SMALL = {"十": 10, "百": 100, "千": 1000}
_CN_BIG = {"萬": 10000, "億": 100000000}
_MULT = {**_CN_SMALL, **_CN_BIG}
_CN_CHARS = "零〇一二兩三四五六七八九十百千萬億"
_CN_RUN = re.compile(f"[{_CN_CHARS}]+")
_AFTER_OK = set("%％年月日週天個元倍人案件次頁多幾餘")
_PCT = re.compile(rf"百分之\s*([0-9{_CN_CHARS}]+)")
_Q = re.compile(r"(?:\d+(?:\.\d+)?[十百千萬億]*)+")
_TOKEN = re.compile(r"\d+(?:\.\d+)?(?:多|幾)?"
                    r"(?:[%％年月日週天個元倍人案件次頁])?")


def _cn_to_int(s):
    """中文數字 -> int（三千、六億、一億八千萬、十五）。失敗回 None。"""
    total = section = number = 0
    for ch in s:
        if ch in _CN_DIGITS:
            number = _CN_DIGITS[ch]
        elif ch in _CN_SMALL:
            section += (number or 1) * _CN_SMALL[ch]
            number = 0
        elif ch in _CN_BIG:
            section += number
            total += (section or 1) * _CN_BIG[ch]
            section = number = 0
        else:
            return None
    return total + section + number


def _cn_sub(m):
    run = m.group(0)
    prev = m.string[m.start() - 1:m.start()] if m.start() else ""
    if prev.isdigit() or prev == ".":
        return run                     # 1億8千萬：單位交給 _Q 複合解析
    if len(run) < 2:
        nxt = m.string[m.end():m.end() + 1]
        if nxt not in _AFTER_OK:
            return run               # 「一致性」「一律」不要動
    val = _cn_to_int(run)
    return run if val is None else str(val)


def _q_sub(m):
    total = 0.0
    for num, units in re.findall(r"(\d+(?:\.\d+)?)([十百千萬億]*)", m.group(0)):
        v = float(num)
        for u in units:
            v *= _MULT[u]
        total += v
    if total == int(total):
        return str(int(total))
    return ("%f" % total).rstrip("0").rstrip(".")


def canonical_facts(text):
    """數量正規化：空白/全半形/千分位、中文數字->阿拉伯、
    6千萬->60000000、1億8千萬->180000000、百分之五->5%。
    （v11 fix: 舊版只抓阿拉伯數字+字串比對，空格或中文數字一改就誤判/漏抓）"""
    t = unicodedata.normalize("NFKC", text or "")
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"(?<=\d),(?=\d{3})", "", t)
    t = _PCT.sub(lambda m: m.group(1) + "%", t)
    t = _CN_RUN.sub(_cn_sub, t)
    t = _Q.sub(_q_sub, t)
    return t


def fact_tokens(text):
    return set(_TOKEN.findall(canonical_facts(text)))


@functools.lru_cache(maxsize=1)
def _opencc():
    try:
        from opencc import OpenCC
        return OpenCC("s2twp")
    except Exception:
        return None


def _tw(text):
    cc = _opencc()
    return cc.convert(text or "") if cc else (text or "")

def _ollama(prompt,timeout=180,options=None):
    body={"model":OLLAMA_MODEL,"prompt":prompt,"stream":False,"think":False}
    if options:
        body["options"]=options
    payload=json.dumps(body).encode()
    req=urllib.request.Request(OLLAMA_URL,data=payload,headers={"Content-Type":"application/json"})
    try:
        with local_inference_lock("ollama_smoothing"):
            with urllib.request.urlopen(req,timeout=timeout) as r:
                return (json.loads(r.read().decode()).get("response") or "").strip()
    except Exception:
        return ""

def smooth(text):
    """步驟2順稿：LLM優先，失敗規則清理。原文另存不覆寫由呼叫端負責。"""
    out=_ollama("把以下立法院質詢逐字稿順稿：通順、修同音錯字、去贅詞、補標點；"
                "數字一律用阿拉伯數字（年度、重量、金額、百分比、數量、日期），不得國字與阿拉伯數字混用；人名照抄原文，不得補出原文沒有的事實。只輸出順稿後文字：\n"+text[:8000])
    return _tw(out) if out else readable(text)

def fact_diff(original,smoothed):
    """步驟3/5事實檢查：順稿不得出現原文沒有的數字/期限。回傳差異清單。"""
    return sorted(fact_tokens(smoothed) - fact_tokens(original))

def check_words(text,roster=None,corrections=None):
    """步驟3 Subagent1：近形詞與人名稱謂檢查，回傳修正後文字與清單。"""
    fixes=[]
    for wrong in sorted((corrections or {}), key=len, reverse=True):
        right = (corrections or {})[wrong]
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


_PUNCT_PROMPT = (
    "請只為下列立法院質詢逐字稿加上標點符號（，。、：？），"
    "不要改動、增加或刪除任何字詞，不要翻譯、不要摘要。"
    "直接輸出加了標點的文本，不要任何說明：\n")
_PUNCT_STRIP = re.compile(r"[\s，。、；：？！,.;:!?「」『』（）()\[\]…\-—]")
_CJK_SPACE = re.compile(r"(?<=[\u4e00-\u9fff0-9%％])\s+(?=[\u4e00-\u9fff0-9%％])")


def _strip_punct(text):
    return _PUNCT_STRIP.sub("", text or "")


def punctuate(text, timeout=120):
    """只加標點的 LLM 後處理（顯示層用，不動原文證據）。

    Whisper 無 initial_prompt 時中文幾乎不吐標點；initial_prompt 雖能逼出
    標點，但實測在朗讀名單/清單段落會整段幻聽（重複「數位產業署蔡芙蓉署長」
    或混外語），因此改走本機 LLM 只加標點。
    護欄：去掉標點與空白後必須與原文完全相同，否則退回「原樣＋句尾句號」。
    """
    src = (text or "").strip()
    if not src:
        return ""
    for _ in range(2):          # temperature=0；守衛失敗再試一次
        out = _ollama(_PUNCT_PROMPT + src[:8000], timeout=timeout,
                      options={"temperature": 0})
        if not out:
            continue
        if _strip_punct(out) == _strip_punct(src):
            # LLM 愛在數字旁加空白（「有 60 案」「凍結 5% 的」）→ 去掉 CJK/數字間空白
            return _CJK_SPACE.sub("", out)
        # LLM 順手改/刪了字（實測常把重複字修掉）→ 只借它的標點位置、
        # 字元一律用原文（護欄：產出逐字等於原文才算成功）
        cand = _transfer_punct(src, out)
        if cand and _strip_punct(cand) == _strip_punct(src):
            return _CJK_SPACE.sub("", cand)
    return src if src[-1] in "。！？!?" else src + "。"


_PUNCT_CHARS = set("，。、；：？！,.;:!?…")


_TERMINAL_PUNCT = ("。", "！", "？", "!", "?", "…", "】", "」", "）")
_INNER_PUNCT = "，。、；：？！,.;:!?…"


def ensure_sentence_end(text):
    """最小保證：非空文字若沒有句尾標點就補「。」（不改任何字）。"""
    s = (text or "").strip()
    if not s:
        return s
    if s.endswith(_TERMINAL_PUNCT):
        return s
    return s + "。"


def needs_llm_punctuation(text):
    """需要交給 LLM 補「內部」標點嗎？已含標點或太短就不呼叫，省延遲。"""
    s = (text or "").strip()
    if not s:
        return False
    if any(ch in s[1:-1] for ch in _INNER_PUNCT):
        return False
    body = s.rstrip("。！？!?…")
    return len(body) >= 12 and not any(ch in body for ch in _INNER_PUNCT)


def ensure_punctuation(text, timeout=30):
    """卡片顯示層標點保證（2026-12-16 使用者要求）：所有文字都走這裡。

    - 已有內部標點：只補句尾。
    - 長句完全無標點：呼叫 LLM 只加標點（字元護欄在 punctuate 內），
      失敗也至少補句尾，不改字／數字／人名。
    """
    src = (text or "").strip()
    if not src:
        return ""
    if needs_llm_punctuation(src):
        out = punctuate(src, timeout=timeout)
        if out:
            src = out.strip()
    return ensure_sentence_end(src)


def _transfer_punct(src, out):
    """用 out 的標點位置 + src 的字元重建（LLM 改字時仍可取用其斷句）。

    標點先暫存，等到下一個字元與原文對上才補上——避免 LLM 跳字時
    標點被塞進數字中間（「60案」→「6。0案」）。
    """
    res = []
    pending = []
    i = 0
    n = len(src)
    skipped = 0
    for ch in out:
        if ch in _PUNCT_CHARS:
            pending.append(ch)
            continue
        if ch.isspace():
            continue
        while i < n and src[i].isspace():
            i += 1
        if i < n and ch == src[i]:
            res.extend(pending)
            pending = []
            res.append(ch)
            i += 1
        else:
            pending = []
            skipped += 1
            if skipped > 8:
                return None
    res.append(src[i:])
    res.extend(pending)
    return "".join(res)
