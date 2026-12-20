# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""LocalAgreement-2: decide which words of a live Whisper hypothesis are safe to type.

Whisper re-transcribes the whole growing utterance every few hundred milliseconds, and the end of each
hypothesis keeps changing while the speaker talks. Typed text can never be taken back (no backspacing,
ever), so a word is committed only once two consecutive hypotheses agree on it. Committed words are
frozen: when a later hypothesis revises them, it is lined up against the committed prefix and only
the words after that point are considered.

Pure logic: no audio, no Qt, no Win32, standard library only.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

__all__ = ["Stabilizer", "StabilizerUpdate", "loose_key", "split_words"]

# Stripped from word ends on top of Unicode punctuation (categories P*): stray symbols Whisper
# sometimes leaves on a word. "…" is already Po; it is listed so the intent is explicit.
_EXTRA_STRIP = frozenset("…`´^~*")

# How many more hypothesis words than committed words the alignment may consume: room for a few
# words Whisper inserts into the already-committed part, without scanning the whole hypothesis.
_ALIGN_SLACK = 3


def _is_edge_char(ch: str) -> bool:
    return ch in _EXTRA_STRIP or unicodedata.category(ch).startswith("P")


def split_words(text: str) -> list[str]:
    """Split on whitespace; punctuation stays attached to its word, as Whisper wrote it."""
    return text.split()


def loose_key(word: str) -> str:
    """Comparison key: casefolded, with punctuation at both ends stripped.

    Whisper flips case and trailing punctuation between passes ("hello," then "Hello"); that must not
    count as disagreement. A word that is only punctuation keeps its raw text, so "." and "?" still
    differ. Curly apostrophes are folded to straight ones because Whisper uses both.
    """
    start, end = 0, len(word)
    while start < end and _is_edge_char(word[start]):
        start += 1
    while end > start and _is_edge_char(word[end - 1]):
        end -= 1
    if start == end:
        return word
    return word[start:end].casefold().replace("\u2019", "'")


def _common_prefix_len(a: list[str], b: list[str]) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _leading_count(keys: list[str], key: str) -> int:
    n = 0
    while n < len(keys) and keys[n] == key:
        n += 1
    return n


def _align(committed: list[str], hyp: list[str]) -> int:
    """Return k: how many leading words of `hyp` correspond to the committed prefix (both are keys).

    Edit distance (unit cost insert/delete/substitute) between `committed` and every prefix hyp[:k]
    with k <= len(committed) + _ALIGN_SLACK. Candidates are ranked by: smallest distance, then an
    optimal alignment that ends by matching the last committed word to hyp[k-1] (the boundary is
    pinned to real agreement, which stops a committed word from being typed twice), then k closest
    to len(committed), then the larger k (when unsure, skipping a word beats repeating one).
    """
    n = len(committed)
    if n == 0:
        return 0
    if hyp[:n] == committed:  # the common case: Whisper kept the committed words verbatim
        return n
    w = min(len(hyp), n + _ALIGN_SLACK)
    above = list(range(w + 1))  # row i-1 of the DP; row 0 is "committed[:0] vs hyp[:j]" = j
    row = above
    for i in range(1, n + 1):
        above = row
        ci = committed[i - 1]
        row = [i] + [0] * w
        for j in range(1, w + 1):
            row[j] = min(
                above[j] + 1,                                # committed word missing from hyp
                row[j - 1] + 1,                              # hyp word inserted
                above[j - 1] + (ci != hyp[j - 1]),           # match or substitution
            )
    last = committed[-1]

    def rank(k: int) -> tuple[int, bool, int, int]:
        tail_matched = k > 0 and hyp[k - 1] == last and above[k - 1] == row[k]
        return (row[k], not tail_matched, abs(k - n), -k)

    return min(range(w + 1), key=rank)


@dataclass(frozen=True)
class StabilizerUpdate:
    """Result of one hypothesis: what to type now and what to show as still-changing."""

    commit: str    # newly committed words, joined by single spaces; "" if none
    pending: str   # words after the (whole) committed prefix in the newest hypothesis; "" if none
    final: bool    # True for the result of final()


class Stabilizer:
    """LocalAgreement-2 over one VAD segment at a time.

    `holdback_words` keeps the last N words of each partial hypothesis uncommitted even when two
    passes agree, trading latency for fewer wrong words (Whisper's last word is the least stable).
    final() ignores it.
    """

    def __init__(self, holdback_words: int = 0) -> None:
        if holdback_words < 0:
            raise ValueError("holdback_words must be >= 0")
        self._holdback = holdback_words
        self._committed: list[str] = []
        self._committed_keys: list[str] = []
        # Keys of the previous partial's words after the committed prefix; None until a partial
        # has been seen in this segment (one hypothesis alone never commits anything).
        self._prev_tail: list[str] | None = None

    def reset(self) -> None:
        """Forget the current segment: committed prefix and previous hypothesis."""
        self._committed = []
        self._committed_keys = []
        self._prev_tail = None

    @property
    def committed_words(self) -> list[str]:
        """Words committed so far in the current segment (a copy)."""
        return list(self._committed)

    def partial(self, hypothesis: str) -> StabilizerUpdate:
        """Feed an interim hypothesis; commit what it shares with the previous one."""
        tail, tail_keys = self._tail(hypothesis)
        n_commit = 0
        if self._prev_tail is not None:
            agreed = _common_prefix_len(self._prev_tail, tail_keys)
            n_commit = max(0, min(agreed, len(tail) - self._holdback))
        new_words = tail[:n_commit]
        self._committed.extend(new_words)
        self._committed_keys.extend(tail_keys[:n_commit])
        # The committed words came from this very hypothesis, so its remaining words are exactly
        # its tail relative to the new committed prefix: no need to re-align it next time.
        self._prev_tail = tail_keys[n_commit:]
        return StabilizerUpdate(" ".join(new_words), " ".join(tail[n_commit:]), False)

    def final(self, hypothesis: str) -> StabilizerUpdate:
        """Commit everything after the committed prefix, then start a new segment."""
        tail, _ = self._tail(hypothesis)
        update = StabilizerUpdate(" ".join(tail), "", True)
        self.reset()
        return update

    def _tail(self, hypothesis: str) -> tuple[list[str], list[str]]:
        """Words of `hypothesis` after its alignment to the committed prefix, and their keys."""
        words = split_words(hypothesis)
        keys = [loose_key(w) for w in words]
        k = _align(self._committed_keys, keys)
        k += self._spurious_repeats(keys[k:])
        return words[k:], keys[k:]

    def _spurious_repeats(self, tail_keys: list[str]) -> int:
        """How many leading copies of the last committed word to skip as a Whisper repeat.

        Whisper sometimes stutters the boundary word ("home now now please") in one pass. If the
        previous hypothesis already reached past the committed prefix without that copy, the copy
        is a glitch, and typing it would read as a duplicate. If the previous hypothesis ended at
        the prefix, the copy may be new speech ("he had" ... "had enough") and is kept.
        """
        if not self._committed_keys or not self._prev_tail:
            return 0
        last = self._committed_keys[-1]
        return max(0, _leading_count(tail_keys, last) - _leading_count(self._prev_tail, last))
