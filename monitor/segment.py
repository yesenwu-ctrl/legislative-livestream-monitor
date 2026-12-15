"""Voice-activity segmentation.

Default: energy VAD (numpy only) with an adaptive threshold: the
configured threshold is a cap, and the effective threshold tracks a
rolling 20s window of frame RMS (p10 = noise floor, p90 = recent
speech level):

    adaptive = max(0.0025, p10 * 4)         # above the ambient floor
    cap      = min(threshold, max(0.0025, p90 * 0.5))  # below speech
    effective = min(cap, adaptive)

v5 fix (2026-12-15): before, the noise floor was only learned from
frames already judged non-speech. When the ambient floor itself is
above the 0.0025 absolute floor (e.g. 115/12/09 committee room: no
frame below 0.0025 for 5 minutes), every frame counted as speech,
noise_floor stayed None forever, the effective threshold was pinned
at 0.0025 and `--vad-threshold` had no effect — the whole meeting was
force-split every 15s (13.5s step) mid-sentence. The rolling p10/p90
estimate does not depend on ever seeing a silent frame.

Force-split segments keep 1.5s of overlap so a sentence cut at
max_seconds is not lost at the boundary; keyword matching additionally
uses the previous segment as context. Segment end_sec always matches
the samples actually returned (trailing silence trimmed). max_seconds
default 25s and silence_hold 0.8s (was 15s / 0.6s) per
EXCERPT-QUALITY-FEEDBACK-20261215.md.

Silero VAD remains an optional batch segmenter for files only.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

SAMPLE_RATE = 16000


@dataclass
class Segment:
    start: float
    end: float
    samples: np.ndarray

    @property
    def duration(self) -> float:
        return self.end - self.start


class EnergySegmenter:
    """Streaming energy VAD. Feed float32 PCM chunks, get Segments."""

    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        frame_seconds: float = 0.03,
        threshold: float = 0.02,        # RMS cap; adapts down/up per window
        silence_hold: float = 0.8,
        max_seconds: float = 25.0,
        min_seconds: float = 0.4,
        pre_roll: float = 0.3,
        overlap_seconds: float = 1.5,   # kept across force-splits
        noise_window_seconds: float = 20.0,
    ):
        self.sample_rate = sample_rate
        self.frame = int(sample_rate * frame_seconds)
        self.threshold = threshold
        self.silence_hold_frames = max(1, int(silence_hold / frame_seconds))
        self.max_frames = int(max_seconds / frame_seconds)
        self.min_seconds = min_seconds
        self.pre_roll_frames = int(pre_roll / frame_seconds)
        self.overlap_frames = int(overlap_seconds / frame_seconds)

        self._pending = np.empty(0, dtype=np.float32)
        self._frame_index = 0
        self._speech: list[np.ndarray] = []
        self._speech_start_frame: int | None = None
        self._pre_roll: list[np.ndarray] = []
        self._silence_frames = 0
        self._rms_window: deque[float] = deque(
            maxlen=max(1, int(noise_window_seconds / frame_seconds)))
        self._effective = min(self.threshold, 0.0025)
        self._recompute_every = 10          # frames (0.3s)
        self._noise_floor: float | None = None   # last p10 (debug/tests)

    def _recompute_threshold(self) -> None:
        if not self._rms_window:
            self._effective = min(self.threshold, 0.0025)
            return
        arr = np.fromiter(self._rms_window, dtype=np.float64,
                          count=len(self._rms_window))
        p10, p90 = np.percentile(arr, [10, 90])
        self._noise_floor = float(p10)
        adaptive = max(0.0025, p10 * 4.0)
        # Never let the threshold climb above half the recent speech level
        # (a quiet continuous speaker must not be judged "silence").
        upper = self.threshold
        if p90 > 0:
            upper = min(upper, max(0.0025, float(p90) * 0.5))
        self._effective = min(upper, adaptive)

    def _effective_threshold(self) -> float:
        return self._effective

    def _emit(self, end_frame: int) -> Segment | None:
        if self._speech_start_frame is None or not self._speech:
            return None
        samples = np.concatenate(self._speech)
        start_frame = self._speech_start_frame
        # Trim samples to exactly [start_frame, end_frame) so that
        # end-start == len(samples)/sample_rate (no 0.6s silence tail).
        keep = max(0, (end_frame - start_frame) * self.frame)
        samples = samples[:keep]
        start = start_frame * self.frame / self.sample_rate
        end = start + len(samples) / self.sample_rate
        self._speech = []
        self._speech_start_frame = None
        self._silence_frames = 0
        if end - start < self.min_seconds:
            return None
        return Segment(start=start, end=end, samples=samples)

    def feed(self, chunk: np.ndarray) -> list[Segment]:
        out: list[Segment] = []
        self._pending = np.concatenate([self._pending, chunk.astype(np.float32)])
        while len(self._pending) >= self.frame:
            frame = self._pending[: self.frame]
            self._pending = self._pending[self.frame:]
            rms = float(np.sqrt(np.mean(frame.astype(np.float64) ** 2))) if len(frame) else 0.0
            self._rms_window.append(rms)
            if self._frame_index % self._recompute_every == 0:
                self._recompute_threshold()
            is_speech = rms >= self._effective

            if self._speech_start_frame is None:
                if is_speech:
                    self._speech_start_frame = self._frame_index - len(self._pre_roll)
                    self._speech = list(self._pre_roll) + [frame]
                    self._pre_roll = []
                    self._silence_frames = 0
                else:
                    self._pre_roll.append(frame)
                    if len(self._pre_roll) > self.pre_roll_frames:
                        self._pre_roll.pop(0)
            else:
                self._speech.append(frame)
                self._silence_frames = 0 if is_speech else self._silence_frames + 1
                speech_frames = self._frame_index - self._speech_start_frame + 1
                if self._silence_frames >= self.silence_hold_frames:
                    seg = self._emit(self._frame_index - self._silence_frames + 1)
                    if seg:
                        out.append(seg)
                elif speech_frames >= self.max_frames:
                    tail = self._speech[-self.overlap_frames:] if self.overlap_frames else []
                    seg = self._emit(self._frame_index + 1)
                    if seg:
                        out.append(seg)
                    # Continue with overlap so boundary words survive.
                    self._speech_start_frame = self._frame_index + 1 - len(tail)
                    self._speech = list(tail)
                    self._silence_frames = 0
            self._frame_index += 1
        return out

    def flush(self) -> list[Segment]:
        seg = self._emit(self._frame_index)
        return [seg] if seg else []


def segment_audio(samples: np.ndarray, **kwargs) -> list[Segment]:
    seg = EnergySegmenter(**kwargs)
    return seg.feed(samples) + seg.flush()


def segment_audio_silero(samples: np.ndarray, sample_rate: int = SAMPLE_RATE,
                         max_seconds: float = 15.0, min_seconds: float = 0.4,
                         overlap_seconds: float = 1.5) -> list[Segment]:
    """Optional Silero VAD batch segmentation (files only).

    Raises ImportError with a clear message when not installed.
    Segments shorter than min_seconds are dropped; force-splits
    keep overlap_seconds of audio.
    """
    try:
        import torch
        from silero_vad import get_speech_timestamps, load_silero_vad
    except ImportError as exc:
        raise ImportError(
            "Silero VAD not installed. Install with: pip install silero-vad "
            "(pulls in torch), or use the default --vad energy."
        ) from exc

    model = load_silero_vad()
    wav = torch.from_numpy(np.ascontiguousarray(samples, dtype=np.float32))
    stamps = get_speech_timestamps(wav, model, sampling_rate=sample_rate)
    out: list[Segment] = []
    overlap = int(overlap_seconds * sample_rate)
    for ts in stamps:
        start, end = ts["start"], ts["end"]
        while end - start > int(max_seconds * sample_rate):
            cut = start + int(max_seconds * sample_rate)
            if (cut - start) / sample_rate >= min_seconds:
                out.append(Segment(start / sample_rate, cut / sample_rate,
                                   samples[start:cut]))
            start = max(start, cut - overlap)
        if (end - start) / sample_rate >= min_seconds:
            out.append(Segment(start / sample_rate, end / sample_rate,
                               samples[start:end]))
    return out


def silero_available() -> bool:
    """torch + silero-vad 都在 → 串流 Silero VAD 可用（--vad auto 會選它）。"""
    import importlib.util
    return (importlib.util.find_spec("torch") is not None
            and importlib.util.find_spec("silero_vad") is not None)


class SileroStreamSegmenter:
    """串流 Silero VAD（神經網路；16k 取 512-sample frame = 32ms）。

    介面與 EnergySegmenter 相同：feed(chunk) -> [Segment]、flush()。
    社群共識第一防線「先防觸發」：靜音/咳嗽/碰撞由神經網路判定，
    靜音根本不進 Whisper 解碼器，模型沒東西可腦補。
    hysteresis：prob >= threshold 開始、prob >= neg_threshold 持續；
    連續 min_silence_seconds 低於 neg_threshold 才收段；
    max_seconds 強制切分並保留 overlap_seconds。
    """

    def __init__(self, sample_rate: int = SAMPLE_RATE, threshold: float = 0.5,
                 neg_threshold: float | None = None,
                 min_silence_seconds: float = 0.5,
                 max_seconds: float = 25.0, min_seconds: float = 0.4,
                 pre_roll: float = 0.25, overlap_seconds: float = 1.5,
                 frame_size: int = 512, prob_fn=None):
        self.sample_rate = sample_rate
        self.frame = frame_size
        self.frame_seconds = frame_size / sample_rate      # 0.032s
        self.threshold = threshold
        self.neg_threshold = (max(0.01, threshold - 0.15)
                              if neg_threshold is None else neg_threshold)
        self.max_frames = max(1, int(max_seconds / self.frame_seconds))
        self.silence_frames_needed = max(
            1, int(min_silence_seconds / self.frame_seconds))
        self.min_seconds = min_seconds
        self.pre_roll_frames = int(pre_roll / self.frame_seconds)
        self.overlap_frames = int(overlap_seconds / self.frame_seconds)

        self._pending = np.empty(0, dtype=np.float32)
        self._frame_index = 0
        self._speech: list[np.ndarray] = []
        self._speech_start_frame: int | None = None
        self._pre_roll: list[np.ndarray] = []
        self._silence_frames = 0
        self._prob_fn = prob_fn           # 測試可注入
        self._model = None
        self._torch = None

    def _prob(self, frame: np.ndarray) -> float:
        if self._prob_fn is not None:
            return float(self._prob_fn(frame))
        if self._torch is None:
            import torch
            self._torch = torch
        if self._model is None:
            from silero_vad import load_silero_vad
            self._model = load_silero_vad()
        t = self._torch.from_numpy(
            np.ascontiguousarray(frame, dtype=np.float32)).unsqueeze(0)
        with self._torch.no_grad():
            return float(self._model(t, self.sample_rate).item())

    def _emit(self, end_frame: int) -> Segment | None:
        if self._speech_start_frame is None or not self._speech:
            return None
        samples = np.concatenate(self._speech)
        start_frame = self._speech_start_frame
        keep = max(0, (end_frame - start_frame) * self.frame)
        samples = samples[:keep]
        start = start_frame * self.frame / self.sample_rate
        end = start + len(samples) / self.sample_rate
        self._speech = []
        self._speech_start_frame = None
        self._silence_frames = 0
        if end - start < self.min_seconds:
            return None
        return Segment(start=start, end=end, samples=samples)

    def feed(self, chunk: np.ndarray) -> list[Segment]:
        out: list[Segment] = []
        self._pending = np.concatenate(
            [self._pending, np.asarray(chunk, dtype=np.float32)])
        while len(self._pending) >= self.frame:
            frame = self._pending[: self.frame].copy()
            self._pending = self._pending[self.frame:]
            prob = self._prob(frame)
            if self._speech_start_frame is None:
                is_speech = prob >= self.threshold
            else:
                is_speech = prob >= self.neg_threshold
            if self._speech_start_frame is None:
                if is_speech:
                    self._speech_start_frame = (self._frame_index
                                                - len(self._pre_roll))
                    self._speech = list(self._pre_roll) + [frame]
                    self._pre_roll = []
                    self._silence_frames = 0
                else:
                    self._pre_roll.append(frame)
                    if len(self._pre_roll) > self.pre_roll_frames:
                        self._pre_roll.pop(0)
            else:
                self._speech.append(frame)
                self._silence_frames = (0 if is_speech
                                        else self._silence_frames + 1)
                speech_frames = self._frame_index - self._speech_start_frame + 1
                if self._silence_frames >= self.silence_frames_needed:
                    seg = self._emit(self._frame_index - self._silence_frames + 1)
                    if seg:
                        out.append(seg)
                elif speech_frames >= self.max_frames:
                    tail = (self._speech[-self.overlap_frames:]
                            if self.overlap_frames else [])
                    seg = self._emit(self._frame_index + 1)
                    if seg:
                        out.append(seg)
                    self._speech_start_frame = self._frame_index + 1 - len(tail)
                    self._speech = list(tail)
                    self._silence_frames = 0
            self._frame_index += 1
        return out

    def flush(self) -> list[Segment]:
        seg = self._emit(self._frame_index)
        return [seg] if seg else []
