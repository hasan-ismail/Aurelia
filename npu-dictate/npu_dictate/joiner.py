# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turn committed words into the exact characters to type.

The typer cannot see the document and can never take a character back, so spacing and the
mid-sentence capital fix are decided here, once, from what this session has already typed.

Pure logic: no audio, no Qt, no Win32, standard library only.
"""

from __future__ import annotations

import re
import unicodedata

from .stabilizer import loose_key

__all__ = ["TextJoiner"]

# No space before a word starting with one of these.
_CLOSING = frozenset(",.!?;:)]}%\u201d\u2019\u00bb\u2026")       # ” ’ » …
# No space after text ending with one of these.
_OPENING = frozenset("([{\u201c\u2018\u00ab")                    # “ ‘ «
# Text ending with these (possibly followed by _TRAILING_CLOSERS) ends a sentence.
_SENTENCE_END = frozenset(".!?\u2026")
_TRAILING_CLOSERS = "\"')]}\u201d\u2019\u00bb"

# "I" and its contractions are capitalized everywhere; compared case-sensitively.
_I_WORDS = frozenset({"I", "I'm", "I'll", "I've", "I'd", "I\u2019m", "I\u2019ll", "I\u2019ve", "I\u2019d"})

# Words kept capitalized even at the start of a segment mid-sentence. Deliberately short: weekdays,
# months, "God" and a few languages. "May" is left out because the modal verb is at least as likely
# at the start of a segment as the month.
_PROPER_NOUNS = frozenset({
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "june", "july", "august",
    "september", "october", "november", "december",
    "god", "english", "french", "german", "spanish",
})

# A token is a newline on its own or a run of non-whitespace; other whitespace only separates.
_TOKEN_RE = re.compile(r"\n|[^\s]+")


def _strip_trailing_punct(word: str) -> str:
    end = len(word)
    while end > 0 and unicodedata.category(word[end - 1]).startswith("P"):
        end -= 1
    return word[:end]


def _is_i_word(word: str) -> bool:
    return _strip_trailing_punct(word) in _I_WORDS


def _is_title_case(word: str) -> bool:
    """First character an uppercase letter, every other letter lowercase.

    Acronyms ("NASA", "OK") and inner capitals ("iPhone", "McDonald") are therefore never Title-case,
    and neither is anything starting with a non-letter.
    """
    if not word or not (word[0].isalpha() and word[0].isupper()):
        return False
    return all(c.islower() for c in word[1:] if c.isalpha())


def _proper_key(word: str) -> str:
    """Loose key without a possessive "'s", so "Friday's" counts as "Friday"."""
    key = loose_key(word)
    return key[:-2] if key.endswith("'s") and len(key) > 2 else key


def _at_sentence_start(text: str) -> bool:
    """True if the next word would start a sentence: no text yet, a newline, or . ! ? … at the end.

    Closing quotes and brackets after the mark still count (`."`, `?)`). A trailing newline counts as
    a boundary because a line break (Phase 2 "new line") starts a fresh line, usually capitalized.
    """
    if text.rstrip(" \t").endswith("\n"):
        return True
    body = text.rstrip().rstrip(_TRAILING_CLOSERS)
    return not body or body[-1] in _SENTENCE_END


class TextJoiner:
    """Join commit deltas into keystroke text: spaces, punctuation and the mid-sentence caps fix.

    Deterministic and history-only: it knows what it typed this session, never the document itself.
    """

    def __init__(self, leading_space: bool = True, fix_mid_sentence_caps: bool = True) -> None:
        self.leading_space = leading_space                  # read at the first output of a session
        self.fix_mid_sentence_caps = fix_mid_sentence_caps
        self._text = ""                                     # what this session typed
        self._segment_start = True                          # next non-empty join() opens a segment
        self._seen_proper: set[str] = set()                 # keys capitalized mid-sentence

    def start_session(self) -> None:
        """Start a new dictation session: forget history; the next output may get a leading space."""
        self._text = ""
        self._segment_start = True
        self._seen_proper = set()

    def begin_segment(self) -> None:
        """The next non-empty join() starts a new VAD segment (its first word gets the caps rule)."""
        self._segment_start = True

    @property
    def text(self) -> str:
        """Everything produced this session, exactly as typed (including any leading space)."""
        return self._text

    def join(self, words: str) -> str:
        """Return the exact text to type for a commit delta; "" if it holds no words."""
        tokens = _TOKEN_RE.findall(words)
        if not tokens:
            return ""
        segment_first = self._segment_start
        self._segment_start = False
        if segment_first and self.fix_mid_sentence_caps and self._text:
            tokens[0] = self._fix_caps(tokens[0], tokens[1] if len(tokens) > 1 else None)
        start = len(self._text)
        for i, token in enumerate(tokens):
            if i > 0 or not segment_first:
                self._remember_proper(token)
            self._text += self._separator(token) + token
        return self._text[start:]

    def _separator(self, token: str) -> str:
        if not self._text:  # first output of the session
            if not self.leading_space or token == "\n" or token[0] in _CLOSING:
                return ""
            return " "
        prev = self._text[-1]
        if prev == "\n" or token == "\n" or token[0] in _CLOSING or prev in _OPENING:
            return ""
        return " "

    def _fix_caps(self, word: str, next_word: str | None) -> str:
        """Lowercase a segment's Title-case first word when it continues an unfinished sentence.

        Whisper capitalizes the start of every segment, but a pause mid-sentence also ends a segment.
        """
        if (
            _at_sentence_start(self._text)
            or not _is_title_case(word)
            or _is_i_word(word)
            or self._is_likely_proper(word, next_word)
        ):
            return word
        return word[0].lower() + word[1:]

    def _is_likely_proper(self, word: str, next_word: str | None) -> bool:
        key = _proper_key(word)
        if key in _PROPER_NOUNS or key in self._seen_proper:
            return True
        # "New York": a Title-case word right after it in the same commit ("I" doesn't count).
        return next_word is not None and _is_title_case(next_word) and not _is_i_word(next_word)

    def _remember_proper(self, token: str) -> None:
        """Record words Whisper capitalized mid-sentence; that capital is evidence of a proper noun.

        Segment-first words are never recorded (Whisper capitalizes those regardless), and neither are
        words at a sentence start.
        """
        if token[0].isalpha() and token[0].isupper() and not _at_sentence_start(self._text):
            if not _is_i_word(token):
                self._seen_proper.add(_proper_key(token))
