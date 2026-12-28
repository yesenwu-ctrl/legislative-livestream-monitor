"""Pipeline: audio source -> VAD -> ASR -> keyword match -> SQLite.

v2 hardening (2026-12-14 cross-model review):
- subprocess failures raise instead of silently reporting success;
  zero segments is an error, never a quiet "完成：0 段".
- keyword matching uses the previous segment as sliding context so
  cross-segment red alerts are not lost; start_sec is the current
  segment's.
- ASR refuses to run without OpenCC (simplified output would make
  every traditional keyword miss); --no-asr / --text-file unaffected.
- condition_on_previous_text=False when the installed API supports
  it; pure-hotword echo segments are dropped.

v3 (2026-12-14 B1/B2 real-ASR test):
- initial_prompt is OFF by default: re-applying hotwords every
  segment replaced ~10s of real speech with a hotword echo
  (video 32:42). Proper nouns are handled by the corrections table
  instead. v4 removes the --hotwords-prompt flag entirely: with it
  on, the echo filter cleared a real 15s budget segment wholesale
  (content loss), so it is not a safe experiment switch.
- mlx-whisper already caches weights process-wide (ModelHolder in
  mlx_whisper.transcribe, verified 0.4.3); v2's _install_model_cache
  was a no-op and is removed.
- --time-offset shifts YouTube links for windowed test clips.

v4: one SourceTracker per session (audio and text-file paths) holds
the speaking-context state across segments; long proper nouns are
fuzzy-matched in keywords.py.
"""
from __future__ import annotations

import inspect
import re
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from .extract import (SpeakerTracker, extract_deadline,
                      extract_fields, extract_request, flag_uncertain_units,
                      mask_uncertain_units, summarize)
from .keywords import (AlertDeduper, KeywordSet, SourceTracker,
                       apply_corrections,
                       match_text, match_with_context, normalize)
from .notify import (Alert, ConsoleNotifier, FollowUp, format_timestamp,
                     youtube_timestamp_link)
from .segment import SAMPLE_RATE, EnergySegmenter, Segment, segment_audio_silero
from .storage import Store
from .committee import (IdentityLock, classify_role, has_dual_threshold)
from .timing import TimingRecorder
from .resources import local_inference_lock

# 2026-12-16 定案：ASR 本機優先 Breeze-ASR-25（聯發科台灣華語微調
# Whisper large-v2；Maxkuo/Breeze-ASR-25-mlx-q8 為 MLX 8-bit 直轉，
# 未再訓練）；Qwen3-ASR-zh-TW 為備援。可用 --model 覆寫。
DEFAULT_MODEL = "Maxkuo/Breeze-ASR-25-mlx-q8"
CHUNK_SAMPLES = SAMPLE_RATE



def notify_alert(notifier, alert, alert_id: int | None = None) -> None:
    """Call the notifier, passing alert_id when it supports it (LINE
    bookkeeping needs the row id; console notifiers ignore it)."""
    try:
        notifier.notify(alert, alert_id=alert_id)
    except TypeError:
        notifier.notify(alert)


def _rule_structured(window: str, hits, roster=None, questioner: str = "",
                     primary_official: str = "", reason: str = "",
                     rule_window: str = "") -> dict:
    from .alert_format import (rule_responders, compose_summary, rule_points)
    pts = rule_points(rule_window or window, list(hits or []),
                      source=rule_window or window)
    return {"summary": compose_summary(window, list(hits or [])),
            "points": pts,
            "responders": rule_responders(
                window, getattr(roster, "officials", None) if roster else None,
                questioner, roster=roster,
                primary_official=primary_official),
            "fallback": True, "source": "rule",
            "source_label": "規則式",
            "fallback_reason": reason or "規則式模式"}


_AGENCY_CUE_RE = re.compile(
    r"(?:數位發展部|數位產業署|資通安全署|數發部|數產署|資安署|訴發部|數位部)")
_ENG_AGENCY_RE = re.compile(r"工程會|公共工程委員會|採購法|流標")


def _structured_context_filter(text: str, hits=None, primary_official: str = "") -> str:
    """混機關輪次（例：黃健豪先問工程會再問數發部）只留本署相關段落。"""
    t = str(text or "")
    if not t:
        return t
    kws = [str(k) for k in (hits or []) if str(k).strip()]
    if any(_ENG_AGENCY_RE.search(k) for k in kws):
        return t
    if not _ENG_AGENCY_RE.search(t):
        return t
    # 找最後一次交接給數位發展部/數位產業署官員的段落起點
    cues = list(re.finditer(
        r"(?:接下來|現在|好[，,]?|來[，,]?)?(?:我們)?(?:請|有請)[^。；！？\n]{0,24}"
        r"(?:數位發展部|數位產業署|資通安全署|數發部|數產署|資安署|訴發部|數位部)"
        r"[^。；！？\n]{0,16}", t))
    if cues:
        return t[cues[-1].start():]
    matches = list(_AGENCY_CUE_RE.finditer(t))
    if matches:
        start = max(0, matches[-1].start() - 20)
        return t[start:]
    return t


def _structured(window: str, hits, enabled: bool = True, roster=None,
                questioner: str = "", primary_official: str = "",
                rule_window: str = "") -> dict:
    """即時線定版卡片：LLM 結構化摘錄，失敗退規則式（標 fallback）。"""
    import os
    if not enabled or os.environ.get("MONITOR_STRUCTURED") == "0":
        why = ("structured 關閉（--no-structured）" if not enabled
               else "MONITOR_STRUCTURED=0：規則式模式")
        return _rule_structured(window, hits, roster, questioner,
                                primary_official, reason=why,
                                rule_window=rule_window)
    try:
        from .alert_format import (LOCAL_EXCERPT_TIMEOUT, STRUCTURED_BUDGET,
                                   structure)
        out = structure(window, list(hits or []),
                        timeout=LOCAL_EXCERPT_TIMEOUT,
                        budget=STRUCTURED_BUDGET, roster=roster)
        if out is None:
            return _rule_structured(window, hits, roster, questioner,
                                    primary_official,
                                    reason="LLM 無回應",
                                    rule_window=rule_window)
        return out
    except Exception as exc:
        import sys
        print(f"[警告] 定版卡片產生失敗，退規則式摘錄：{exc!r}", file=sys.stderr)
        return _rule_structured(window, hits, roster, questioner,
                                primary_official,
                                reason=f"LLM 例外：{type(exc).__name__}: {exc!r}",
                                rule_window=rule_window)


def _require(tool: str, hint: str) -> str:
    path = shutil.which(tool)
    if not path:
        raise RuntimeError(f"{tool} not found. {hint}")
    return path


def _close_proc(proc: subprocess.Popen) -> None:
    """Terminate if still running, wait, and close pipes.

    Closing stdout/stderr before raising/returning is what prevents
    ResourceWarning: unclosed file <_io.BufferedReader> (v2 B2 test).
    """
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    for stream in (proc.stdout, proc.stderr, proc.stdin):
        if stream is not None and not stream.closed:
            stream.close()


def pcm_chunks_from_file(path: str, realtime: bool = False,
                         start_seconds: float = 0.0) -> Iterator[np.ndarray]:
    ffmpeg = _require("ffmpeg", "Install with: brew install ffmpeg")
    args = [ffmpeg, "-v", "error"]
    if start_seconds:
        args += ["-ss", f"{start_seconds:.2f}"]
    if realtime:
        args += ["-re"]          # 1x 速率餵音訊（模擬直播）
    args += ["-i", path, "-ac", "1", "-ar", str(SAMPLE_RATE),
             "-f", "f32le", "-"]
    proc = subprocess.Popen(args, stdout=subprocess.PIPE)
    try:
        yield from _read_pcm(proc, f"ffmpeg 讀取檔案 {path}")
    finally:
        _close_proc(proc)


def pcm_chunks_from_url(url: str) -> Iterator[np.ndarray]:
    yt_dlp = _require("yt-dlp", "Install with: pip install yt-dlp (or brew install yt-dlp)")
    ffmpeg = _require("ffmpeg", "Install with: brew install ffmpeg")
    # No -q: yt-dlp errors must be visible, not silently swallowed.
    downloader = subprocess.Popen(
        [yt_dlp, "--no-warnings", "-f", "bestaudio/best", "-o", "-", url],
        stdout=subprocess.PIPE,
    )
    decoder = subprocess.Popen(
        [ffmpeg, "-v", "error", "-i", "pipe:0", "-ac", "1", "-ar",
         str(SAMPLE_RATE), "-f", "f32le", "-"],
        stdin=downloader.stdout, stdout=subprocess.PIPE,
    )
    if downloader.stdout:
        downloader.stdout.close()
    try:
        yield from _read_pcm(decoder, "ffmpeg 解碼串流")
        downloader.wait()
        if downloader.returncode not in (0, None):
            raise RuntimeError(
                f"yt-dlp 下載失敗（exit {downloader.returncode}）：{url}；"
                "請確認連結有效、直播未結束（錯誤訊息見上方 stderr）")
    finally:
        _close_proc(decoder)
        _close_proc(downloader)


def _read_pcm(proc: subprocess.Popen, label: str = "ffmpeg") -> Iterator[np.ndarray]:
    assert proc.stdout is not None
    bytes_per_chunk = CHUNK_SAMPLES * 4
    try:
        while True:
            data = proc.stdout.read(bytes_per_chunk)
            if not data:
                break
            yield np.frombuffer(data[: len(data) - (len(data) % 4)],
                                dtype=np.float32).copy()
    finally:
        # Runs on normal EOF, on error, and on GeneratorExit (consumer
        # stopped early): pipes are always closed before any raise.
        _close_proc(proc)
    if proc.returncode not in (0, None):
        raise RuntimeError(
            f"{label} 失敗（exit {proc.returncode}）；"
            "來源可能不存在、格式不支援或串流已結束")


def is_hotword_echo(text: str, hotwords: list[str]) -> bool:
    """True when transcript is just hotwords echoed back (Whisper
    hallucination). v3 adds repeated-phrase detection: the B2 32:42
    segment was 「數位發展部、數位發展部、數位發展部、資通通報查詢網」
    — removing hotwords left a 7-char near-miss, so the v2 residual
    check missed it. A hotword repeated >=3 times covering most of
    the segment, or any token repeated >=3 times as the majority,
    counts as echo."""
    norm = normalize(text)
    if not norm:
        return True
    clean = re.sub(r"[，。、,.!?！？:：;；\-—\s]", "", norm)
    if not clean:
        return True
    for word in hotwords:
        nw = normalize(word)
        if nw and clean.count(nw) >= 3 \
                and clean.count(nw) * len(nw) >= len(clean) / 2:
            return True
    tokens = [t for t in re.split(r"[，。、,.!?！？:：;；\-—\s]+", norm) if t]
    if tokens:
        most = max(tokens.count(t) for t in set(tokens))
        if most >= 3 and most > len(tokens) / 2:
            return True
    rest = clean
    for word in sorted(hotwords, key=len, reverse=True):
        rest = rest.replace(normalize(word), "")
    return len(rest) <= 2


_HALLUCINATION_PATTERNS = (
    r"請不吝[點点][贊讚]", r"[點点][贊讚].{0,4}訂閱", r"訂閱.{0,4}轉發", r"打[賞賞]",
    r"開啟小鈴鐺", r"按讚分享", r"謝謝大家收看",
    r"字幕志願者", r"明鏡與點點", r"感謝觀看", r"謝謝觀看",
    r"Amara\.org", r"字幕由.{0,12}提供", r"感謝您收看", r"謝謝收看",
    r"請訂閱.{0,6}頻道",
)


def find_repetition_loop(text: str, min_len: int = 4, min_count: int = 3):
    """連續重複同一片段 >= min_count 次（片段長 >= min_len）→ (片段, 次數, 起點)。

    Whisper 退化迴圈（例：「我們要來自討論」x6）在無標點/空白時
    is_hotword_echo 的 token 檢查抓不到，這裡直接掃連續子字串。
    「謝謝謝謝」(len 2) 這類正常疊字不會被誤判。
    """
    n = len(text)
    for L in range(min_len, min(40, n // min_count) + 1):
        for i in range(0, n - L * min_count + 1):
            pat = text[i:i + L]
            k = 0
            while (i + (k + 1) * L <= n
                   and text[i + k * L:i + (k + 1) * L] == pat):
                k += 1
            if k >= min_count:
                return pat, k, i
    return None


def is_hallucination(text: str) -> bool:
    """已知幻聽句黑名單（「請不吝點贊 訂閱…」）或重複迴圈。"""
    if not text:
        return False
    if any(re.search(p, text) for p in _HALLUCINATION_PATTERNS):
        return True
    return find_repetition_loop(text) is not None


def collapse_repetition(text: str) -> str:
    """連續重複 >=3 次的片段折疊成一次（規格：不要靜默丟棄整段）。"""
    loop = find_repetition_loop(text)
    if not loop:
        return text
    pat, k, i = loop
    L = len(pat)
    return text[:i] + pat + text[i + k * L:]


def clean_hallucination(text: str) -> str:
    """黑名單句 → 只刪該句；重複迴圈 → 折疊為一次。"""
    if not text:
        return ""
    sentences = re.split(r"(?<=[。！？!?])", text)
    kept = [s for s in sentences
            if s and not any(re.search(p, s) for p in _HALLUCINATION_PATTERNS)]
    text = "".join(kept).strip()
    if text and any(re.search(p, text) for p in _HALLUCINATION_PATTERNS):
        # 無句號的雜訊（黑名單字串夾在句中）→ 移除命中的片段
        for pat in _HALLUCINATION_PATTERNS:
            text = re.sub(pat, "", text)
        text = re.sub(r"\s{2,}", " ", text).strip()
    return collapse_repetition(text) if text else text


def _correct_structure(sd: dict, corrections: dict) -> dict:
    """把校正表套到結構化摘錄的文字上（LLM 可能照抄 ASR 錯字）。"""
    if not sd or not corrections:
        return sd
    from .alert_format import normalize_zh_numerals
    def fx(t):
        return normalize_zh_numerals(apply_corrections(t or "", corrections))
    sd["points"] = [fx(p) for p in sd.get("points") or []]
    for r in sd.get("responders") or []:
        for k in ("name", "title", "note"):
            if r.get(k):
                r[k] = fx(r[k])
        r["points"] = [fx(p) for p in r.get("points") or []]
    return sd


class Transcriber:
    """mlx-whisper wrapper. Refuses to run without OpenCC."""

    def __init__(self, model: str = DEFAULT_MODEL, language: str = "zh",
                 hotwords: list[str] | None = None,
                 compression_ratio_threshold: float = 2.0,
                 no_speech_threshold: float = 0.6,
                 logprob_threshold: float = -1.0):
        self._converter = self._load_opencc()  # raises if missing
        try:
            import mlx_whisper
        except ImportError as exc:
            raise RuntimeError(
                "mlx-whisper not installed (Apple Silicon only). "
                "Install with: pip install mlx-whisper\n"
                "Or run with --no-asr to test capture/segmentation only."
            ) from exc
        # No model-cache shim: mlx-whisper caches weights itself
        # (ModelHolder in mlx_whisper.transcribe; verified on 0.4.3
        # in the B2 test — repeated transcribes showed no reload).
        self._mlx_whisper = mlx_whisper
        self.model = model
        self.language = language
        # No initial_prompt ever (v4): per-segment hotword prompts
        # caused whole-segment echo hallucination / content loss.
        # hotwords remain only for the echo filter below.
        self.hotwords = hotwords or []
        # v12 社群共識：compression_ratio 2.4→2.0 更早抓重複迴圈；
        # no_speech/logprob 預設不動（VAD 已先擋靜音，收緊反而可能丟內容）
        self.compression_ratio_threshold = compression_ratio_threshold
        self.no_speech_threshold = no_speech_threshold
        self.logprob_threshold = logprob_threshold

    @staticmethod
    def _load_opencc():
        try:
            from opencc import OpenCC
        except Exception as exc:
            raise RuntimeError(
                "未安裝 OpenCC，拒絕執行 ASR：Whisper zh 輸出可能是簡體，"
                "會讓所有繁體關鍵詞失效且看似成功。"
                "安裝：pip install opencc-python-reimplemented"
                "（或用 --no-asr / --text-file 測試其他層）") from exc
        return OpenCC("s2twp")

    def _transcribe_once(self, segment: Segment) -> str:
        kwargs = dict(path_or_hf_repo=self.model, language=self.language)
        try:
            params = inspect.signature(self._mlx_whisper.transcribe).parameters
        except (TypeError, ValueError):
            params = {}
        if "condition_on_previous_text" in params:
            kwargs["condition_on_previous_text"] = False
        if "compression_ratio_threshold" in params:
            kwargs["compression_ratio_threshold"] = self.compression_ratio_threshold
        if "no_speech_threshold" in params:
            kwargs["no_speech_threshold"] = self.no_speech_threshold
        if "logprob_threshold" in params:
            kwargs["logprob_threshold"] = self.logprob_threshold
        result = self._mlx_whisper.transcribe(segment.samples, **kwargs)
        text = (result.get("text") or "").strip()
        return self._converter.convert(text)

    def transcribe(self, segment: Segment) -> str:
        self.last_suspect = False
        # 與 OCR／本機摘錄共用本機推論鎖：不讓 ASR 與摘錄同時搶資源。
        with local_inference_lock("asr"):
            text = self._transcribe_once(segment)
            if text and is_hallucination(text):
                # 失敗段重解碼一次；仍幻聽 → 折疊重複/刪黑名單句並標記 suspect
                retry = self._transcribe_once(segment)
                if retry and not is_hallucination(retry):
                    text = retry
                else:
                    text = clean_hallucination(text)
                    self.last_suspect = True
        if self.hotwords and is_hotword_echo(text, self.hotwords):
            # 空字串（真靜音/無語音）不算 suspect；只有非空卻被當回聲才標
            self.last_suspect = bool(text)
            return ""
        from .hallucination import clean as _hallu_clean
        cleaned = _hallu_clean(text)
        if cleaned != text:
            self.last_suspect = True
        return cleaned


def _looks_official_reply(text: str) -> bool:
    """官員答詢開場／自稱（避免部長回答被歸到委員名下）。"""
    raw = (text or "").strip()
    t = re.sub(r"^[\[（(\d:：\s]+", "", raw)
    if re.match(
            r"^(?:謝謝委員|感謝委員|跟委員報告|報告委員|委員指教|委員好|"
            r"是[，,、\s].{0,12}(?:報告|說明)|本署|本部|本局|本會|本處|"
            r"我們會|我們已經|我想跟委員|我來跟委員|向委員報告)", t):
        return True
    head = t[:36]
    if re.search(r"謝謝委員(?:的)?(?:提醒|提問|質詢|指教|關心|支持|建議)|"
                 r"跟委員報告|報告委員|向委員報告|委員指教", head):
        # 同段前半是委員問句、官員回答接在後面時，不整段改歸官員
        if re.search(r"請說明|請回答|有沒有|是不是|為什麼|多少|本席|請問", t[:60]):
            return False
        return True
    return False


def _iter_replay_segments(replay_segments):
    """把既有 DB 的逐字段落轉成 Segment（不重跑 ASR）。"""
    for item in replay_segments or []:
        if isinstance(item, dict):
            start, end = float(item["start_sec"]), float(item["end_sec"])
            text = item.get("text") or ""
        elif isinstance(item, (tuple, list)):
            start, end, text = float(item[0]), float(item[1]), item[2] or ""
        else:
            start, end = float(item.start_sec), float(item.end_sec)
            text = getattr(item, "text", "") or ""
        seg = Segment(start=start, end=end,
                      samples=np.zeros(0, dtype=np.float32))
        seg.replay_text = text
        yield seg


_PROC_RE = re.compile(
    r"宣讀|決議|散會|會議結束|報告事項|休息|現在開會|議事錄|"
    r"請議事人員|登記第|截止收件|有沒有意見|照案通過|保留送協商|"
    r"繼續處理|主席有請|發言完畢")


def _looks_procedural(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return True
    if re.search(r"^(?:謝謝|感謝)\s*[^，。]{0,8}(?:委員|主席)", t) and len(t) < 60:
        return True
    return bool(_PROC_RE.search(t)) and not re.search(
        r"本席|請問|請教|質詢|要求|凍結|刪減|書面報告|給我|我希望", t)


def _looks_like_member_question(text: str) -> bool:
    t = (text or "").strip()
    if not t or _looks_procedural(t):
        return False
    if re.search(r"議事錄|報告事項|宣讀|散會|會議結束|休息|決議|截止收件|"
                 r"發言完畢|登記第|有沒有意見|詢問各位委員", t):
        return False
    if re.search(r"^(?:好[，,、\s]*)?(?:謝謝|感謝|謝)\s*(?:主席|召集委員|召委)", t):
        return True
    if re.search(r"(?:主席好|兆委好|召委好|趙偉好|趙薇好)", t) and re.search(
            r"部長|署長|主委|院長|請教|請問|救教|我想要|本席|要求", t):
        return True
    return bool(re.search(r"本席|請問|請教|救教|我想要向|我想問|我要問", t))


def _looks_chair_interjection(text: str) -> bool:
    """主席本人被誤判為委員時的程序/交接句（不得因此切斷委員回合）。"""
    t = (text or "").strip()
    if not t:
        return False
    if _looks_procedural(t):
        return True
    if re.search(r"議事錄|有沒有意見|散會|截止收件|報告事項|宣讀|"
                 r"作以下決議|決議：|會議結束", t) and not re.search(
            r"本席|請問|請教|質詢|要求|凍結|刪減", t):
        return True
    if re.search(r"(?:請|有請|麻煩|邀請)[^。；！？\n]{0,20}"
                 r"(?:部長|署長|主委|副主任委員|主任委員|局長|處長|司長|院長)"
                 r"[^。；！？\n]{0,12}(?:回答|說明|報告|回應)", t) and not re.search(
            r"本席|請問|請教|質詢", t):
        return True
    return False


def _looks_substantive_turn(text: str) -> bool:
    """排除只有「有請部長／署長」的進場短句，不得單獨出一張卡。"""
    t = (text or "").strip()
    if len(t) >= 80:
        return True
    if re.search(r"本席|請問|請教|救教|質詢|要求|凍結|刪減|書面報告|"
                 r"多久|多少|為什麼|如何|有沒有|嗎|？|\?|"
                 r"追問|詢問|想問|請說明|怎麼|進度|查核", t):
        return True
    if re.search(r"(?:有請|邀請|麻煩|請)[^。；！？]{0,20}"
                 r"(?:部長|署長|主委|局長|處長|司長|院長|主任委員)", t):
        return False
    return len(t) >= 40


_REPORT_START_RE = re.compile(
    r"(?:請|有請|邀請|麻煩)[^。；！？\n]{0,30}"
    r"(?:部長|署長|主委|主任委員|副主委|局長|處長|司長|院長|副署長|副部長)"
    r"[^。；！？\n]{0,20}(?:報告|業務報告|施政報告|專案報告|預算報告)"
    r"|(?:現在|接下來|首先|本日會議|本次會議)[^。；！？\n]{0,20}"
    r"(?:業務報告|施政報告|專案報告|預算報告)"
    r"|進行[^。；！？\n]{0,24}(?:業務報告|施政報告|專案報告)")
_REPORT_END_RE = re.compile(
    r"進行[詢巡質]答|開始[詢巡質]答|(?:現在|接下來|首先)[^。；！？\n]{0,16}"
    r"請[^。；！？\n]{0,10}(?:委員|召委)[^。；！？\n]{0,8}"
    r"(?:發言|質詢|詢答|諮詢)")


def _looks_report_start(text: str) -> bool:
    """主席請官員業務／施政／預算報告 → 進入報告階段（不得產質詢卡）。"""
    return bool(_REPORT_START_RE.search(text or ""))


def _looks_report_end(text: str) -> bool:
    """主席宣布開始詢答或請委員發言 → 結束報告階段。"""
    return bool(_REPORT_END_RE.search(text or ""))


# 長時間未知段：超過此秒數仍未辨識 → 觸發新輪次檢查、保留並標待核對。
LONG_UNKNOWN_GAP = 45.0

_CALL_BOUNDARY_RE = re.compile(
    r"^(?:好[，,、\s]*)?(?:謝謝主席[，,、\s]*)?"
    r"(?:(?:接下來|現在|再來|再|接著|我們|來)[，,、\s]*)*"
    r"(?:請|有請|邀請|麻煩)\s*(?:我們)?[^，。；！？\n]{0,12}?"
    r"(?:委員|召委)\s*(?:諮詢|質詢|發言|說明|繼續)")


def _looks_like_member_call_boundary(text: str) -> bool:
    """主席請下一位委員（含唱名被 ASR 聽壞）→ 必須切新輪次。"""
    t = (text or "").strip()
    if not t or len(t) > 140:
        return False
    return bool(_CALL_BOUNDARY_RE.search(t))


_OTHER_AGENCIES = (
    "工程會", "公共工程委員會", "交通部", "經濟部", "國發會", "國科會",
    "NCC", "國家通訊傳播委員會", "內政部", "教育部", "衛福部", "文化部",
    "農業部", "環境部", "財政部", "金管會", "海委會", "陸委會",
)


def _member_turn_relevance_cue(text: str, roster=None, official: str = "") -> bool:
    """委員回合無關鍵詞命中時，是否明確在質詢本場列席機關／官員。"""
    t = str(text or "")
    if not t:
        return False
    terms: list[str] = []
    if official:
        terms.extend(str(official).split())
    if roster is not None and official:
        # 只取本場主要列席官員所屬機關／職稱，不用其他部會官員泛稱。
        for ministry, title, name in (getattr(roster, "official_roles", None)
                                      or []):
            if name and name in str(official):
                terms.extend([str(ministry or ""), str(title or ""),
                              str(name or "")])
    terms.extend(["數位發展部", "數位部", "數發部", "數位產業署", "數產署",
                  "資通安全署", "資安署"])
    hits = [x for x in dict.fromkeys(terms) if x and x in t]
    if not hits:
        return False
    generic = {"部長", "署長", "副署長", "副部長", "次長", "司長", "局長",
               "處長", "主委", "主任委員"}
    if all(x in generic for x in hits) and any(a in t for a in _OTHER_AGENCIES):
        return False
    return True


def _screen_note_for_card(note: str, evidence: dict, member: str) -> str:
    """短暫姓名條雜訊（未達持續一致且唱名已確認）不列卡片待核對。"""
    n = str(note or "").strip()
    if not n:
        return ""
    ev = evidence or {}
    if ev.get("strip_short_fill"):
        return n
    if "短暫" in n and member and not str(member).startswith(
            ("委員（未辨識）", "待核對", "未辨識")):
        return ""
    return n


def run_pipeline(
    chunks: Iterator[np.ndarray],
    *,
    keywords: KeywordSet,
    store: Store,
    session_id: int,
    source_url: str | None = None,
    transcriber: Transcriber | None = None,
    vad: str = "energy",
    vad_threshold: float = 0.02,
    max_seconds: float | None = None,
    time_offset: float = 0.0,
    notifier: ConsoleNotifier | None = None,
    roster=None,
    latency_log: str | None = None,
    official: str = "",
    followup_seconds: float = 120.0,
    structured: bool = True,
    punctuate: bool = False,
    screen_tracker=None,
    ivod_client=None,
    timing_log: str | None = None,
    replay_segments=None,
    start_offset: float = 0.0,
    plenary=None,
) -> dict[str, int]:
    notifier = notifier or ConsoleNotifier()
    timing = TimingRecorder(timing_log)
    identity = IdentityLock(roster=roster, ivod=ivod_client,
                            strip=screen_tracker)
    deduper = AlertDeduper()
    tracker = SourceTracker()
    speakers = SpeakerTracker(roster)
    if vad == "silero":
        from .segment import SileroStreamSegmenter
        segmenter = SileroStreamSegmenter(max_seconds=25.0)
    else:
        segmenter = EnergySegmenter(threshold=vad_threshold)
    stats = {"segments": 0, "alerts": 0, "turns": 0, "suppressed": 0}
    elapsed = 0.0
    previous_text = ""
    recent: list[str] = []
    recent_display: list[str] = []
    unlabeled_ids: list[int] = []
    clock0 = time.time()
    pending: dict | None = None
    active_turn: dict | None = None
    turn_pending: list[dict] = []
    report_phase = False
    unknown_run_start: float | None = None
    unknown_run_end: float | None = None
    unknown_run_ids: list[int] = []
    pending_review_id: int | None = None
    unknown_run_marked = False
    unresolved_call_pending = False
    next_ivod_poll = 0.0
    timing_mode = ("replay_compressed" if replay_segments is not None
                   else "live")
    ivod_interval = (float(getattr(ivod_client, "poll_interval", 60.0))
                     if ivod_client is not None else 60.0)

    chair_name = getattr(roster, "chair", "") if roster is not None else ""
    committee_members = []
    if roster is not None:
        committee_members = list(getattr(roster, "committee_members", None)
                                 or getattr(roster, "all_members", None) or [])
    officials = (getattr(roster, "officials", None) if roster is not None
                 else None)

    # --start-seconds 續接：沿用同一 DB 上一段委員（避免切在質詢中途）
    if start_offset > 0:
        try:
            row = store.conn.execute(
                "SELECT s.member FROM segments s"
                " JOIN sessions ss ON ss.id = s.session_id"
                " WHERE ss.source = (SELECT source FROM sessions WHERE id = ?)"
                " AND s.start_sec < ? AND s.member IS NOT NULL"
                " AND s.member NOT IN ('', '主席', '委員（未辨識）')"
                " AND s.member != ?"
                " ORDER BY s.start_sec DESC LIMIT 1",
                (session_id, start_offset, chair_name)).fetchone()
            if row and row[0]:
                speakers.member = row[0]
                speakers.turn_member = row[0]
        except Exception:
            pass

    def poll_ivod(t: float) -> None:
        nonlocal next_ivod_poll
        if ivod_client is None:
            return
        if t + 1e-6 >= next_ivod_poll:
            with timing.measure("ivod_poll", start_sec=t):
                try:
                    ivod_client.poll(t)
                except Exception as exc:
                    import sys as _sys
                    print(f"[IVOD發言名單] 輪詢失敗，沿用舊訊號：{exc!r}",
                          file=_sys.stderr)
            next_ivod_poll = t + max(10.0, ivod_interval)

    def flush_followup(now_sec: float) -> None:
        nonlocal pending
        if not pending or not pending["lines"]:
            pending = None
            return
        follow = FollowUp(pending["alert"], pending["lines"][:6],
                          pending["at"])
        fn = getattr(notifier, "notify_followup", None)
        if callable(fn):
            fn(follow)
        pending = None

    def is_official(text: str) -> bool:
        return _looks_official_reply(text) or bool(__import__("re").search(
            r"跟委員報告|報告委員|謝謝委員|委員指教|本署|本部|我們會|"
            r"我們已經|我們現在|我們的|我想|實際|大概|應該", text))

    def record_suppressed(start, member, role, match, reason):
        try:
            store.suppress_segment(
                session_id, start, member or "", role,
                list(match.all_hits) if match else [], reason)
            stats["suppressed"] = stats.get("suppressed", 0) + 1
        except Exception:
            pass

    def merge_match_into_turn(turn: dict, match, segment_id, start, display):
        if not turn["alerted"]:
            turn["alerted"] = True
            turn["level"] = match.level
            turn["source"] = match.source
            turn["reason"] = match.reason or ""
            turn["alert_segment_id"] = segment_id
            turn["first_display"] = display
            turn["start_sec"] = turn.get("start_sec", start)
            turn["keywords"] = list(match.all_hits)
            turn["divisions"] = list(match.divisions)
        else:
            if match.level == "red":
                turn["level"] = "red"
            for k in match.all_hits:
                if k not in turn["keywords"]:
                    turn["keywords"].append(k)
            for d in match.divisions:
                if d not in turn["divisions"]:
                    turn["divisions"].append(d)
            if match.source == "questioning":
                turn["source"] = "questioning"
            if not turn.get("reason") and match.reason:
                turn["reason"] = match.reason

    CARD_MERGE_WINDOW = 90.0
    card_buffer: dict[str, dict] = {}
    card_due: dict[str, float] = {}

    def _merge_turn_into(base: dict, extra: dict) -> None:
        texts = list(base.get("texts") or []) + list(extra.get("texts") or [])
        texts.sort(key=lambda x: x[0])
        base["texts"] = texts
        mtexts = (list(base.get("member_texts") or [])
                  + list(extra.get("member_texts") or []))
        mtexts.sort(key=lambda x: x[0])
        base["member_texts"] = mtexts
        for field in ("keywords", "divisions"):
            vals = list(base.get(field) or [])
            for v in extra.get(field) or []:
                if v not in vals:
                    vals.append(v)
            base[field] = vals
        if extra.get("level") == "red":
            base["level"] = "red"
        if extra.get("source") == "questioning":
            base["source"] = "questioning"
        if not base.get("reason") and extra.get("reason"):
            base["reason"] = extra["reason"]
        if not base.get("request") and extra.get("request"):
            base["request"] = extra["request"]
        if not base.get("deadline") and extra.get("deadline"):
            base["deadline"] = extra["deadline"]
        if extra.get("screen_note") and not base.get("screen_note"):
            base["screen_note"] = extra["screen_note"]
        base["start_sec"] = min(float(base.get("start_sec") or 0.0),
                                float(extra.get("start_sec") or 0.0))
        base["last_sec"] = max(float(base.get("last_sec") or 0.0),
                               float(extra.get("last_sec") or 0.0))
        if not base.get("alerted") and extra.get("alerted"):
            base["alerted"] = True
            base["alert_segment_id"] = extra.get("alert_segment_id")
            base["first_display"] = extra.get("first_display") or ""
        tids = list(base.get("turn_ids") or [])
        if extra.get("turn_id") is not None:
            tids.append(extra["turn_id"])
        for t in extra.get("turn_ids") or []:
            if t not in tids:
                tids.append(t)
        base["turn_ids"] = list(dict.fromkeys(tids))

    def emit_turn(turn: dict) -> None:
        nonlocal pending
        member = turn.get("member") or ""
        start_sec = turn.get("start_sec") or 0.0
        last_sec = turn.get("last_sec") or start_sec
        items = [(t, x) for t, x in turn.get("texts") or [] if x]
        context_plain = " ".join(x for _, x in items).strip()
        if not context_plain:
            return
        turn_close_t = time.time()
        with timing.measure("turn_end", start_sec=last_sec,
                            member=member,
                            detail=f"segments={len(items)}"):
            pass
        kws = list(turn.get("keywords") or [])
        level = turn.get("level") or "yellow"
        link = (youtube_timestamp_link(source_url,
                                       start_sec + time_offset)
                if source_url else None)
        request = turn.get("request") or extract_request(context_plain)
        deadline = turn.get("deadline") or extract_deadline(context_plain)
        screen_note = turn.get("screen_note") or ""
        display = context_plain[:4000]
        timed_context = "\n".join(
            f"[{format_timestamp(t + time_offset)}] {x}"
            for t, x in items)
        m_items = turn.get("member_texts") or items
        member_context = "\n".join(
            f"[{format_timestamp(t + time_offset)}] {x}"
            for t, x in m_items)
        structured_ctx = _structured_context_filter(
            timed_context or context_plain, kws, official)
        structured_rule_ctx = _structured_context_filter(
            member_context, kws, official)
        with timing.measure("structured", start_sec=start_sec,
                            member=member):
            structured_out = _structured(
                mask_uncertain_units(structured_ctx),
                kws, structured, roster=roster, questioner=member,
                primary_official=official,
                rule_window=mask_uncertain_units(structured_rule_ctx))
            if structured_out:
                _correct_structure(structured_out, keywords.corrections)
                from .alert_format import guard_role_reversal
                guard_role_reversal(
                    structured_out, structured_ctx,
                    officials=officials, roster=roster,
                    questioner=member, chair=chair_name,
                    primary_official=official,
                    focus_keywords=kws)
        from .alert_format import compose_summary
        summary = compose_summary(context_plain, kws, structured_out)
        flags = flag_uncertain_units(context_plain)
        if flags:
            summary = ((summary or "") +
                       f"【數字單位待核對：{'、'.join(flags)}】").strip()
        if screen_note:
            summary = ((summary or "") + " " + screen_note).strip()
        if punctuate and summary:
            from .smoothing import ensure_punctuation
            summary = ensure_punctuation(summary)
        with timing.measure("persist_card", start_sec=start_sec,
                            member=member):
            alert_id = store.add_alert(
                session_id, turn.get("alert_segment_id"),
                level, start_sec, kws,
                list(turn.get("divisions") or []),
                display, link, source=turn.get("source") or "unknown",
                reason=turn.get("reason") or None,
                member=member or None,
                request=request or None, deadline=deadline or None,
                summary=summary or None,
                points=(structured_out or {}).get("points"),
                responders=(structured_out or {}).get("responders"),
                structured_source=(structured_out or {}).get(
                    "source_label") or (structured_out or {}).get(
                    "source") or "rule",
                fallback_reason=(structured_out or {}).get(
                    "fallback_reason") or "")
        src = (structured_out or {}).get("source") or "rule"
        print(f"[LLM] 提醒 #{alert_id} [{format_timestamp(start_sec)}] "
              f"摘錄來源：{src}", file=__import__("sys").stderr)
        alert = Alert(level=level, start_sec=start_sec, text=display,
                      keywords=kws,
                      divisions=list(turn.get("divisions") or []),
                      youtube_link=link,
                      source=turn.get("source") or "unknown",
                      reason=turn.get("reason") or "", member=member,
                      request=request or "", deadline=deadline or "",
                      official=official, summary=summary or "",
                      structured=structured_out)
        delay_ms = int((time.time() - turn_close_t) * 1000)
        notify_detail = (f"turn_end_sec={last_sec:.3f};"
                         f"delay_ms={delay_ms};mode={timing_mode}")
        with timing.measure("notify", start_sec=start_sec,
                            member=member, detail=notify_detail):
            notify_alert(notifier, alert, alert_id)
        stats["alerts"] += 1
        tids = list(dict.fromkeys(
            [t for t in (turn.get("turn_ids") or []) if t is not None]
            + ([turn["turn_id"]] if turn.get("turn_id") is not None else [])))
        for tid in tids:
            store.update_committee_turn(tid, card_id=alert_id,
                                        card_start=start_sec,
                                        reason="card")
        print(f"[一人一卡] {member} [{format_timestamp(start_sec)}–"
              f"{format_timestamp(last_sec)}] 合併成 1 張卡"
              f"（{len(items)} 段、{len(kws)} 個關鍵詞）",
              file=__import__("sys").stderr)
        if followup_seconds > 0:
            pending = {"alert": alert,
                       "deadline": last_sec + followup_seconds,
                       "lines": [], "member": member,
                       "at": last_sec + followup_seconds}
        if latency_log:
            now = time.time()
            latency = now - clock0 - last_sec
            with open(latency_log, "a", encoding="utf-8") as fh:
                fh.write(f"{now:.3f},{last_sec:.2f},{latency:.2f},"
                         f"{level},{member}\n")

    def flush_due_cards(now_sec: float, force: bool = False) -> None:
        due = [k for k in list(card_buffer)
               if force or now_sec > card_due.get(k, 0.0)]
        due.sort(key=lambda k: float(card_buffer[k].get("start_sec") or 0.0))
        for key in due:
            turn = card_buffer.pop(key, None)
            card_due.pop(key, None)
            if turn:
                emit_turn(turn)

    def flush_turn() -> None:
        nonlocal active_turn
        turn = active_turn
        active_turn = None
        if not turn:
            return
        member = turn.get("member") or ""
        role = turn.get("role") or "member"
        start_sec = turn.get("start_sec") or 0.0
        last_sec = turn.get("last_sec") or start_sec
        items = [(t, x) for t, x in turn.get("texts") or [] if x]
        context_plain = " ".join(x for _, x in items).strip()
        tid = turn.get("turn_id")
        if tid:
            store.update_committee_turn(
                tid, end=last_sec,
                evidence=__import__("json").dumps(
                    turn.get("evidence") or {}, ensure_ascii=False))
        substantive = _looks_substantive_turn(context_plain)
        fallback_ctx = bool(
            role == "member" and not turn.get("alerted") and context_plain
            and substantive and not report_phase
            and _member_turn_relevance_cue(context_plain, roster, official))
        if fallback_ctx:
            turn["alerted"] = True
            turn["level"] = "yellow"
            turn["source"] = "fallback_context"
            turn["reason"] = "委員質詢本署業務（無關鍵詞命中，上下文保留）"
            turn["keywords"] = ["本署業務"]
            turn["divisions"] = []
            turn["alert_segment_id"] = (turn.get("first_segment_id")
                                        or turn.get("alert_segment_id"))
            turn["first_display"] = context_plain
        should_card = bool(role == "member" and turn.get("alerted")
                           and context_plain and substantive)
        if (role == "member" and turn.get("alerted") and context_plain
                and not substantive):
            try:
                store.suppress_segment(
                    session_id, start_sec, member, role,
                    list(turn.get("keywords") or []), "invite_only")
                stats["suppressed"] = stats.get("suppressed", 0) + 1
            except Exception:
                pass
            if tid:
                store.update_committee_turn(tid, reason="invite_only")
            return
        key = member.strip()
        bufferable = bool(key and not any(
            x in key for x in ("未辨識", "待核對", "主席", "官員")))
        # 019：同委員短中斷多段合併（長時間同人多段 → 一人一卡、只通知一次）
        if (bufferable and key in card_buffer and role == "member"
                and context_plain and substantive):
            buf = card_buffer[key]
            gap = float(start_sec) - float(buf.get("last_sec") or 0.0)
            if gap <= CARD_MERGE_WINDOW:
                turn["last_sec"] = float(last_sec)
                _merge_turn_into(buf, turn)
                card_due[key] = float(buf.get("last_sec") or last_sec) \
                    + CARD_MERGE_WINDOW
                return
            flush_due_cards(10 ** 9, force=False)
        if should_card:
            turn["last_sec"] = float(last_sec)
            if bufferable:
                if tid is not None:
                    turn["turn_ids"] = [tid]
                card_buffer[key] = turn
                card_due[key] = float(last_sec) + CARD_MERGE_WINDOW
            else:
                emit_turn(turn)
        else:
            reason = turn.get("reason") or (
                "no_alert_match" if role == "member" else f"role_{role}")
            if tid:
                store.update_committee_turn(tid, reason=reason)

    def handle(segment: Segment) -> None:
        nonlocal previous_text, pending, active_turn, turn_pending, report_phase
        nonlocal unknown_run_start, unknown_run_end, unknown_run_ids
        nonlocal pending_review_id, unknown_run_marked
        nonlocal unresolved_call_pending
        flush_due_cards(segment.start)
        if pending and segment.start > pending["deadline"]:
            flush_followup(segment.start)
        poll_ivod(segment.start)
        replay_text = getattr(segment, "replay_text", None)
        if replay_text is not None:
            text = replay_text
        else:
            text = transcriber.transcribe(segment) if transcriber else ""
        match = (match_with_context(previous_text, text, keywords,
                                    tracker=tracker) if text else None)
        display = apply_corrections(text, keywords.corrections) if text else text
        if text and match and match.is_alert and punctuate:
            from .smoothing import ensure_punctuation
            display = ensure_punctuation(display)
        if text:
            previous_text = text
            recent.append(text)
            del recent[:-3]
            recent_display.append(display)
            del recent_display[:-3]
        if text:
            fields = extract_fields(text, speakers)
            window = display if len(display) >= 20 else " ".join(recent[-2:])
            fields["request"] = extract_request(window)
            fields["deadline"] = extract_deadline(window)
            fields["summary"] = summarize(window, match.all_hits
                                          if match else None)
        else:
            fields = {"member": speakers.member, "request": "",
                      "deadline": "", "summary": ""}

        voice_member = fields.get("member") or ""
        is_chair_turn = bool(getattr(speakers, "is_chair_turn", False))
        is_official_turn = bool(getattr(speakers, "is_official_turn", False))
        role = classify_role(voice_member, roster,
                             is_chair_turn=is_chair_turn,
                             is_official_turn=is_official_turn)
        # 報告階段（業務／施政／預算報告）：主席請官員報告後，主席宣布
        # 詢答或請委員發言前，一律不得產質詢卡（009 陳金德報告段誤產卡）。
        if (text and _looks_report_start(text)
                and (role in ("chair", "official")
                     or is_chair_turn or is_official_turn
                     or voice_member == chair_name)):
            if not report_phase:
                flush_turn()
                turn_pending = []
            report_phase = True
        elif text and report_phase and _looks_report_end(text):
            report_phase = False
            flush_turn()
            turn_pending = []
        if report_phase:
            role = "report"
        if unresolved_call_pending and getattr(speakers, "member", ""):
            unresolved_call_pending = False
        call_boundary = bool(text and _looks_like_member_call_boundary(text))
        if (unresolved_call_pending and role == "chair"
                and text and not call_boundary
                and not _looks_procedural(text)):
            # 主席唱名失敗後，下一段不可當成主席本人質詢（保留未辨識待核對）
            role = "unknown"
            fields["member"] = "委員（未辨識）"
        raw_role = role
        raw_unknown = bool(
            raw_role == "unknown" and text and not report_phase
            and not _looks_procedural(text))
        if raw_unknown:
            if unknown_run_start is None:
                unknown_run_start = segment.start
                unknown_run_ids = []
                unknown_run_marked = False
                pending_review_id = None
            unknown_run_end = segment.end
            long_unknown = (
                unknown_run_end - unknown_run_start >= LONG_UNKNOWN_GAP)
        else:
            unknown_run_start = None
            unknown_run_end = None
            unknown_run_ids = []
            unknown_run_marked = False
            pending_review_id = None
            long_unknown = False
        fields["screen_note"] = ""
        evidence = {}
        # 影像姓名條與唱名仲裁（identity 內部已走姓名條 60 秒一致優先；
        # 舊介面 screen_tracker.arbitrate_at 由 IdentityLock 相容處理）
        with timing.measure("identity", start_sec=segment.start):
            if (text and role == "chair" and chair_name
                    and voice_member == chair_name
                    and _looks_like_member_question(text)):
                # 主席本人（召委）由代理主席主持時質詢：內容明顯是委員質詢，
                # 不得因姓名等於主席就一概抑制。
                role = "member"
                fields["member"] = chair_name
                evidence = {"voice": voice_member, "role": "member",
                            "note": "主席本人質詢（內容判讀）"}
                fields["screen_note"] = "主席本人質詢（內容判讀）"
            elif (text and role == "member" and chair_name
                    and fields.get("member") == chair_name
                    and _looks_chair_interjection(text)):
                # 主席程序段／請官員回答被誤掛成委員：抑制，不切斷進行中委員回合
                role = "chair"
                evidence = {"voice": voice_member, "role": "chair",
                            "note": "主席程序段（內容判讀）"}
                fields["screen_note"] = ""
            elif text and role in ("member", "unknown"):
                member, note, ev = identity.resolve(
                    segment.start, voice_member, text)
                evidence = ev or {}
                fields["screen_note"] = note or ""
                if member:
                    fields["member"] = member
                role = classify_role(
                    fields.get("member"), roster,
                    is_chair_turn=False,
                    is_official_turn=bool(ev.get("respondent") and
                                          voice_member.startswith("官員")))
                # 無名冊（舊測試/尚未載入）沿用舊行為：未辨識仍可通報
                if role == "unknown" and roster is None and fields.get("member"):
                    role = "member"
                if role == "member" and _looks_official_reply(text):
                    role = "official"
                    resp = identity.respondent_at(segment.start)
                    fields["member"] = f"官員：{resp}".strip("：") if resp else "官員"
                if role == "member" and chair_name and (
                        fields.get("member") == chair_name) and is_chair_turn:
                    role = "chair"
            elif text and role == "chair":
                # 議事段：仍讀姓名條備詢者/交接語，但不把主席程序段變成委員卡
                _q, respondent = "", ""
                if screen_tracker is not None:
                    try:
                        _q, respondent = identity.respondent_at(segment.start), ""
                        _q, respondent, _c, _r = screen_tracker.pair_at(segment.start)
                    except Exception:
                        respondent = ""
                if respondent:
                    fields["screen_note"] = f"姓名條備詢者：{respondent}"
                evidence = {"voice": voice_member, "role": "chair"}
            elif text and role == "official":
                evidence = {"voice": voice_member, "role": "official"}
        # 短暫姓名條多格命中不可切斷進行中委員回合（以回合委員優先）。
        if (raw_role == "unknown" and active_turn is not None and text
                and evidence.get("strip_short_fill")
                and not call_boundary
                and (segment.start - active_turn.get("last_sec", segment.start))
                <= 90.0 and not _looks_procedural(text)):
            fields["member"] = active_turn.get("member") or fields.get("member")
            role = "member"
            evidence = dict(evidence or {})
            evidence.pop("strip_short_fill", None)
            evidence["role"] = "member"
            evidence["note"] = "回合續行沿用進行中委員（忽略短暫姓名條）"
            fields["screen_note"] = ""
        # 委員回合不因同一段／前段的官員回覆文字被 agency_report 降級：
        # 沒有聲紋分離時，委員質詢回合內常夾官員回應，仍應以委員角色通報。
        if role == "member" and text and match is not None \
                and match.level != "red":
            _rank = {"none": 0, "green": 1, "yellow": 2, "red": 3}
            raw_m = match_text(text, keywords, apply_agency=False)
            chosen_m = raw_m
            if previous_text and raw_m.level != "red":
                comb_m = match_text(previous_text + " " + text, keywords,
                                    apply_agency=False)
                if _rank.get(comb_m.level, 0) > _rank.get(raw_m.level, 0):
                    chosen_m = comb_m
            if _rank.get(chosen_m.level, 0) > _rank.get(match.level, 0):
                match = chosen_m
                match.source = "questioning"
                match.reason = (match.reason or "委員回合不因官員回覆降級")

        # 019 輪次雙觸發：主席唱名（含唱不好由 tracker 判 start）＋姓名條變化
        # （60 秒持續一致優先；未達 60 秒需邊界帶＋多格一致才切，避免雜訊）。
        speaker_event = getattr(speakers, "turn_event", None)
        speaker_end = speaker_event == "end"
        speaker_start = speaker_event == "start"
        strip_boundary = False
        if text and active_turn is not None and screen_tracker is not None:
            try:
                conf = ""
                if hasattr(screen_tracker, "confirmed_name"):
                    conf = screen_tracker.confirmed_name(segment.start) or ""
                smooth = ""
                if hasattr(screen_tracker, "member_at"):
                    smooth = screen_tracker.member_at(segment.start) or ""
                elif hasattr(screen_tracker, "pair_at"):
                    smooth = (screen_tracker.pair_at(segment.start)[0] or "")
                cur = conf or ""
                if cur and cur != active_turn.get("member"):
                    strip_boundary = True
                elif (smooth and smooth != active_turn.get("member")
                      and hasattr(screen_tracker, "boundary_near")
                      and screen_tracker.boundary_near(segment.start)):
                    count = 2
                    if hasattr(screen_tracker, "name_count"):
                        count = int(screen_tracker.name_count(
                            segment.start, smooth) or 0)
                    if count >= 2:
                        strip_boundary = True
            except Exception:
                pass
        if call_boundary:
            unresolved_call_pending = not bool(getattr(speakers, "member", ""))
        if (call_boundary or speaker_end or speaker_start or strip_boundary) \
                and active_turn is not None:
            flush_turn()
            turn_pending = []

        # 同一委員質詢回合中，ASR/唱名暫失身分（role=unknown）：
        # 短空窗沿用進行中委員；長未知段保留原文，無進行中回合時標待核對，
        # 有進行中回合則先沿用並記錄查核（後續換人由主席唱名／姓名條切輪）。
        if (role == "unknown" and active_turn is not None and text
                and not call_boundary and not speaker_end
                and not strip_boundary
                and (segment.start - active_turn.get("last_sec", segment.start))
                <= 90.0 and not _looks_procedural(text)):
            fields["member"] = (active_turn.get("member")
                                or fields.get("member"))
            role = "member"
            evidence = dict(evidence or {})
            evidence["role"] = "member"
            evidence["note"] = "回合續行沿用進行中委員"
        elif raw_unknown and long_unknown and role not in (
                "member", "official", "report"):
            role = "unknown"
            fields["member"] = "待核對（未辨識）"
            fields["screen_note"] = "【待核對】長時間未辨識段已保留"
            evidence = dict(evidence or {})
            evidence["long_unknown_retained"] = True
        fields["identity_evidence"] = evidence
        if not fields.get("screen_note"):
            fields["screen_note"] = ""
        if text and fields["screen_note"] and (
                "待核對" in fields["screen_note"]
                or "不一致" in fields["screen_note"]
                or "依截圖修正" in fields["screen_note"]
                or "IVOD" in fields["screen_note"]):
            print(f"[身分鎖定] {fields['screen_note']}（t={segment.start:.0f}s）",
                  file=__import__("sys").stderr)

        level = match.level if match else "none"
        suspect = bool(getattr(transcriber, "last_suspect", False))
        with timing.measure("persist_segment", start_sec=segment.start):
            segment_id = store.add_segment(
                session_id, segment.start, segment.end, text, level,
                source=match.source if match else "unknown",
                member=fields["member"] or None, suspect=suspect)
        stats["segments"] += 1
        if plenary is not None:
            # 院會／預算模式：跳過委員會質詢卡流程，交由 plenary/budget session 處理
            latest = (screen_tracker.latest()
                      if screen_tracker is not None
                      and hasattr(screen_tracker, "latest") else None)
            strip_confirmed = ""
            left_official = ""
            if latest is not None and hasattr(screen_tracker, "pair_at"):
                try:
                    _l, r_smooth, _lc, r_conf = screen_tracker.pair_at(segment.start)
                    strip_confirmed = r_conf or r_smooth or ""
                    left_official = getattr(latest, "left", "") or ""
                except Exception:
                    pass
            if left_official:
                try:
                    plenary.on_visual(segment.start, left_strip=left_official)
                except Exception:
                    pass
            try:
                plenary.feed_segment(
                    segment.start, segment.end, display or text,
                    voice_member=fields.get("member") or "",
                    strip_confirmed=strip_confirmed,
                    stage_text=("" if latest is None
                                else getattr(latest, "stage_text", "")),
                    subtitle_text=("" if latest is None
                                   else getattr(latest, "subtitle_text", "")))
            except Exception as exc:
                print(f"[plenary] feed 失敗：{exc!r}", file=__import__("sys").stderr)
            return
        if raw_unknown and role == "unknown":
            unknown_run_ids.append(segment_id)
            if long_unknown:
                if not unknown_run_marked:
                    store.mark_segments_member(unknown_run_ids,
                                               "待核對（未辨識）")
                    unknown_run_marked = True
                if pending_review_id is None:
                    pending_review_id = store.record_committee_turn(
                        session_id, "待核對（未辨識）", "unknown",
                        unknown_run_start, unknown_run_end,
                        reason="pending_review_unknown_retained",
                        evidence=__import__("json").dumps(
                            {"retained_segments": len(unknown_run_ids)},
                            ensure_ascii=False))
                else:
                    store.update_committee_turn(
                        pending_review_id, end=unknown_run_end,
                        reason="pending_review_unknown_retained")
        elif raw_unknown and long_unknown and not unknown_run_marked:
            # 進行中委員回合的長時間未知段：原文保留在該回合，另記查核。
            record_suppressed(unknown_run_start, fields.get("member") or "",
                              role, None, "pending_review_long_unknown_in_turn")
            unknown_run_marked = True
        m_now = fields.get("member") or ""
        thanked = getattr(speakers, "just_thanked", None)
        if thanked:
            speakers.just_thanked = None
            if unlabeled_ids:
                store.relabel_member(unlabeled_ids, thanked)
                unlabeled_ids.clear()
        stamp = format_timestamp(segment.start)
        if text:
            print(f"[{stamp}] {text}")
        else:
            print(f"[{stamp}] （語音段 {segment.duration:.1f}s，未轉錄）")

        # --- 一人一卡回合合併與角色抑制 ---------------------------------
        if role == "member" and text:
            if active_turn is not None and active_turn.get("member") != m_now:
                flush_turn()
                turn_pending = []
            if active_turn is None:
                tid = store.record_committee_turn(
                    session_id, m_now, role, segment.start, segment.end,
                    reason="in_progress",
                    evidence=__import__("json").dumps(
                        evidence, ensure_ascii=False))
                active_turn = {
                    "member": m_now, "role": role, "turn_id": tid,
                    "start_sec": segment.start, "last_sec": segment.end,
                    "texts": [], "member_texts": [], "keywords": [],
                    "divisions": [],
                    "level": "none", "source": "unknown", "reason": "",
                    "request": "", "deadline": "", "screen_note": "",
                    "alerted": False, "alert_segment_id": None,
                    "first_segment_id": segment_id,
                    "first_display": "", "evidence": evidence,
                }
            # 同一委員中間夾的未辨識/主席段：併回同一回合的文字脈絡
            for p in turn_pending:
                if p.get("display"):
                    active_turn["texts"].append((p["start"],
                                                 p["display"]))
            turn_pending = []
            active_turn["last_sec"] = segment.end
            _card_note = _screen_note_for_card(
                fields.get("screen_note"), evidence, fields.get("member"))
            if _card_note:
                active_turn["screen_note"] = _card_note
            if fields.get("request"):
                active_turn["request"] = fields["request"]
            if fields.get("deadline"):
                active_turn["deadline"] = fields["deadline"]
            if display:
                active_turn["texts"].append((segment.start, display))
                active_turn.setdefault("member_texts", []).append(
                    (segment.start, display))
            dual_ok = bool(match and match.is_alert
                           and has_dual_threshold(match, role))
            if dual_ok:
                merge_match_into_turn(active_turn, match, segment_id,
                                      segment.start, display)
            elif match and match.is_alert:
                record_suppressed(segment.start, m_now, role, match,
                                  "dual_threshold_fail")
        elif role == "official" and text:
            if active_turn is not None:
                active_turn["last_sec"] = segment.end
                active_turn["texts"].append((segment.start, display))
                _card_note = _screen_note_for_card(
                    fields.get("screen_note"), evidence, fields.get("member"))
                if _card_note:
                    active_turn["screen_note"] = _card_note
                if pending and pending.get("member") == active_turn.get("member") \
                        and is_official(text):
                    bullet = summarize(text, None, limit=70)
                    if bullet:
                        pending["lines"].append(bullet)
            elif match and match.is_alert:
                record_suppressed(segment.start, m_now, role, match,
                                  "role_official")
        else:
            # 主席／報告／程序／未辨識：不產質詢卡；記錄抑制理由
            if match and match.is_alert:
                record_suppressed(segment.start, m_now, role, match,
                                  f"role_{role}")
            if (active_turn is not None and role == "chair" and text
                    and re.search(r"接下來|(?:^|[。！？\n])\s*(?:謝謝|感謝)"
                                  r".{0,8}委員|發言完畢|休息|散會|"
                                  r"請.{0,10}發言|邀請.{0,10}委員", text)):
                flush_turn()
                turn_pending = []
            if (active_turn is not None and role == "unknown" and text
                    and (segment.start - active_turn.get("last_sec", segment.start))
                    <= 90.0 and not _looks_procedural(text)):
                # 同一委員質詢回合中 ASR 暫失身分：文字與命中續歸本回合
                active_turn["last_sec"] = segment.end
                if display:
                    active_turn["texts"].append((segment.start, display))
                    active_turn.setdefault("member_texts", []).append(
                        (segment.start, display))
                if (match and match.is_alert
                        and has_dual_threshold(match, "member")):
                    merge_match_into_turn(
                        active_turn, match, segment_id, segment.start, display)
            elif active_turn is not None and text:
                turn_pending.append({"start": segment.start,
                                     "display": display,
                                     "fields": dict(fields)})
            if thanked and active_turn is not None \
                    and active_turn.get("member") == thanked:
                flush_turn()
                turn_pending = []
        if m_now in ("委員（未辨識）", "", "主席") or role == "unknown":
            unlabeled_ids.append(segment_id)
            if len(unlabeled_ids) > 40:
                del unlabeled_ids[:-40]
        elif role == "member":
            unlabeled_ids.clear()

    if replay_segments is not None:
        for segment in _iter_replay_segments(replay_segments):
            if screen_tracker is not None:
                advance = getattr(screen_tracker, "advance_to", None)
                if callable(advance):
                    advance(segment.start)
            with timing.measure("segment_process", start_sec=segment.start):
                handle(segment)
            if (active_turn is not None and segment.end
                    > active_turn["last_sec"] + 90.0):
                flush_turn()
                turn_pending = []
    else:
        for chunk in chunks:
            if plenary is not None and screen_tracker is not None:
                latest = (screen_tracker.latest()
                          if hasattr(screen_tracker, "latest") else None)
                if latest is not None:
                    try:
                        plenary.on_visual(getattr(latest, "t", 0.0),
                                          stage_text=getattr(latest, "stage_text", ""),
                                          subtitle_text=getattr(latest, "subtitle_text", ""),
                                          left_strip=getattr(latest, "left", ""))
                    except Exception:
                        pass
            if plenary is not None:
                try:
                    plenary.heartbeat()
                except Exception:
                    pass
            if screen_tracker is not None:
                advance = getattr(screen_tracker, "advance_to", None)
                if callable(advance):
                    advance(elapsed + start_offset)
            elapsed += len(chunk) / SAMPLE_RATE
            for segment in segmenter.feed(chunk):
                segment.start += start_offset
                segment.end += start_offset
                with timing.measure("segment_process",
                                    start_sec=segment.start):
                    handle(segment)
            if (active_turn is not None
                    and elapsed + start_offset > active_turn["last_sec"] + 90.0):
                flush_turn()
                turn_pending = []
            if max_seconds and elapsed >= max_seconds:
                break
        for segment in segmenter.flush():
            segment.start += start_offset
            segment.end += start_offset
            with timing.measure("segment_process", start_sec=segment.start):
                handle(segment)
    flush_turn()
    flush_due_cards(10 ** 9, force=True)
    # 014：同委員多卡合併為一張（一人一卡；只併同 member，摘要僅由該卡要點組成）
    try:
        with timing.measure("merge_cards", detail="merge_same_member_alerts"):
            merged_cards = store.merge_same_member_alerts(session_id)
        stats["merged_cards"] = len(merged_cards or [])
    except Exception as exc:
        import sys as _sys
        print(f"[警告] 同人多卡合併失敗：{exc!r}", file=_sys.stderr)
    # 006/010：跨卡數字矛盾比對（方向相反＋同主題不同數字）
    try:
        from .residual_checks import (cross_card_annotations,
                                      detect_cross_card_contradictions)
        card_rows = store.conn.execute(
            "SELECT id, member, keywords, points, responders, summary"
            " FROM alerts WHERE session_id = ? ORDER BY start_sec",
            (session_id,)).fetchall()
        cards = [{"id": r[0], "case": "headline", "member": r[1],
                  "keywords": r[2], "points": r[3], "responders": r[4],
                  "summary": r[5]}
                 for r in card_rows]
        findings = detect_cross_card_contradictions(cards)
        for card_id, notes in cross_card_annotations(findings).items():
            store.set_alert_cross_card_flags(int(card_id), notes)
    except Exception as exc:
        import sys as _sys
        print(f"[警告] 跨卡矛盾比對失敗：{exc!r}", file=_sys.stderr)
    try:
        recon = store.reconcile_committee_turns(session_id)
        stats["turns"] = recon.get("turns", 0)
        stats["turns_reconciled"] = recon.get("reconciled", 0)
    except Exception as exc:
        import sys as _sys
        print(f"[警告] 輪次對帳失敗：{exc!r}", file=_sys.stderr)
    flush_followup(10 ** 9)
    if stats["segments"] == 0:
        raise RuntimeError(
            "未切出任何語音段（0 segments）：來源可能無聲、音量過低或"
            "抓取失敗。請確認來源與音量，或調低 --vad-threshold；"
            "這不是「會議沒人講話」的成功結果。")
    return stats


_PREFIX_RE = re.compile(r"^(?:\[(\d+(?:\.\d+)?)\]\s*|(\d+(?:\.\d+)?)\t)(.*)$")


def parse_text_line(line: str) -> tuple[float | None, str]:
    """Parse '[125] text' or '125<TAB>text'. Plain leading numbers
    (e.g. '116 年度…') are NOT timestamps."""
    m = _PREFIX_RE.match(line)
    if m:
        return float(m.group(1) or m.group(2)), m.group(3).strip()
    return None, line


def run_text_file(path: str, *, keywords: KeywordSet, store: Store,
                  session_id: int, source_url: str | None = None,
                  time_offset: float = 0.0,
                  notifier: ConsoleNotifier | None = None,
                  roster=None, latency_log: str | None = None,
                  official: str = "",
                  structured: bool = True, plenary=None) -> dict[str, int]:
    """Feed pre-transcribed text through matching/storage/alerts.

    Format: one segment per line, optional explicit timestamp prefix
    '[125] 數位產業署…' or '125<TAB>數位產業署…'. Lines without a
    prefix get sequential 10s timestamps.
    """
    notifier = notifier or ConsoleNotifier()
    deduper = AlertDeduper()
    tracker = SourceTracker()
    speakers = SpeakerTracker(roster)
    stats = {"segments": 0, "alerts": 0}
    auto_time = 0.0
    clock0 = time.time()
    pending: dict | None = None

    def flush_followup(now_sec: float) -> None:
        nonlocal pending
        if not pending or not pending["lines"]:
            pending = None
            return
        follow = FollowUp(pending["alert"], pending["lines"][:6],
                          pending["at"])
        fn = getattr(notifier, "notify_followup", None)
        if callable(fn):
            fn(follow)
        pending = None

    def is_official(text: str) -> bool:
        return bool(__import__("re").search(
            r"跟委員報告|報告委員|謝謝委員|委員指教|本署|本部|我們會|"
            r"我們已經|我們現在|我們的|我想|實際|大概|應該", text))
    previous_text = ""
    recent: list[str] = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        start, text = parse_text_line(line)
        if start is None:
            start = auto_time
        auto_time = start + 10.0
        match = match_with_context(previous_text, text, keywords,
                                   tracker=tracker)
        previous_text = text
        recent.append(text)
        del recent[:-3]
        fields = extract_fields(text, speakers)
        window = " ".join(recent)
        fields["request"] = extract_request(window)
        fields["deadline"] = extract_deadline(window)
        fields["summary"] = summarize(window, match.all_hits)
        segment_id = store.add_segment(session_id, start, start + 10.0,
                                       text, match.level,
                                       source=match.source,
                                       member=fields["member"] or None)
        stats["segments"] += 1
        print(f"[{format_timestamp(start)}] {text}")
        if plenary is not None:
            try:
                plenary.feed_segment(start, start + 10.0, text,
                                     voice_member=fields.get("member") or "")
            except Exception:
                pass
            continue
        if match.is_alert and deduper.should_alert(match, start):
            link = (youtube_timestamp_link(source_url, start + time_offset)
                    if source_url else None)
            alert_id = store.add_alert(session_id, segment_id, match.level,
                                       start, match.all_hits, match.divisions,
                                       text, link, source=match.source,
                                       reason=match.reason or None,
                                       member=fields["member"] or None,
                                       request=fields["request"] or None,
                                       deadline=fields["deadline"] or None,
                                       summary=fields.get("summary") or None)
            structured_out = _structured(
                window, match.all_hits, structured, roster=roster,
                questioner=fields.get("member") or "",
                primary_official=official)
            if structured_out:
                _correct_structure(structured_out, keywords.corrections)
                from .alert_format import guard_role_reversal
                guard_role_reversal(
                    structured_out, window,
                    officials=(getattr(roster, "officials", None)
                               if roster is not None else None),
                    roster=roster, questioner=fields.get("member") or "",
                    chair=(getattr(roster, "chair", "") if roster else ""),
                    primary_official=official,
                    focus_keywords=list(match.all_hits or []))
            alert_id_update = store.conn.execute(
                "UPDATE alerts SET points = ?, responders = ? WHERE id = ?",
                (__import__("json").dumps(
                    (structured_out or {}).get("points") or [],
                    ensure_ascii=False),
                 __import__("json").dumps(
                    (structured_out or {}).get("responders") or [],
                    ensure_ascii=False), alert_id))
            store.conn.commit()
            notify_alert(notifier,
                         Alert(level=match.level, start_sec=start, text=text,
                               keywords=match.all_hits,
                               divisions=match.divisions, youtube_link=link,
                               source=match.source, reason=match.reason,
                               member=fields["member"],
                               request=fields["request"],
                               deadline=fields["deadline"],
                               official=official,
                               summary=fields.get("summary", ""),
                               structured=structured_out),
                         alert_id)
            stats["alerts"] += 1
            if latency_log:
                now = time.time()
                latency = now - clock0 - start
                with open(latency_log, "a", encoding="utf-8") as fh:
                    fh.write(f"{now:.3f},{start:.2f},{latency:.2f},"
                             f"{match.level},{fields.get('member') or ''}\n")
    if stats["segments"] == 0:
        raise RuntimeError(f"文字檔沒有任何段落：{path}")
    return stats
