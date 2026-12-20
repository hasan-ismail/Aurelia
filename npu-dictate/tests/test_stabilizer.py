# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Stabilizer tests: scripted hypothesis sequences, no audio.

The invariants matter more than any single sequence: typed text can never be corrected, so commits
must only ever append, never repeat committed words, and final() must flush the rest.
"""

from __future__ import annotations

import dataclasses
import random

import pytest

from npu_dictate.stabilizer import Stabilizer, StabilizerUpdate, loose_key


@dataclasses.dataclass
class Run:
    updates: list[StabilizerUpdate]
    typed: list[str]          # every committed word, in order, across the whole run

    @property
    def commits(self) -> list[str]:
        return [u.commit for u in self.updates]

    @property
    def pendings(self) -> list[str]:
        return [u.pending for u in self.updates]


def run(partials: list[str], final: str | None = None, holdback: int = 0,
        stab: Stabilizer | None = None) -> Run:
    """Feed a sequence, checking the per-call invariants, and accumulate what would be typed."""
    s = stab or Stabilizer(holdback_words=holdback)
    updates: list[StabilizerUpdate] = []
    typed: list[str] = []
    for i, hyp in enumerate(partials):
        before = s.committed_words
        u = s.partial(hyp)
        after = s.committed_words
        assert not u.final
        # (a)/(c): committed words only grow, and the old ones are untouched, character for character.
        assert after[: len(before)] == before
        assert after == before + u.commit.split()
        # (d): the first partial of a segment never commits.
        if i == 0 and not before:
            assert u.commit == ""
        # The commit and the pending text are the newest hypothesis's tail, in order and spelling.
        assert _is_suffix(u.commit.split() + u.pending.split(), hyp.split())
        typed.extend(u.commit.split())
        updates.append(u)
    if final is not None:
        u = s.final(final)
        assert u.final and u.pending == ""
        # (b): final commits a suffix of the final hypothesis, i.e. everything after its alignment.
        assert _is_suffix(u.commit.split(), final.split())
        assert s.committed_words == []  # final() resets
        typed.extend(u.commit.split())
        updates.append(u)
    return Run(updates, typed)


def _is_suffix(part: list[str], whole: list[str]) -> bool:
    return not part or whole[len(whole) - len(part):] == part


# --- the realistic growing utterance --------------------------------------------------------------

GROWING = [
    "The",
    "The quick",
    "The quick brown",
    "The quick brown fox jum",
    "The quick brown fox jumps over",
    "The quick brown fox jumps over the lazy",
    "The quick brown fox jumps over the lazy dog.",
]


def test_growing_utterance_exact_commits():
    r = run(GROWING, final="The quick brown fox jumps over the lazy dog.")
    assert r.commits == ["", "The", "quick", "brown", "fox", "jumps over", "the lazy", "dog."]
    assert r.pendings == ["The", "quick", "brown", "fox jum", "jumps over", "the lazy", "dog.", ""]
    assert " ".join(r.typed) == "The quick brown fox jumps over the lazy dog."


def test_truncated_last_word_is_not_committed():
    s = Stabilizer()
    s.partial("The quick brown fox jum")
    u = s.partial("The quick brown fox jumps over")
    assert u.commit == "The quick brown fox"
    assert u.pending == "jumps over"


# --- basic rules ----------------------------------------------------------------------------------

def test_single_partial_commits_nothing():
    s = Stabilizer()
    u = s.partial("Hello there my friend")
    assert u == StabilizerUpdate(commit="", pending="Hello there my friend", final=False)
    assert s.committed_words == []


def test_newest_spelling_is_committed():
    s = Stabilizer()
    s.partial("hello,")
    u = s.partial("Hello world")
    assert u.commit == "Hello"
    assert u.pending == "world"
    assert s.committed_words == ["Hello"]


def test_loose_compare_ignores_case_and_edge_punctuation():
    s = Stabilizer()
    s.partial("\u201cWell, okay\u2026 then")
    u = s.partial("well okay then.")
    assert u.commit == "well okay then."
    assert u.pending == ""


def test_pure_punctuation_words_compare_raw():
    s = Stabilizer()
    s.partial("Wait ... what")
    u = s.partial("Wait ... what now")
    assert u.commit == "Wait ... what"
    s2 = Stabilizer()
    s2.partial("Wait ... what")
    assert s2.partial("Wait ? what").commit == "Wait"


def test_loose_key():
    assert loose_key("Hello,") == "hello"
    assert loose_key("\u201cDon\u2019t!\u201d") == "don't"
    assert loose_key("...") == "..."
    assert loose_key("(yes)") == "yes"
    assert loose_key("U.S.") == "u.s"


def test_pending_after_commit_is_the_uncommitted_rest():
    s = Stabilizer()
    s.partial("one two three")
    u = s.partial("one two three four five")
    assert (u.commit, u.pending) == ("one two three", "four five")
    u = s.partial("one two three four six")
    assert (u.commit, u.pending) == ("four", "six")


def test_flip_flop_commits_nothing_until_final():
    r = run(["I scream", "Ice cream", "I scream for", "Ice cream for ice"],
            final="Ice cream for ice cream.")
    assert r.commits == ["", "", "", "", "Ice cream for ice cream."]


def test_flip_flop_tail_after_stable_prefix():
    r = run(["Send it to", "Send it to Ann", "Send it to Anne", "Send it to Ann today",
             "Send it to Anne today"], final="Send it to Anne today.")
    assert r.commits == ["", "Send it to", "", "", "", "Anne today."]
    assert r.typed == ["Send", "it", "to", "Anne", "today."]


def test_empty_and_whitespace_hypotheses():
    s = Stabilizer()
    assert s.partial("") == StabilizerUpdate("", "", False)
    assert s.partial("   \t ") == StabilizerUpdate("", "", False)
    s.partial("hello world")
    s.partial("hello world again")
    assert s.committed_words == ["hello", "world"]
    u = s.partial("")
    assert (u.commit, u.pending) == ("", "")
    assert s.committed_words == ["hello", "world"]
    assert s.final("") == StabilizerUpdate("", "", True)


# --- final() --------------------------------------------------------------------------------------

def test_final_commits_remainder_and_resets():
    s = Stabilizer()
    s.partial("we can")
    s.partial("we can do")
    assert s.committed_words == ["we", "can"]
    u = s.final("We can do it!")
    assert u == StabilizerUpdate("do it!", "", True)
    assert s.committed_words == []
    # The next call starts a new segment: one partial alone commits nothing again.
    assert s.partial("Next segment").commit == ""


def test_final_without_any_partial():
    s = Stabilizer()
    assert s.final("Just this.") == StabilizerUpdate("Just this.", "", True)


def test_final_after_single_partial():
    s = Stabilizer()
    s.partial("Just")
    assert s.final("Just this.").commit == "Just this."


def test_final_shorter_than_committed_commits_nothing():
    s = Stabilizer()
    s.partial("one two three four")
    s.partial("one two three four five")
    assert s.final("one two").commit == ""


def test_final_with_revised_prefix_commits_only_the_aligned_tail():
    s = Stabilizer()
    s.partial("the quick brown fox")
    s.partial("the quick brown fox jumps")
    u = s.final("The quick brawn fox jumped over.")
    assert u.commit == "jumped over."


def test_reset_forgets_the_segment():
    s = Stabilizer()
    s.partial("alpha beta")
    s.partial("alpha beta gamma")
    s.reset()
    assert s.committed_words == []
    assert s.partial("alpha beta gamma").commit == ""


def test_committed_words_is_a_copy():
    s = Stabilizer()
    s.partial("a b")
    s.partial("a b c")
    words = s.committed_words
    words.append("zzz")
    assert s.committed_words == ["a", "b"]


def test_update_is_frozen():
    u = StabilizerUpdate("a", "b", False)
    with pytest.raises(dataclasses.FrozenInstanceError):
        u.commit = "x"  # type: ignore[misc]


# --- holdback -------------------------------------------------------------------------------------

def test_holdback_keeps_last_words_uncommitted():
    r = run(["one two three", "one two three", "one two three four", "one two three four five"],
            final="one two three four five six", holdback=1)
    assert r.commits == ["", "one two", "three", "four", "five six"]
    assert r.pendings[1] == "three"


def test_holdback_two():
    s = Stabilizer(holdback_words=2)
    s.partial("a b c d")
    u = s.partial("a b c d")
    assert (u.commit, u.pending) == ("a b", "c d")
    u = s.partial("a b c")
    assert (u.commit, u.pending) == ("", "c")  # only one word beyond the prefix: hold it back


def test_holdback_zero_is_spec_behaviour():
    s = Stabilizer()
    s.partial("a b c d")
    assert s.partial("a b c d").commit == "a b c d"


def test_final_ignores_holdback():
    s = Stabilizer(holdback_words=5)
    s.partial("a b c")
    s.partial("a b c")
    assert s.committed_words == []
    assert s.final("a b c").commit == "a b c"


def test_negative_holdback_rejected():
    with pytest.raises(ValueError):
        Stabilizer(holdback_words=-1)


# --- contradictions of the committed prefix -------------------------------------------------------

def _committed_after(prefix_hyps: list[str]) -> Stabilizer:
    s = Stabilizer()
    for h in prefix_hyps:
        s.partial(h)
    return s


def test_revised_committed_word_is_not_retyped():
    s = _committed_after(["The quick brown fox", "The quick brown fox jumps"])
    assert s.committed_words == ["The", "quick", "brown", "fox"]
    u = s.partial("The quick brown box jumps over")
    assert (u.commit, u.pending) == ("jumps", "over")
    assert s.committed_words == ["The", "quick", "brown", "fox", "jumps"]


@pytest.mark.parametrize("hyp, commit, pending", [
    # Whisper keeps the prefix: the plain case.
    ("we should go home now please and", "please", "and"),
    # A word inserted inside the committed prefix.
    ("we really should go home now please and", "please", "and"),
    # Two words inserted inside the committed prefix.
    ("so we really should go home now please and", "please", "and"),
    # A word deleted inside the committed prefix.
    ("we should home now please and", "please", "and"),
    # The last committed word replaced.
    ("we should go home no please and", "please", "and"),
    # Case and punctuation changed inside the prefix.
    ("We should go, home now. Please and", "Please", "and"),
    # The committed prefix repeated at the boundary ("now now").
    ("we should go home now now please and", "please", "and"),
])
def test_alignment_after_contradiction(hyp, commit, pending):
    s = _committed_after(["we should go home now", "we should go home now please"])
    assert s.committed_words == ["we", "should", "go", "home", "now"]
    u = s.partial(hyp)
    assert (u.commit, u.pending) == (commit, pending)
    assert s.committed_words[:5] == ["we", "should", "go", "home", "now"]


def test_hypothesis_shorter_than_committed_prefix():
    s = _committed_after(["we should go home now", "we should go home now please"])
    u = s.partial("we should")
    assert (u.commit, u.pending) == ("", "")
    # Agreement has to be re-established after the glitch, then commits resume.
    assert s.partial("we should go home now please and").commit == ""
    assert s.partial("we should go home now please and then").commit == "please and"


def test_repeated_words_at_the_boundary():
    s = Stabilizer()
    s.partial("the the")
    u = s.partial("the the cat")
    assert (u.commit, u.pending) == ("the the", "cat")
    # Whisper drops the stutter: the remaining "the" lines up with the committed tail.
    u = s.partial("the cat sat")
    assert (u.commit, u.pending) == ("cat", "sat")
    assert s.committed_words == ["the", "the", "cat"]


def test_dropped_words_delay_but_never_duplicate():
    r = run(["a1 b2 c3 d4 e5", "a1 b2 c3 d4 e5 f6",   # commits a1..e5
             "a1 b2 c3 f6 g7",                        # d4 e5 dropped
             "a1 b2 c3 d4 e5 f6 g7 h8",
             "a1 b2 c3 d4 e5 f6 g7 h8 i9"],
            final="a1 b2 c3 d4 e5 f6 g7 h8 i9 j10")
    assert r.typed == "a1 b2 c3 d4 e5 f6 g7 h8 i9 j10".split()


def test_never_recommits_the_committed_prefix():
    prefix = "The quick brown fox"
    s = _committed_after([prefix, prefix + " jumps"])
    noisy = [
        "the the quick brown fox jumps over",
        "The quick quick brown fox jumps over the",
        "quick brown fox jumps over the lazy",
        "The quick brown fox, fox jumps over the lazy",
        "THE QUICK BROWN FOX JUMPS OVER THE LAZY DOG",
    ]
    for h in noisy:
        s.partial(h)
    keys = [loose_key(w) for w in s.committed_words]
    assert keys[:4] == ["the", "quick", "brown", "fox"]
    assert keys.count("fox") == 1 and keys.count("quick") == 1


# --- property checks over many scripted sequences -------------------------------------------------

SCRIPTED = [
    (GROWING, GROWING[-1]),
    (["Hi", "Hi there", "Hi, there!", "hi there how", "Hi there, how are you"], "Hi there, how are you?"),
    (["It is", "It's", "It is a", "It's a test", "It is a test of"], "It is a test of this."),
    (["Book a", "Book a table", "Look a table for", "Book a table for two"], "Book a table for two."),
    (["one", "one two", "one too three", "one two three four", "one 2 three four five"],
     "one two three four five."),
    (["", "So", "", "So I", "So I think"], "So I think so."),
    (["a b c d e f", "a c d e f g", "a b c d e f g h", "a b d e f g h i"], "a b c d e f g h i j"),
]


@pytest.mark.parametrize("partials, final", SCRIPTED)
def test_scripted_sequences_hold_invariants(partials, final):
    r = run(partials, final=final)  # run() asserts the per-call invariants
    keys = [loose_key(w) for w in r.typed]
    # Every run ends with the final hypothesis's last word, and the stable start is typed once.
    assert keys[-1] == loose_key(final.split()[-1])
    assert all(a != b for a, b in zip(keys, keys[1:])), r.typed


def test_same_stabilizer_across_segments():
    s = Stabilizer()
    first = run(["Hello", "Hello world"], final="Hello world.", stab=s)
    second = run(["Next", "Next one"], final="Next one.", stab=s)
    assert first.typed == ["Hello", "world."]
    assert second.typed == ["Next", "one."]


# --- randomized property test ---------------------------------------------------------------------

VOCAB = (
    "apple bridge candle dolphin engine forest garden harbor island jungle kettle lantern meadow "
    "needle orange pepper quartz river saddle tunnel umbrella velvet window yellow zebra anchor "
    "basket copper desert ember falcon glacier hollow ivory jasper kernel lemon marble nectar "
    "oyster pebble quiver rocket silver timber useful violet walnut breeze cinder dagger"
).split()
FILLERS = ["um", "uh", "er", "hmm"]


def _noisy(rng: random.Random, words: list[str], truth_keys: set[str], growing: bool) -> str:
    """One Whisper-like hypothesis of `words`: drops, fillers, case/punctuation, truncated end.

    The last word is only cut short while the audio is growing (it is still being spoken); a cut
    that happened to repeat identically in two passes would rightly be committed.
    """
    out: list[str] = []
    for i, w in enumerate(words):
        if rng.random() < 0.06:
            continue                                   # dropped word
        if rng.random() < 0.05 and (not out or out[-1] not in FILLERS):
            out.append(rng.choice(FILLERS))            # inserted word
        w = _mutate_surface(rng, w)
        if growing and i == len(words) - 1 and len(w) >= 4 and rng.random() < 0.35:
            cut = w[: rng.randint(2, len(w) - 1)]
            if loose_key(cut) not in truth_keys:
                w = cut                                 # last word still being spoken
        out.append(w)
    return " ".join(out)


def _mutate_surface(rng: random.Random, w: str) -> str:
    """Case and punctuation changes only: the loose key stays the same."""
    r = rng.random()
    if r < 0.15:
        w = w.capitalize()
    elif r < 0.2:
        w = w.upper()
    r = rng.random()
    if r < 0.1:
        w += rng.choice([",", ".", "?", "!", "..."])
    elif r < 0.13:
        w = "\u201c" + w + "\u201d"
    return w


def test_randomized_noisy_hypotheses():
    """500 noisy utterances: strict invariants on every call, plus bounds on overall accuracy.

    Truth words are unique, so a truth word typed twice can only come from a re-commit. That is
    not strictly impossible (two passes in a row can drop the same words), so it is bounded in
    aggregate; the per-call invariants (a)-(d) and the boundary check are absolute.
    """
    words_total = duplicated = missing = 0
    for seed in range(5):
        rng = random.Random(seed)
        for _ in range(100):
            truth = rng.sample(VOCAB, rng.randint(1, 25))
            truth_keys = set(truth)
            s = Stabilizer(holdback_words=rng.choice([0, 0, 0, 1, 2]))
            typed: list[str] = []
            spoken = steps = 0
            while spoken < len(truth) or steps < 2:
                grown = min(len(truth), spoken + rng.choice([0, 1, 1, 2, 3]))
                growing, spoken = grown > spoken, grown
                steps += 1
                hyp = _noisy(rng, truth[:spoken], truth_keys, growing)
                before = s.committed_words
                u = s.partial(hyp)
                after = s.committed_words
                commit = u.commit.split()
                assert after[: len(before)] == before                # (c) never changed
                assert after == before + commit                      # (a) append-only
                if steps == 1:
                    assert commit == []                              # (d) one partial alone
                if commit and before:                                # no duplicate at the boundary
                    assert loose_key(commit[0]) != loose_key(before[-1]), (before, hyp, u)
                assert _is_suffix(commit + u.pending.split(), hyp.split())
                typed.extend(commit)
            before = s.committed_words
            final = " ".join(_mutate_surface(rng, w) for w in truth)
            u = s.final(final)
            commit = u.commit.split()
            assert u.final and u.pending == ""
            assert _is_suffix(commit, final.split())                 # (b) the aligned remainder
            if commit and before:
                assert loose_key(commit[0]) != loose_key(before[-1]), (before, final, u)
            assert s.committed_words == []
            typed.extend(commit)
            keys = [loose_key(w) for w in typed]
            assert keys[-1] == truth[-1], typed                      # final flushed the rest
            truth_typed = [k for k in keys if k in truth_keys]
            words_total += len(truth)
            duplicated += len(truth_typed) - len(set(truth_typed))
            missing += len(truth_keys - set(truth_typed))
    assert words_total > 5000
    assert duplicated <= words_total * 0.002, duplicated
    assert missing <= words_total * 0.02, missing
