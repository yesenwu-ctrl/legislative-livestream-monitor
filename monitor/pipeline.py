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
                       match_with_context, normalize)
from .notify import (Alert, ConsoleNotifier, FollowUp, format_timestamp,
                     youtube_timestamp_link)
from .segment import SAMPLE_RATE, EnergySegmenter, Segment, segment_audio_silero
from .storage import Store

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


def _structured(window: str, hits, enabled: bool = True) -> dict | None:
    """即時線定版卡片：Ollama 結構化摘錄，失敗退規則式（標 fallback）。
    MONITOR_STRUCTURED=0 或 enabled=False 可關閉（測試/無 Ollama 環境）。"""
    import os
    if not enabled or os.environ.get("MONITOR_STRUCTURED") == "0":
        return None
    try:
        from .alert_format import structure
        return structure(window, list(hits or []), timeout=60)
    except Exception as exc:
        import sys
        print(f"[警告] 定版卡片產生失敗，退規則式摘錄：{exc!r}", file=sys.stderr)
        from .extract import excerpt
        return {"points": [excerpt(window, list(hits or []))],
                "responders": [], "fallback": True, "source": "rule"}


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
    ffmpeg = _require("ffmpeg", "Install with: brew install ffmpeg")
    if ".m3u8" in url:
        # 直連 HLS（IVOD 直播主來源）：不經 yt-dlp
        args = [ffmpeg, "-v", "error", "-i", url, "-vn", "-ac", "1",
                "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"]
        proc = subprocess.Popen(args, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL)
        try:
            yield from _read_pcm(proc, f"ffmpeg 讀取 HLS {url}")
        finally:
            _close_proc(proc)
        return
    yt_dlp = _require("yt-dlp", "Install with: pip install yt-dlp (or brew install yt-dlp)")
    # No -q: yt-dlp errors must be visible, not silently swallowed.
    downloader = subprocess.Popen(
        [yt_dlp, "--no-warnings", "--no-progress", "-f", "bestaudio/best",
         "-o", "-", url],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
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
    def fx(t):
        return apply_corrections(t or "", corrections)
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
    plenary=None,
) -> dict[str, int]:
    notifier = notifier or ConsoleNotifier()
    deduper = AlertDeduper()
    tracker = SourceTracker()
    speakers = SpeakerTracker(roster)
    if vad == "silero":
        from .segment import SileroStreamSegmenter
        segmenter = SileroStreamSegmenter(max_seconds=25.0)
    else:
        segmenter = EnergySegmenter(threshold=vad_threshold)
    stats = {"segments": 0, "alerts": 0}
    elapsed = 0.0
    previous_text = ""
    recent: list[str] = []          # 近 3 段：抽要求/期限的上下文窗
    recent_display: list[str] = []  # 近 3 段（顯示層：校正＋標點）給 LLM 上下文
    unlabeled_ids: list[int] = []   # 尚未辨識委員的段（主席致謝時回填）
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

    def handle(segment: Segment) -> None:
        nonlocal previous_text, pending
        if pending and segment.start > pending["deadline"]:
            flush_followup(segment.start)
        text = transcriber.transcribe(segment) if transcriber else ""
        match = (match_with_context(previous_text, text, keywords,
                                    tracker=tracker) if text else None)
        # 顯示層：先套校正表（書發部→數發部、生根計畫→深耕計畫…），
        # 提醒段落再加標點（LLM）；原文（segments）維持原樣
        display = apply_corrections(text, keywords.corrections) if text else text
        if text and match and match.is_alert and punctuate:
            from .smoothing import punctuate as _punctuate
            display = _punctuate(display)
        if text:
            previous_text = text
        if text:
            recent.append(text)
            del recent[:-3]
            recent_display.append(display)
            del recent_display[:-3]
        if text:
            fields = extract_fields(text, speakers)
            # v11 fix: 摘要/要求/期限只取本段（≥20 字），短段才帶前一段；
            # 舊版固定近 3 段 → 摘要會沿用上一位委員的話。
            window = display if len(display) >= 20 else " ".join(recent[-2:])
            fields["request"] = extract_request(window)
            fields["deadline"] = extract_deadline(window)
            fields["summary"] = summarize(window, match.all_hits
                                          if match else None)
            unit_flags = flag_uncertain_units(display)
            if unit_flags:
                fields["summary"] = (
                    (fields.get("summary") or "") +
                    f"【數字單位待核對：{'、'.join(unit_flags)}】").strip()
                import sys as _sys
                print(f"[數字護欄] 單位待核對：{'、'.join(unit_flags)}",
                      file=_sys.stderr)
        else:
            fields = {"member": speakers.member, "request": "",
                      "deadline": "", "summary": ""}
        # 影像截圖輔助辨識：畫面名牌與唱名仲裁（衝突連續截圖取證，
        # 1 分鐘持續一致依截圖修正，否則標待核對）
        fields["screen_note"] = ""
        if screen_tracker is not None and plenary is not None:
            # 院會模式：左右方向相反（左備詢者、右委員），不可套委員會
            # 的 arbitrate_at（會把左條官員當成委員）。身分交由 plenary
            # IdentityLock 處理；這裡只做答詢交接語偵測。
            from .screen_tracker import detect_handover
            handover = detect_handover(
                text, getattr(roster, "officials", None))
            if handover:
                fields["screen_note"] = f"答詢交接：{handover}"
        elif screen_tracker is not None:
            from .screen_tracker import detect_handover
            try:
                member, note = screen_tracker.arbitrate_at(
                    segment.start, fields.get("member") or "", text)
            except TypeError:
                member, note = screen_tracker.arbitrate_at(
                    segment.start, fields.get("member") or "")
            fields["member"] = member
            fields["screen_note"] = note
            if "待核對" in note or "依截圖修正" in note:
                print(f"[畫面辨識] {note}（t={segment.start:.0f}s）",
                      file=__import__("sys").stderr)
            handover = detect_handover(
                text, getattr(roster, "officials", None))
            if handover:
                fields["screen_note"] = (
                    fields["screen_note"] +
                    f" 答詢交接：{handover}").strip()
        if (pending and text and is_official(text)
                and (fields.get("member") or "") == pending.get("member", "")):
            from .extract import summarize as _sum
            ftxt = text
            if punctuate:
                from .smoothing import punctuate as _punctuate
                ftxt = _punctuate(text)
            bullet = _sum(ftxt, None, limit=70)
            if bullet:
                pending["lines"].append(bullet)
        level = match.level if match else "none"
        suspect = bool(getattr(transcriber, "last_suspect", False))
        segment_id = store.add_segment(
            session_id, segment.start, segment.end, text, level,
            source=match.source if match else "unknown",
            member=fields["member"] or None, suspect=suspect)
        m_now = fields.get("member") or ""
        if m_now in ("委員（未辨識）", "主席", ""):
            unlabeled_ids.append(segment_id)
            if len(unlabeled_ids) > 40:
                del unlabeled_ids[:-40]
        else:
            unlabeled_ids.clear()
        thanked = getattr(speakers, "just_thanked", None)
        if thanked:
            speakers.just_thanked = None
            if unlabeled_ids:
                store.relabel_member(unlabeled_ids, thanked)
                unlabeled_ids.clear()
        stats["segments"] += 1
        stamp = format_timestamp(segment.start)
        if text:
            print(f"[{stamp}] {text}")
        else:
            print(f"[{stamp}] （語音段 {segment.duration:.1f}s，未轉錄）")
        if plenary is not None:
            latest = (screen_tracker.latest()
                      if screen_tracker is not None
                      and hasattr(screen_tracker, "latest") else None)
            strip_confirmed = ""
            left_official = ""
            if latest is not None:
                l_smooth, r_smooth, l_conf, r_conf = (
                    screen_tracker.pair_at(segment.start)
                    if hasattr(screen_tracker, "pair_at") else ("", "", "", ""))
                # 院會：右條=委員（60 秒持續一致才鎖定），左條=備詢者
                strip_confirmed = r_conf or (r_smooth if not hasattr(
                    screen_tracker, "pair_at") else "")
                left_official = l_conf or l_smooth or ""
                if left_official:
                    plenary.on_visual(segment.start,
                                      left_strip=left_official)
            plenary.feed_segment(
                segment.start, segment.end, display or text,
                voice_member=fields.get("member") or "",
                strip_confirmed=strip_confirmed,
                stage_text=("" if latest is None
                            else getattr(latest, "stage_text", "")),
                subtitle_text=("" if latest is None
                               else getattr(latest, "subtitle_text", "")))
        if plenary is None and match and match.is_alert and deduper.should_alert(match, segment.start):
            link = (youtube_timestamp_link(source_url,
                                           segment.start + time_offset)
                    if source_url else None)
            alert_id = store.add_alert(session_id, segment_id, match.level,
                                       segment.start, match.all_hits,
                                       match.divisions, display, link,
                                       source=match.source,
                                       reason=match.reason or None,
                                       member=fields["member"] or None,
                                       request=fields["request"] or None,
                                       deadline=fields["deadline"] or None,
                                       summary=((fields.get("summary") or "") + (" " + fields["screen_note"] if fields.get("screen_note") else "")).strip() or None)
            context = " ".join(recent_display[-3:]) or display
            structured_out = _structured(
                mask_uncertain_units(context), match.all_hits, structured)
            if structured_out:
                _correct_structure(structured_out, keywords.corrections)
            if structured_out and roster is not None:
                from .alert_format import filter_responders
                filter_responders(structured_out,
                                  getattr(roster, "officials", []))
            if structured_out:
                import sys as _sys
                print(f"[LLM] 提醒 #{alert_id} [{stamp}] 摘錄來源："
                      f"{structured_out.get('source', 'unknown')}",
                      file=_sys.stderr)
            notify_alert(notifier,
                         Alert(level=match.level, start_sec=segment.start,
                               text=display, keywords=match.all_hits,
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
            if followup_seconds > 0:
                pending = {"alert": Alert(
                    level=match.level, start_sec=segment.start, text=display,
                    keywords=match.all_hits, divisions=match.divisions,
                    youtube_link=link, source=match.source,
                    reason=match.reason, official=official,
                    member=fields["member"]), "deadline":
                    segment.start + followup_seconds, "lines": [],
                    "member": fields.get("member") or "",
                    "at": segment.start + followup_seconds}
            if latency_log:
                now = time.time()
                latency = now - clock0 - segment.start
                with open(latency_log, "a", encoding="utf-8") as fh:
                    fh.write(f"{now:.3f},{segment.start:.2f},{latency:.2f},"
                             f"{match.level},{fields.get('member') or ''}\n")

    for chunk in chunks:
        # 先依目前媒體時間抽影格（第一塊 elapsed=0 → 抽開頭一格），
        # 讓每個語音段開始時已有對應時間的姓名條訊號
        if screen_tracker is not None:
            advance = getattr(screen_tracker, "advance_to", None)
            if callable(advance):
                advance(elapsed)
            if plenary is not None:
                latest = (screen_tracker.latest()
                          if hasattr(screen_tracker, "latest") else None)
                if latest is not None:
                    plenary.on_visual(
                        getattr(latest, "t", elapsed),
                        stage_text=getattr(latest, "stage_text", ""),
                        subtitle_text=getattr(latest, "subtitle_text", ""),
                        left_strip=getattr(latest, "left", ""))
        if plenary is not None:
            plenary.heartbeat()
        elapsed += len(chunk) / SAMPLE_RATE
        for segment in segmenter.feed(chunk):
            handle(segment)
        if max_seconds and elapsed >= max_seconds:
            break
    for segment in segmenter.flush():
        handle(segment)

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
                  official: str = "", plenary=None) -> dict[str, int]:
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
            plenary.feed_segment(start, start + 10.0, text,
                                 voice_member=fields.get("member") or "")
        if plenary is None and match.is_alert and deduper.should_alert(match, start):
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
                               structured=_structured(window, match.all_hits)),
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
