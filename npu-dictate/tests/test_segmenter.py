# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The segmenter with scripted speech probabilities: no audio, no model."""
from __future__ import annotations

import numpy as np
import pytest

from npu_dictate.vad import FRAME, FRAME_MS, Segmenter, SegmenterSettings, SegmentDiscarded, SegmentFinalized, SegmentStarted


def frames_for(ms: int) -> int:
    return -(-ms // FRAME_MS)


def feed(seg: Segmenter, probs: list[float]) -> list:
    events = []
    for i, p in enumerate(probs):
        frame = np.full(FRAME, i, dtype=np.float32)  # frame index as the sample value, to check slicing
        events.extend(seg.push(frame, p))
    return events


def kinds(events) -> list[str]:
    return [type(e).__name__ for e in events]


def test_needs_three_speech_frames_to_start():
    seg = Segmenter()
    assert feed(seg, [0.0] * 10 + [0.9, 0.9] + [0.0] * 5) == []
    events = feed(seg, [0.9, 0.9, 0.9])
    assert kinds(events) == ["SegmentStarted"]


def test_utterance_ends_after_silence_and_keeps_pre_roll_and_tail():
    s = SegmenterSettings()
    seg = Segmenter(s)
    silence_before = 20
    speech = frames_for(1000)
    probs = [0.0] * silence_before + [0.9] * speech + [0.0] * frames_for(s.silence_ms)
    events = feed(seg, probs)
    assert kinds(events) == ["SegmentStarted", "SegmentFinalized"]
    segment = events[1].segment
    pre = frames_for(s.pre_roll_ms)
    tail = s.tail_ms // FRAME_MS
    assert len(segment.audio) == (pre + speech + tail) * FRAME
    # The first kept frame is `pre` frames before the first speech frame.
    assert segment.audio[0] == silence_before - pre
    assert segment.speech_ms == speech * FRAME_MS
    assert segment.avg_prob == pytest.approx(0.9)
    assert not segment.forced


def test_brief_dips_inside_words_are_not_silence():
    """Hysteresis: probabilities between the two thresholds don't count towards the pause."""
    seg = Segmenter()
    probs = [0.9] * 5 + [0.42] * frames_for(1500) + [0.9] * 5
    events = feed(seg, probs)
    assert kinds(events) == ["SegmentStarted"]   # still open: no pause was ever seen


def test_short_blips_are_discarded():
    seg = Segmenter()
    events = feed(seg, [0.9] * 5 + [0.0] * frames_for(700))   # 160 ms < 250 ms
    assert kinds(events) == ["SegmentStarted", "SegmentDiscarded"]
    assert events[1].speech_ms == 5 * FRAME_MS


def test_soft_cap_cuts_at_the_next_short_pause():
    s = SegmenterSettings()
    seg = Segmenter(s)
    long_speech = frames_for(int(s.soft_cap_s * 1000)) + 3
    pause = frames_for(s.cut_silence_ms)
    events = feed(seg, [0.9] * long_speech + [0.0] * pause + [0.9] * 10)
    assert kinds(events) == ["SegmentStarted", "SegmentFinalized", "SegmentStarted"]
    assert events[1].segment.forced
    assert seg.open_id == events[2].id


def test_hard_cap_forces_the_cut():
    s = SegmenterSettings()
    seg = Segmenter(s)
    events = feed(seg, [0.9] * (frames_for(int(s.hard_cap_s * 1000)) + 5))
    assert kinds(events)[:3] == ["SegmentStarted", "SegmentFinalized", "SegmentStarted"]
    finalized = events[1].segment
    assert len(finalized.audio) / 16000 <= s.hard_cap_s + 0.05
    assert finalized.forced


def test_flush_finalizes_the_open_utterance():
    seg = Segmenter()
    feed(seg, [0.9] * frames_for(800))
    events = seg.flush()
    assert kinds(events) == ["SegmentFinalized"]
    assert seg.open_id is None


def test_reset_drops_everything():
    seg = Segmenter()
    feed(seg, [0.9] * 20)
    seg.reset()
    assert seg.open_id is None and seg.flush() == []


def test_open_audio_grows_with_the_segment():
    seg = Segmenter()
    feed(seg, [0.0] * 3 + [0.9] * 10)
    first = len(seg.open_audio())
    feed(seg, [0.9] * 5)
    assert len(seg.open_audio()) == first + 5 * FRAME


def test_ids_increase():
    seg = Segmenter()
    events = feed(seg, ([0.9] * 20 + [0.0] * frames_for(800)) * 3)
    started = [e.id for e in events if isinstance(e, SegmentStarted)]
    assert started == sorted(started) and len(set(started)) == 3
