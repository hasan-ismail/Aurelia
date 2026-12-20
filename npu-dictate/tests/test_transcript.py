# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Segment ordering, the hallucination guard, and the cold-start backlog."""
from __future__ import annotations

from npu_dictate.joiner import TextJoiner
from npu_dictate.transcript import TranscriptAssembler, hallucination_reason

PHRASES = ["Thank you.", "Thanks for watching!", "you", "."]


def make(holdback: int = 0) -> TranscriptAssembler:
    a = TranscriptAssembler(TextJoiner(leading_space=False), PHRASES, holdback)
    a.start_session()
    return a


def test_guard():
    assert hallucination_reason("", 0.9, PHRASES) == "empty"
    assert hallucination_reason(" ... ", 0.9, PHRASES) == "punctuation only"
    assert hallucination_reason(" You ", 0.9, PHRASES) == "filler phrase"
    assert hallucination_reason("Thank you.", 0.9, PHRASES) == "filler phrase"
    assert hallucination_reason("Thank you for coming.", 0.9, PHRASES) is None
    assert hallucination_reason("Hello there.", 0.4, PHRASES).startswith("low speech")


def test_live_segment_commits_then_final_types_the_rest():
    a = make()
    a.segment_started(1)
    assert a.partial(1, "Hello there", 0.9).type_text == ""
    assert a.partial(1, "Hello there my", 0.9).type_text == "Hello there"
    up = a.final(1, "Hello there, my friend.", 0.9)
    assert a.committed == "Hello there my friend." or a.committed.startswith("Hello there")
    assert up.type_text.strip().endswith("friend.")
    assert a.idle


def test_cold_start_backlog_is_typed_in_spoken_order():
    """Segments finished during a model load arrive later, in order, while a new one is open."""
    a = make()
    a.segment_started(1)
    a.segment_started(2)
    a.segment_started(3)                      # still being spoken
    assert a.partial(3, "third one", 0.9) is None   # not the head: waits its turn
    t1 = a.final(1, "First sentence.", 0.9).type_text
    t2 = a.final(2, "Second sentence.", 0.9).type_text
    assert t1 == "First sentence."
    assert t2 == " Second sentence."
    assert a.waiting == 1
    a.partial(3, "Third one is", 0.9)
    assert a.final(3, "Third one is here.", 0.9).type_text.strip() == "Third one is here."
    assert a.committed == "First sentence. Second sentence. Third one is here."


def test_dropped_hallucination_types_nothing_and_moves_on():
    a = make()
    a.segment_started(1)
    up = a.final(1, "you", 0.9)
    assert up.type_text == "" and up.dropped == "filler phrase"
    a.segment_started(2)
    assert a.final(2, "Real words.", 0.9).type_text == "Real words."


def test_low_probability_partials_never_commit():
    a = make()
    a.segment_started(1)
    assert a.partial(1, "Thank you.", 0.9) is None
    assert a.partial(1, "noise words", 0.3) is None
    assert a.partial(1, "noise words", 0.3) is None
    assert a.committed == ""


def test_discarded_head_hands_over_to_the_next_segment():
    a = make()
    a.segment_started(1)
    a.segment_started(2)
    a.segment_discarded(1)
    assert a.final(2, "Kept.", 0.9).type_text == "Kept."


def test_final_dropped_by_the_worker():
    a = make()
    a.segment_started(1)
    a.segment_started(2)
    a.final_dropped(1)
    assert a.final(2, "Later words.", 0.9).type_text == "Later words."


def test_holdback_keeps_the_newest_word_back():
    a = make(holdback=1)
    a.segment_started(1)
    a.partial(1, "When I pause for a second.", 0.9)
    up = a.partial(1, "When I pause for a second.", 0.9)
    assert "second" not in up.type_text           # the trailing period can't sneak in mid-sentence
    up = a.partial(1, "When I pause for a second, the", 0.9)
    assert up.type_text.endswith("second,")


def test_prompt_is_the_recent_committed_text():
    a = make()
    a.segment_started(1)
    a.final(1, "word " * 80, 0.9)
    assert len(a.prompt()) <= 200
