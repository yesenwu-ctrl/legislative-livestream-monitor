"""YouTube 國會頻道姓名條輔助辨識（v14 影像新模式）。

來源分工（2026-12-16 使用者裁決）：音源以 IVOD 為主，影像用
YouTube 輔助。左右直式姓名條是國會頻道 overlay（左：立法委員
姓名、右：備詢者職稱＋姓名），IVOD 版沒有此訊號。

作法：
- 固定相對座標裁切左右姓名條，每 3 秒 OCR 一格（即抽即丟，
  只留訊號流）；名冊模糊比對＋多格投票。
- 衝突仲裁沿用連續截圖取證：60 秒持續一致（≥16 格、≥90%、
  首末間隔 ≥54 秒）依截圖，否則標【待核對】。
- 牆鐘對齊：同格 OCR 底部牆鐘時間戳對齊 IVOD 音源；IVOD
  牆鐘每 10 分鐘重校漂移；輪次交界 ±30 秒保護帶內不做逐段
  歸屬修正；牆鐘漏讀 >2 分鐘降級為整輪佐證並明示。
- 整輪鎖定質詢者/備詢者一對名字，段落歸屬二選一（交接語＋
  內容判讀）；判不出的疑難段才逐幀嘴型仲裁（介面先行，
  本機 Apple Vision/MediaPipe 實測後接，mock 可測）。
- 平行執行不擋 ASR（背景執行緒取樣）；降級一律 stderr 明示，
  不靜默失敗。OCR 引擎：姓名條（直式堆疊字）用 tesseract
  chi_tra_vert --psm 5（實測 11/18 真實影格：chi_tra 橫式模式
  0/18、直式 psm6 0/18、直式 psm5 才正確讀出「林俊憲(民)」
  「數發部長 林宜敬」；Apple Vision 對直式中文全回空，不採用）；
  牆鐘（水平日期時間）用 tesseract eng --psm 7（chi_tra 讀不出）。
  單格仍不可靠，須靠名冊模糊比對＋多格投票。
"""
from __future__ import annotations

import difflib
import re
import shutil
import sys
import tempfile
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .screen_tracker import (CONFIRM_MIN_RATIO, CONFIRM_MIN_READS,
                             CONFIRM_MIN_SPAN, CONFIRM_WINDOW, arbitrate,
                             detect_handover)

LEFT_STRIP = (0.030, 0.18, 0.145, 0.78)
RIGHT_STRIP = (0.875, 0.21, 0.985, 0.80)
WALL_CLOCK_BOX = (0.42, 0.90, 0.85, 1.00)
BOUNDARY_GUARD = 30.0
WALL_RECALIBRATE = 600.0
WALL_DEGRADE_AFTER = 120.0

_TITLES = ("立法委員", "委員", "數發部長", "部長", "副部長", "次長",
           "署長", "副署長", "司長", "副司長", "局長", "副局長",
           "主任", "主席")


def clean_strip_text(text: str) -> str:
    s = re.sub(r"[（(][^）)]*[）)]", "", text or "")
    for title in _TITLES:
        s = s.replace(title, "")
    return re.sub(r"[^一-鿿]", "", s)


def fuzzy_match_name(text: str, names: list[str],
                     threshold: float = 0.5) -> str:
    cand = clean_strip_text(text)
    if not cand or not names:
        return ""
    best, best_score = "", 0.0
    for name in names:
        if cand == name:
            return name
        score = difflib.SequenceMatcher(None, cand, name).ratio()
        # 直式 OCR 常把「立法委員」與括號殘字黏在姓名後（洪孟槽國色相）：
        # 以姓名長度±1 的滑動窗比對，取最佳相似度。
        if len(cand) > len(name):
            L = len(name)
            for i in range(0, len(cand) - L + 1):
                w = cand[i:i + L]
                score = max(score,
                            difflib.SequenceMatcher(None, w, name).ratio())
        hits = len(set(cand) & set(name))
        if hits:
            score = max(score, hits / max(len(name), min(len(cand), len(name) + 1)) * 0.9)
        if score > best_score:
            best, best_score = name, score
    return best if best_score >= threshold else ""


_WALL_RE = re.compile(
    r"(\d{1,2})[-/](\d{1,2})[-/](\d{2,3})\s+"
    r"(\d{1,2}):(\d{2})(?::(\d{2}))?")


def parse_wall_clock(text: str) -> float | None:
    m = _WALL_RE.search(text or "")
    if not m:
        m2 = re.search(r"(\d{1,2}):(\d{2}):(\d{2})", text or "")
        if not m2:
            return None
        h, mi, s = (int(x) for x in m2.groups())
    else:
        h, mi = int(m.group(4)), int(m.group(5))
        s = int(m.group(6) or 0)
    if h > 23 or mi > 59 or s > 59:
        return None
    return h * 3600 + mi * 60 + s


@dataclass
class StripSignal:
    t: float
    left: str = ""
    right: str = ""
    wall: float | None = None
    raw_left: str = ""
    raw_right: str = ""
    # 院會模式：左上階段標籤、下方同步聽打字幕（委員會預設不讀）
    stage_text: str = ""
    subtitle_text: str = ""


def _confirmed(signals, side, t):
    reads = [(s.t, getattr(s, side)) for s in signals
             if getattr(s, side) and t - CONFIRM_WINDOW < s.t <= t]
    if len(reads) < CONFIRM_MIN_READS:
        return ""
    if reads[-1][0] - reads[0][0] < CONFIRM_MIN_SPAN:
        return ""
    name, count = Counter(n for _, n in reads).most_common(1)[0]
    if count / len(reads) < CONFIRM_MIN_RATIO:
        return ""
    return name


def _smoothed(signals, side, t):
    recent = [getattr(s, side) for s in signals
              if getattr(s, side) and s.t <= t][-5:]
    if not recent:
        return ""
    return Counter(recent).most_common(1)[0][0]


@dataclass
class WallAligner:
    samples: list = field(default_factory=list)
    last_wall_t: float = -1e18
    _last_calibrate: float = -1e18
    offset: float = 0.0
    calibrated: bool = False

    def add(self, yt_t, yt_wall, ivod_t, ivod_wall):
        if yt_wall is None or ivod_wall is None:
            return
        self.samples.append((yt_t, ivod_t - (yt_t + ivod_wall - yt_wall)))
        self.last_wall_t = yt_t
        if yt_t - self._last_calibrate >= WALL_RECALIBRATE or not self.calibrated:
            recent = sorted(o for _, o in self.samples[-20:])
            self.offset = recent[len(recent) // 2]
            self._last_calibrate = yt_t
            self.calibrated = True

    def degraded(self, yt_t):
        return (not self.calibrated
                or yt_t - self.last_wall_t > WALL_DEGRADE_AFTER)

    def to_ivod(self, yt_t):
        return yt_t + self.offset

    def to_yt(self, ivod_t):
        return ivod_t - self.offset


_QUESTION_CUES = ("請問", "是否", "要求", "希望", "能不能", "可不可以",
                  "為什麼", "怎麼", "多少", "什麼時候", "請部長", "請署長")
_ANSWER_CUES = ("謝謝委員", "跟委員報告", "向委員說明", "我們會",
                "本部", "本署", "目前我們", "已經", "未來會")


def choose_speaker(text, questioner, respondent, officials=None,
                   mouth_fn=None):
    handover = detect_handover(text, officials)
    if handover:
        return (respondent or handover), f"交接語答詢：{handover}"
    q = sum(c in (text or "") for c in _QUESTION_CUES)
    a = sum(c in (text or "") for c in _ANSWER_CUES)
    if q > a and questioner:
        return questioner, "內容判讀：質詢語氣"
    if a > q and respondent:
        return respondent, "內容判讀：答詢語氣"
    if mouth_fn is not None:
        side = mouth_fn()
        if side == "left" and questioner:
            return questioner, "逐幀嘴型仲裁：左側（質詢者）嘴動"
        if side == "right" and respondent:
            return respondent, "逐幀嘴型仲裁：右側（備詢者）嘴動"
    return "", "【待核對】段落歸屬判不出（質詢/答詢二選一無證據）"


def mouth_arbitrate(left_mouth, right_mouth, audio, margin=0.15):
    def corr(mouth):
        n = min(len(mouth), len(audio))
        if n < 5:
            return 0.0
        dm = list(mouth[:n])
        da = list(audio[:n])
        mm, ma = sum(dm) / len(dm), sum(da) / len(da)
        num = sum((x - mm) * (y - ma) for x, y in zip(dm, da))
        den = (sum((x - mm) ** 2 for x in dm)
               * sum((y - ma) ** 2 for y in da)) ** 0.5
        return num / den if den else 0.0

    cl, cr = corr(left_mouth), corr(right_mouth)
    if cl - cr >= margin:
        return "left"
    if cr - cl >= margin:
        return "right"
    return ""


def ocr_strip_frame(frame_path, legislators, officials, *,
                    left_box=None, right_box=None, left_names=None,
                    right_names=None, stage_box=None, subtitle_box=None,
                    left_title_map=None):
    """OCR 一格拉姓名條（+院會階段的左上標籤／下方字幕）。

    預設 committee 行為不變：左=委員(legislators)、右=備詢者(officials)。
    院會模式由 NameStripTracker 傳入 left_box/right_box 與
    left_names/right_names（左=備詢者名冊、右=委員名冊）。
    """
    from PIL import Image
    from .screen_id import _ocr
    try:
        frame = Image.open(frame_path)
    except OSError:
        return StripSignal(t=0.0)
    w, h = frame.size
    left_box = left_box or LEFT_STRIP
    right_box = right_box or RIGHT_STRIP
    left_names = legislators if left_names is None else left_names
    right_names = officials if right_names is None else right_names

    def crop_text(box, lang="chi_tra_vert", psm=5, scale=2):
        x0, y0, x1, y1 = box
        crop = frame.crop((int(w * x0), int(h * y0),
                           int(w * x1), int(h * y1)))
        crop = crop.resize((int(crop.width * scale), int(crop.height * scale)))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "strip.png"
            crop.save(p)
            return _ocr(p, lang, psm=psm)

    plenary_strip = stage_box is not None
    strip_scale = 4 if plenary_strip else 2
    raw_left = crop_text(left_box, scale=strip_scale)
    raw_right = crop_text(right_box, scale=strip_scale)
    if plenary_strip:
        left_name = fuzzy_match_name(raw_left, left_names)
        right_name = fuzzy_match_name(raw_right, right_names)
        # 低解析度（640x360 VOD）OCR 對放大倍率敏感：主倍率未命中時補讀 3x
        if not left_name:
            alt = crop_text(left_box, scale=3)
            if alt:
                raw_left = raw_left + "\n" + alt
                left_name = fuzzy_match_name(alt, left_names)
        if not left_name and left_title_map:
            joined = re.sub(r"\s+", "", raw_left)
            for title_key in sorted(left_title_map, key=len, reverse=True):
                if title_key and title_key in joined:
                    left_name = left_title_map[title_key]
                    break
        if not right_name:
            alt = crop_text(right_box, scale=3)
            if alt:
                raw_right = raw_right + "\n" + alt
                right_name = fuzzy_match_name(alt, right_names)
    else:
        left_name = fuzzy_match_name(raw_left, left_names)
        right_name = fuzzy_match_name(raw_right, right_names)
    # 牆鐘是水平數字（11-18-115 10:04:16），chi_tra 讀不出，用 eng
    wall_text = crop_text(WALL_CLOCK_BOX, lang="eng", psm=7)
    stage_text = ""
    subtitle_text = ""
    if stage_box is not None:
        stage_text = crop_text(stage_box, lang="chi_tra", psm=7,
                               scale=2).replace("\n", " ")
    if subtitle_box is not None:
        x0, y0, x1, y1 = subtitle_box
        mid = (x0 + x1) / 2
        left_sub = crop_text((x0, y0, mid, y1), lang="chi_tra", psm=6,
                             scale=2).replace("\n", " ")
        right_sub = crop_text((mid, y0, x1, y1), lang="chi_tra", psm=6,
                              scale=2).replace("\n", " ")
        subtitle_text = (left_sub + " " + right_sub).strip()
        # 大字橫幅（例：院會 休息／休息至下午2時30分）補進階段文字
        banner_box = (max(0.0, x0 - 0.12), min(0.95, y0 + 0.02),
                      min(1.0, x1 + 0.16), min(1.0, y1 - 0.06))
        banner = crop_text(banner_box, lang="chi_tra", psm=6,
                           scale=2).replace("\n", " ")
        if any(k in banner for k in ("休息", "臨別", "討論", "質詢", "表決")):
            stage_text = (stage_text + " " + banner).strip()
    return StripSignal(
        t=0.0,
        left=left_name,
        right=right_name,
        wall=parse_wall_clock(wall_text),
        raw_left=raw_left, raw_right=raw_right,
        stage_text=stage_text, subtitle_text=subtitle_text)


class NameStripTracker:
    def __init__(self, video="", legislators=None, officials=None,
                 interval=3.0, sample_fn=None, enabled=True,
                 audio_wall_start=None, screen_offset=None,
                 layout="committee", crops=None, stage_ocr=False,
                 stage_box=None, subtitle_box=None, live=False,
                 left_title_map=None):
        self.video = video
        self.legislators = legislators or []
        self.officials = officials or []
        # 院會模式：左右相反（左備詢者、右委員），可加讀階段標籤與字幕
        self.layout = layout
        self.live = live
        self.left_box = ((crops or {}).get("left") if layout == "plenary"
                         else None) or LEFT_STRIP
        self.right_box = ((crops or {}).get("right") if layout == "plenary"
                          else None) or RIGHT_STRIP
        self.stage_box = stage_box if stage_ocr else None
        self.subtitle_box = subtitle_box if stage_ocr else None
        self.left_title_map = left_title_map or {}
        self.interval = max(0.5, float(interval))
        self.signals = []
        self.aligner = WallAligner()
        # 牆鐘校準來源（三者可任選其一；都沒給＝沿用外部 aligner.add）：
        # - audio_wall_start：音訊 t=0 的牆鐘秒數（IVOD 音源＋YT 影像），
        #   由任一份影格牆鐘自動求 offset（每 10 分鐘用中位數重校）
        # - screen_offset：影像時間 = 音訊時間 + screen_offset（同來源為 0）
        # - 外部直接呼叫 aligner.add(...)
        self._audio_wall_start = (None if audio_wall_start is None
                                  else float(audio_wall_start))
        self._known_offset = (None if screen_offset is None
                              else -float(screen_offset))
        if self._known_offset is not None:
            # 已知偏移：一開始就依正確影像時間取樣（牆鐘仍會續期／重校）
            self.aligner.offset = self._known_offset
            self.aligner.calibrated = True
        self._last_sample = -1e18
        self.enabled = enabled
        self.disabled_reason = ""
        self._thread = None
        self._stop = threading.Event()
        if sample_fn is not None:
            self._sample_fn = sample_fn
        else:
            self._sample_fn = self._default_sample
            if enabled:
                missing = [t for t in ("ffmpeg", "tesseract")
                           if not shutil.which(t)]
                if missing:
                    self.enabled = False
                    self.disabled_reason = (
                        "缺少 " + "/".join(missing) +
                        "（本機安裝：brew install tesseract tesseract-lang；"
                        "Apple Vision 優先）")
        if not self.enabled and self.disabled_reason:
            print(f"[姓名條辨識] 已停用：{self.disabled_reason}",
                  file=sys.stderr)

    def _default_sample(self, t):
        from .screen_id import grab_frame
        with tempfile.TemporaryDirectory() as tmp:
            # 用 PNG 無損：JPEG q3 會讓左側姓名條 OCR 命中從 15/34 掉到 4/34
            frame = Path(tmp) / "frame.png"
            if self.live:
                from .screen_id import _ffmpeg
                import subprocess
                cmd = [_ffmpeg(), "-v", "error", "-rw_timeout", "6000000",
                       "-i", self.video,
                       "-frames:v", "1", "-q:v", "2", str(frame), "-y"]
                try:
                    subprocess.run(cmd, capture_output=True, timeout=12)
                except Exception:
                    pass
                ok = frame.exists() and frame.stat().st_size > 2000
                if ok:
                    try:
                        import shutil as _sh, json as _json, time as _time
                        tmp = Path("/tmp/monitor_latest_frame.tmp.jpg")
                        _sh.copyfile(frame, tmp)
                        tmp.replace("/tmp/monitor_latest_frame.jpg")
                        Path("/tmp/monitor_latest_frame.json").write_text(
                            _json.dumps({"wall": _time.time(), "t": t}),
                            encoding="utf-8")
                    except Exception:
                        pass
            else:
                ok = grab_frame(self.video, t, frame)
            if not ok:
                return StripSignal(t=t)
            if self.layout == "plenary":
                sig = ocr_strip_frame(
                    frame, [], [],
                    left_box=self.left_box, right_box=self.right_box,
                    left_names=self.officials, right_names=self.legislators,
                    stage_box=self.stage_box, subtitle_box=self.subtitle_box,
                    left_title_map=self.left_title_map)
            else:
                sig = ocr_strip_frame(frame, self.legislators, self.officials,
                                      left_box=self.left_box,
                                      right_box=self.right_box)
            sig.t = t
            return sig

    def sample(self, t):
        if not self.enabled:
            return None
        if t - self._last_sample < self.interval:
            return self.signals[-1] if self.signals else None
        self._last_sample = t
        try:
            raw = self._sample_fn(t)
        except Exception as exc:
            print(f"[姓名條辨識] t={t:.0f}s 辨識失敗，跳過：{exc!r}",
                  file=sys.stderr)
            raw = StripSignal(t=t)
        if isinstance(raw, dict):
            sig = StripSignal(t=t, **raw)
        elif isinstance(raw, (tuple, list)):
            sig = StripSignal(t=t, left=raw[0] if len(raw) > 0 else "",
                              right=raw[1] if len(raw) > 1 else "",
                              wall=raw[2] if len(raw) > 2 else None)
        else:
            sig = raw
            sig.t = t
        self.signals.append(sig)
        if sig.wall is not None:
            self._feed_wall(sig)
        return sig

    def _feed_wall(self, sig):
        """每格牆鐘讀值餵給 WallAligner：首次校準、續期（last_wall_t）、
        每 10 分鐘重校 offset。"""
        if self._audio_wall_start is not None:
            # 音訊 t=0 牆鐘固定；任一份影格牆鐘都能解出影像→音訊偏移
            self.aligner.add(sig.t, sig.wall, 0.0, self._audio_wall_start)
        elif self._known_offset is not None:
            # 已知 screen_offset：用一致的 (t, wall) 樣本維持校準與續期
            self.aligner.add(sig.t, sig.wall,
                             sig.t + self._known_offset, sig.wall)

    def _ensure_calibrated(self):
        """audio_wall_start 模式：先抽一格讀影像牆鐘，立即求出偏移。"""
        if (self.aligner.calibrated or self._audio_wall_start is None
                or not self.enabled):
            return
        try:
            raw = self._sample_fn(0.0)
        except Exception:
            return
        if isinstance(raw, dict):
            wall = raw.get("wall")
        elif isinstance(raw, (tuple, list)):
            wall = raw[2] if len(raw) > 2 else None
        else:
            wall = getattr(raw, "wall", None)
        if wall is not None:
            self.aligner.add(0.0, wall, 0.0, self._audio_wall_start)

    def advance_to(self, t):
        """依媒體時間（音訊座標）補抽到 t 的姓名條訊號。

        VOD 主迴圈每收一個 chunk 呼叫一次；內部以 interval 節流，
        讓「60 秒 ≥16 格持續一致」門檻在正式流程也能達成。
        """
        if not self.enabled:
            return
        self._ensure_calibrated()
        self.sample(self.aligner.to_yt(t))

    def start_background(self, start_t=0.0):
        if not self.enabled or self._thread is not None:
            return
        t0 = time.monotonic()

        def run():
            while not self._stop.is_set():
                self.sample(start_t + (time.monotonic() - t0))
                self._stop.wait(self.interval)

        self._thread = threading.Thread(target=run, daemon=True,
                                        name="name-strip")
        self._thread.start()

    def stop_background(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def latest(self):
        return self.signals[-1] if self.signals else None

    def pair_at(self, t):
        return (_smoothed(self.signals, "left", t),
                _smoothed(self.signals, "right", t),
                _confirmed(self.signals, "left", t),
                _confirmed(self.signals, "right", t))

    def boundary_near(self, t):
        changes = []
        prev = ""
        for s in self.signals:
            if s.left and prev and s.left != prev:
                changes.append(s.t)
            if s.left:
                prev = s.left
        return any(abs(t - c) <= BOUNDARY_GUARD for c in changes)

    def arbitrate_at(self, t, voice_member, text=""):
        self._ensure_calibrated()
        yt_t = self.aligner.to_yt(t)
        self.sample(yt_t)
        questioner, respondent, conf_q, _conf_r = self.pair_at(yt_t)
        notes = []
        if respondent:
            notes.append(f"姓名條備詢者：{respondent}")
        if self.aligner.degraded(yt_t) and self.signals:
            member, note = arbitrate(voice_member, questioner, "")
            notes.append("牆鐘未對齊，姓名條僅作整輪佐證")
            return member, "；".join(x for x in [note, *notes] if x)
        if self.boundary_near(yt_t):
            notes.append("輪次交界保護帶，不做逐段歸屬修正")
            return voice_member, "；".join(notes)
        member, note = arbitrate(voice_member, questioner, conf_q)
        return member, "；".join(x for x in [note, *notes] if x)
