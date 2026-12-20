# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turns ASR results into the exact text to type, segment by segment, in order.

Segments are handled strictly first-in, first-out. Normally only one is in flight, but after a
cold start several finished segments can be waiting for the model (§10.3) while a new one is
already open; their results must still be stabilized, joined and typed in the order they were
spoken. Only the oldest unfinished segment (the "head") may commit text.

Pure logic, no Qt: shared by the tray app, --console and tools/simulate.py.
"""
from __future__ import annotations

import logging
import unicodedata
from collections import deque
from dataclasses import dataclass

from .joiner import TextJoiner
from .stabilizer import Stabilizer

log = logging.getLogger(__name__)

MIN_AVG_SPEECH_PROB = 0.6


def hallucination_reason(text: str, avg_prob: float, phrases: list[str], min_prob: float = MIN_AVG_SPEECH_PROB) -> str | None:
    """Why this result should be thrown away (SPEC §5.3), or None if it's fine.

    Whisper invents text on silence and noise ("you", "Thank you."). The phrase match is exact
    apart from case and surrounding whitespace.
    """
    stripped = text.strip()
    if not stripped:
        return "empty"
    if all(unicodedata.category(c).startswith(("P", "Z", "S")) for c in stripped):
        return "punctuation only"
    folded = stripped.casefold()
    if any(folded == p.strip().casefold() for p in phrases):
        return "filler phrase"
    if avg_prob < min_prob:
        return f"low speech probability ({avg_prob:.2f})"
    return None


@dataclass
class Update:
    type_text: str = ""        # exactly what to send to the focused window ("" = nothing)
    committed: str = ""        # everything typed this session (for the overlay)
    pending: str = ""          # the head segment's unstable tail (overlay only)
    dropped: str | None = None # why a final was thrown away, for the log


class TranscriptAssembler:
    def __init__(self, joiner: TextJoiner, phrases: list[str] | None = None, holdback_words: int = 0) -> None:
        self.joiner = joiner
        self.phrases = list(phrases or [])
        self._stab = Stabilizer(holdback_words=holdback_words)
        self._queue: deque[int] = deque()   # segment ids, oldest first
        self._pending = ""

    # -- session ----------------------------------------------------------------------------

    def start_session(self) -> None:
        self.joiner.start_session()
        self._stab.reset()
        self._queue.clear()
        self._pending = ""

    @property
    def committed(self) -> str:
        return self.joiner.text

    @property
    def pending(self) -> str:
        return self._pending

    @property
    def idle(self) -> bool:
        """No segment is open or waiting for its final pass."""
        return not self._queue

    @property
    def waiting(self) -> int:
        return len(self._queue)

    def prompt(self) -> str:
        return self.joiner.text[-200:].strip()

    # -- segment events ---------------------------------------------------------------------

    def segment_started(self, seg_id: int) -> None:
        self._queue.append(seg_id)
        if len(self._queue) == 1:
            self._become_head()

    def segment_discarded(self, seg_id: int) -> Update:
        """Too short to transcribe (a click or a breath): forget it."""
        self._remove(seg_id)
        return self._update()

    def final_dropped(self, seg_id: int) -> Update:
        """The ASR worker threw a queued final away (cold start over 30 s)."""
        self._remove(seg_id)
        return self._update()

    # -- ASR results ------------------------------------------------------------------------

    def partial(self, seg_id: int, text: str, avg_prob: float) -> Update | None:
        if not self._queue or self._queue[0] != seg_id:
            return None  # an older segment still owes its final; this one waits its turn
        reason = hallucination_reason(text, avg_prob, self.phrases)
        if reason:
            log.debug("partial ignored (%s): %r", reason, text)
            return None
        result = self._stab.partial(text)
        self._pending = result.pending
        return self._update(self.joiner.join(result.commit) if result.commit else "")

    def final(self, seg_id: int, text: str, avg_prob: float) -> Update:
        if seg_id not in self._queue:
            log.warning("final for unknown segment %d ignored", seg_id)
            return self._update()
        # Finals arrive in order (one ASR thread, FIFO); anything older was discarded already.
        while self._queue and self._queue[0] != seg_id:
            self._queue.popleft()
            self._become_head()
        reason = hallucination_reason(text, avg_prob, self.phrases)
        typed = ""
        if reason:
            log.info("final dropped (%s): %r", reason, text)
            self._stab.reset()
        else:
            result = self._stab.final(text)
            typed = self.joiner.join(result.commit) if result.commit else ""
        self._queue.popleft()
        self._pending = ""
        if self._queue:
            self._become_head()
        update = self._update(typed)
        update.dropped = reason
        return update

    # -- internals --------------------------------------------------------------------------

    def _become_head(self) -> None:
        self._stab.reset()
        self._pending = ""
        self.joiner.begin_segment()

    def _remove(self, seg_id: int) -> None:
        if seg_id not in self._queue:
            return
        was_head = self._queue[0] == seg_id
        self._queue.remove(seg_id)
        if was_head:
            self._pending = ""
            if self._queue:
                self._become_head()
            else:
                self._stab.reset()

    def _update(self, typed: str = "") -> Update:
        return Update(type_text=typed, committed=self.joiner.text, pending=self._pending)
