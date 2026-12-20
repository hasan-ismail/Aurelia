# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Silero VAD (ONNX, CPU) and the segmenter that turns speech probabilities into utterances.

The segmenter is pure logic over (frame, probability) pairs, so it is unit-tested with made-up
probabilities and no model at all (tests/test_segmenter.py).
"""
from __future__ import annotations

import itertools
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
FRAME = 512                      # 32 ms at 16 kHz, the size Silero is trained on
FRAME_MS = FRAME * 1000 // SAMPLE_RATE
_CONTEXT = 64                    # Silero v5/v6 expects 64 samples of the previous frame in front

DEFAULT_MODEL = Path(__file__).with_name("assets") / "silero_vad.onnx"


class SileroVad:
    """Speech probability for each 512-sample frame. Stateful: call reset() between sessions."""

    def __init__(self, model_path: Path = DEFAULT_MODEL) -> None:
        import onnxruntime as ort  # imported here: only the dictation path needs it

        if not model_path.is_file():
            raise FileNotFoundError(f"Silero VAD model not found at {model_path}. Run tools\\setup.ps1.")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1   # a 2 MB model: threads cost more than they save
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        self._session = ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])
        self._sr = np.array(SAMPLE_RATE, dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(_CONTEXT, dtype=np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        if frame.shape != (FRAME,):
            raise ValueError(f"expected {FRAME} samples, got {frame.shape}")
        x = np.concatenate([self._context, frame.astype(np.float32, copy=False)])[np.newaxis, :]
        out, self._state = self._session.run(None, {"input": x, "state": self._state, "sr": self._sr})
        self._context = frame[-_CONTEXT:].astype(np.float32, copy=True)
        return float(out[0][0])


# -- segmenter --------------------------------------------------------------------------------

@dataclass
class Segment:
    id: int
    audio: np.ndarray       # float32, 16 kHz mono
    speech_ms: int          # frames at or above the threshold, in ms
    avg_prob: float         # mean probability from the first to the last speech frame
    forced: bool = False    # cut by the 25/28 s cap rather than by a pause


@dataclass
class SegmentStarted:
    id: int


@dataclass
class SegmentFinalized:
    segment: Segment


@dataclass
class SegmentDiscarded:
    id: int
    speech_ms: int


SegmentEvent = SegmentStarted | SegmentFinalized | SegmentDiscarded


@dataclass
class SegmenterSettings:
    silence_ms: int = 700           # a pause this long ends the utterance
    threshold: float = 0.5          # speech
    neg_threshold: float = 0.35     # silence (hysteresis: brief dips inside words don't count)
    start_frames: int = 3           # consecutive speech frames needed to start
    pre_roll_ms: int = 300          # audio kept from before the start, so the first word isn't clipped
    tail_ms: int = 300              # trailing silence kept at the end (Whisper likes a little room)
    soft_cap_s: float = 25.0        # from here, cut at the next pause of cut_silence_ms
    hard_cap_s: float = 28.0        # Whisper sees 30 s at most: force the cut here
    cut_silence_ms: int = 150
    min_speech_ms: int = 250        # shorter "utterances" are clicks and breaths


class Segmenter:
    """Feeds on (frame, probability); emits started / finalized / discarded events."""

    def __init__(self, settings: SegmenterSettings | None = None) -> None:
        self.settings = settings or SegmenterSettings()
        self._ids = itertools.count(1)
        self._reset_all()

    # -- public ------------------------------------------------------------------------------

    @property
    def open_id(self) -> int | None:
        return self._seg_id if self._active else None

    def open_audio(self) -> np.ndarray | None:
        """The open segment so far (a copy), for partial passes."""
        if not self._active:
            return None
        return np.concatenate(self._frames) if self._frames else np.zeros(0, np.float32)

    def open_avg_prob(self) -> float:
        return float(np.mean(self._probs[self._first_speech:self._last_speech + 1])) if self._speech_frames else 0.0

    def open_samples(self) -> int:
        return len(self._frames) * FRAME if self._active else 0

    def push(self, frame: np.ndarray, prob: float) -> list[SegmentEvent]:
        s = self.settings
        events: list[SegmentEvent] = []
        is_speech = prob >= s.threshold
        is_silence = prob < s.neg_threshold

        if not self._active:
            self._pre_roll.append((frame, prob))
            self._run = self._run + 1 if is_speech else 0
            if self._run >= s.start_frames:
                self._open(list(self._pre_roll))
                self._pre_roll.clear()
                self._run = 0
                events.append(SegmentStarted(self._seg_id))
            return events

        self._append(frame, prob, is_speech)
        self._silence_run = self._silence_run + 1 if is_silence else 0
        silence_ms = self._silence_run * FRAME_MS
        seconds = len(self._frames) * FRAME / SAMPLE_RATE

        if silence_ms >= s.silence_ms:
            events.extend(self._finalize(forced=False))
        elif seconds >= s.hard_cap_s:
            events.extend(self._cut(forced=True))
        elif seconds >= s.soft_cap_s and silence_ms >= s.cut_silence_ms:
            events.extend(self._cut(forced=True))
        return events

    def flush(self) -> list[SegmentEvent]:
        """End of the session: finalize whatever is open (it still has to pass min_speech_ms)."""
        events = self._finalize(forced=False) if self._active else []
        self._reset_all()
        return events

    def reset(self) -> None:
        """Drop everything, including the pre-roll (cancel)."""
        self._reset_all()

    # -- internals ---------------------------------------------------------------------------

    def _reset_all(self) -> None:
        s = self.settings
        pre_roll_frames = -(-s.pre_roll_ms // FRAME_MS)  # ceil: at least pre_roll_ms before the start
        self._pre_roll: deque[tuple[np.ndarray, float]] = deque(maxlen=pre_roll_frames + s.start_frames)
        self._run = 0
        self._active = False
        self._seg_id = 0
        self._frames: list[np.ndarray] = []
        self._probs: list[float] = []
        self._speech_frames = 0
        self._first_speech = 0
        self._last_speech = 0
        self._silence_run = 0

    def _open(self, initial: list[tuple[np.ndarray, float]], new_id: bool = True) -> None:
        self._active = True
        if new_id:
            self._seg_id = next(self._ids)
        self._frames, self._probs = [], []
        self._speech_frames = 0
        self._first_speech = self._last_speech = 0
        self._silence_run = 0
        for f, p in initial:
            self._append(f, p, p >= self.settings.threshold)

    def _append(self, frame: np.ndarray, prob: float, is_speech: bool) -> None:
        self._frames.append(frame)
        self._probs.append(prob)
        if is_speech:
            if self._speech_frames == 0:
                self._first_speech = len(self._probs) - 1
            self._last_speech = len(self._probs) - 1
            self._speech_frames += 1

    def _finalize(self, forced: bool) -> list[SegmentEvent]:
        """Close the open segment at its last speech frame (+ tail)."""
        s = self.settings
        seg_id = self._seg_id
        speech_ms = self._speech_frames * FRAME_MS
        if self._speech_frames == 0 or speech_ms < s.min_speech_ms:
            self._active = False
            self._frames, self._probs = [], []
            self._speech_frames = 0
            return [SegmentDiscarded(seg_id, speech_ms)]
        keep = min(len(self._frames), self._last_speech + 1 + s.tail_ms // FRAME_MS)
        audio = np.concatenate(self._frames[:keep]).astype(np.float32, copy=False)
        avg = self.open_avg_prob()
        self._active = False
        self._frames, self._probs = [], []
        self._speech_frames = 0
        return [SegmentFinalized(Segment(seg_id, audio, speech_ms, avg, forced))]

    def _cut(self, forced: bool) -> list[SegmentEvent]:
        """Long-utterance cap: end this segment right here and keep listening in a new one.

        Unlike a pause, the speaker is probably mid-flow, so the next segment starts immediately
        (no start_frames wait), and keeps everything after the cut.
        """
        s = self.settings
        seg_id = self._seg_id
        speech_ms = self._speech_frames * FRAME_MS
        events: list[SegmentEvent]
        if speech_ms < s.min_speech_ms:
            events = [SegmentDiscarded(seg_id, speech_ms)]
        else:
            audio = np.concatenate(self._frames).astype(np.float32, copy=False)
            events = [SegmentFinalized(Segment(seg_id, audio, speech_ms, self.open_avg_prob(), forced))]
        self._open([], new_id=True)
        events.append(SegmentStarted(self._seg_id))
        return events
