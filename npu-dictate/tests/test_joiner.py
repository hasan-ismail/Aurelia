# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""TextJoiner tests: the exact characters typed for each commit delta."""

from __future__ import annotations

import pytest

from npu_dictate.joiner import TextJoiner


def feed(j: TextJoiner, *segments: list[str] | str) -> list[str]:
    """Feed segments (each a commit or a list of commits) with begin_segment() before each one."""
    out: list[str] = []
    for seg in segments:
        j.begin_segment()
        for commit in [seg] if isinstance(seg, str) else seg:
            out.append(j.join(commit))
    return out


def typed(*segments: list[str] | str, **kwargs: bool) -> str:
    j = TextJoiner(**kwargs)
    return "".join(feed(j, *segments))


# --- spacing --------------------------------------------------------------------------------------

def test_words_joined_with_single_spaces():
    j = TextJoiner()
    assert j.join("Hello  there\tworld") == " Hello there world"
    assert j.join("again") == " again"


def test_successive_commits_in_one_segment():
    assert typed(["The", "quick brown", "fox"]) == " The quick brown fox"


def test_empty_commit_types_nothing():
    j = TextJoiner()
    assert j.join("") == ""
    assert j.join("   ") == ""
    assert j.text == ""
    assert j.join("Hi") == " Hi"  # the leading space still belongs to the first real output


@pytest.mark.parametrize("mark", [",", ".", "!", "?", ";", ":", ")", "]", "}", "%",
                                  "\u201d", "\u2019", "\u00bb", "\u2026"])
def test_no_space_before_closing_punctuation(mark):
    j = TextJoiner()
    j.join("word")
    assert j.join(mark) == mark
    assert j.join("next") == " next"
    assert j.join(mark + "x") == mark + "x"  # glued even when more follows the mark
    assert j.text == " word" + mark + " next" + mark + "x"


def test_no_space_before_closing_punctuation_inside_one_commit():
    assert typed("Wait , what ?") == " Wait, what?"
    assert typed("50 % done") == " 50% done"


@pytest.mark.parametrize("opener", ["(", "[", "{", "\u201c", "\u2018", "\u00ab"])
def test_no_space_after_opening_bracket_or_quote(opener):
    j = TextJoiner()
    j.join("see")
    assert j.join(opener) == " " + opener
    assert j.join("this") == "this"
    assert j.join("now") == " now"


def test_parentheses_across_commits():
    assert typed(["see (", "page 4", ")", "for details."]) == " see (page 4) for details."


def test_attached_punctuation_stays_with_its_word():
    assert typed("He said, \u201cHello.\u201d (Really?)") == " He said, \u201cHello.\u201d (Really?)"


def test_straight_quotes_are_ordinary_words():
    # A straight quote can open or close, so it gets no special treatment.
    assert typed(['say "', 'hi"']) == ' say " hi"'


# --- leading space --------------------------------------------------------------------------------

def test_leading_space_on_by_default():
    assert TextJoiner().join("Hello") == " Hello"


def test_leading_space_off():
    assert TextJoiner(leading_space=False).join("Hello world") == "Hello world"


def test_no_leading_space_before_closing_punctuation():
    assert TextJoiner().join(", and then") == ", and then"
    assert TextJoiner().join(".") == "."


def test_leading_space_before_opening_bracket():
    assert TextJoiner().join("(aside)") == " (aside)"


def test_leading_space_only_once_per_session():
    j = TextJoiner()
    assert feed(j, "One.", "Two.") == [" One.", " Two."]
    j.start_session()
    assert j.join("Three.") == " Three."


def test_toggling_attributes_between_sessions():
    j = TextJoiner()
    assert j.join("First") == " First"
    j.leading_space = False
    j.start_session()
    assert j.join("Second") == "Second"
    j.leading_space = True
    j.fix_mid_sentence_caps = False
    j.start_session()
    assert feed(j, "third", "Fourth") == [" third", " Fourth"]
    j.fix_mid_sentence_caps = True
    j.start_session()
    assert feed(j, "fifth", "Sixth") == [" fifth", " sixth"]


# --- segments and the mid-sentence caps rule ------------------------------------------------------

def test_segments_joined_with_one_space():
    assert typed("Hello there.", "How are you?") == " Hello there. How are you?"


def test_mid_sentence_capital_is_lowercased():
    assert typed("I went to the shop", "And bought milk.") == " I went to the shop and bought milk."


def test_mid_sentence_capital_after_comma():
    assert typed("Well,", "Maybe later.") == " Well, maybe later."


def test_single_letter_article():
    assert typed("It was", "A good day.") == " It was a good day."


@pytest.mark.parametrize("ending", [".", "!", "?", "\u2026", '."', ".\u201d", "?)", "!\u2019", ".]"])
def test_capital_kept_after_sentence_end(ending):
    assert typed("It ended" + ending, "Then more.") == " It ended" + ending + " Then more."


@pytest.mark.parametrize("word", ["I", "I'm", "I'll", "I've", "I'd", "I\u2019m", "I,", "I'm,"])
def test_i_and_contractions_keep_capital(word):
    assert typed("and so", word + " left") == " and so " + word + " left"


def test_i_check_is_case_sensitive_and_exact():
    # "Is" and "It's" are ordinary words, not "I".
    assert typed("and so", "Is it") == " and so is it"
    assert typed("and so", "It's fine") == " and so it's fine"


@pytest.mark.parametrize("word", ["Monday", "Friday,", "Friday's", "January", "August", "God",
                                  "English"])
def test_builtin_proper_nouns_keep_capital(word):
    assert typed("see you on", word + " then") == " see you on " + word + " then"


def test_may_is_not_treated_as_a_month():
    assert typed("I think it", "May rain.") == " I think it may rain."


def test_proper_noun_seen_mid_sentence_keeps_capital():
    out = typed("I met Alice yesterday", "and then", "Alice called.")
    assert out == " I met Alice yesterday and then Alice called."


def test_possessive_of_seen_proper_noun():
    assert typed("ask Priya", "and", "Priya's team") == " ask Priya and Priya's team"


def test_word_seen_only_at_sentence_start_is_not_a_proper_noun():
    # "Alice" was only ever segment-first / sentence-first, so there is no evidence it is a name.
    out = typed("Alice is here.", "Then I left", "Alice stayed.")
    assert out == " Alice is here. Then I left alice stayed."


def test_capital_after_sentence_end_inside_a_commit_is_not_evidence():
    out = typed("It rained. Tomorrow is dry", "and", "Tomorrow too.")
    assert out == " It rained. Tomorrow is dry and tomorrow too."


@pytest.mark.parametrize("word", ["NASA", "OK", "TV", "iPhone", "McDonald", "eBay"])
def test_acronyms_and_inner_capitals_never_change(word):
    assert typed("I like", word + " a lot") == " I like " + word + " a lot"


def test_words_starting_with_non_letters_never_change():
    assert typed("he said", "\u201cStop\u201d now") == " he said \u201cStop\u201d now"
    assert typed("the", "3D Printer") == " the 3D Printer"


def test_two_title_case_words_in_one_commit_are_a_name():
    assert typed("we flew to", "New York today") == " we flew to New York today"


def test_title_case_word_alone_in_its_commit_is_lowercased():
    # Commits often arrive one word at a time, so "New" can't see "York" yet.
    assert typed("we flew to", ["New", "York today"]) == " we flew to new York today"


def test_following_i_is_not_a_second_name_word():
    assert typed("and", "So I left.") == " and so I left."


def test_rule_applies_only_to_first_word_of_a_segment():
    j = TextJoiner()
    feed(j, "we went")
    assert j.join("Home") == " Home"   # no begin_segment(): same segment, untouched


def test_rule_waits_for_first_nonempty_commit_of_segment():
    j = TextJoiner()
    feed(j, "we went")
    j.begin_segment()
    assert j.join("") == ""
    assert j.join("Home now") == " home now"


def test_no_fix_without_earlier_text_in_session():
    j = TextJoiner()
    assert feed(j, "Hello there") == [" Hello there"]
    j.start_session()
    assert feed(j, "Then more") == [" Then more"]


def test_fix_disabled():
    assert typed("we went", "Home now", fix_mid_sentence_caps=False) == " we went Home now"


def test_start_session_forgets_proper_nouns():
    j = TextJoiner()
    feed(j, "I met Alice", "and")
    j.start_session()
    assert feed(j, "then", "Alice left") == [" then", " alice left"]


# --- newlines -------------------------------------------------------------------------------------

def test_no_space_around_newlines():
    j = TextJoiner()
    assert feed(j, "Dear Sam,", "\n", "Thanks for the note.") == [
        " Dear Sam,", "\n", "Thanks for the note."]
    assert j.text == " Dear Sam,\nThanks for the note."


def test_newline_inside_a_commit():
    assert typed("one\ntwo \n three") == " one\ntwo\nthree"
    assert typed("para\n\nnext") == " para\n\nnext"


def test_newline_first_in_session_has_no_leading_space():
    assert typed("\n", "Hello") == "\nHello"


def test_newline_counts_as_a_sentence_boundary():
    assert typed("Dear Sam,", "\n\n", "Thanks.") == " Dear Sam,\n\nThanks."


def test_closing_punctuation_after_newline():
    assert typed("x", "\n", ") y") == " x\n) y"


# --- text property and determinism ----------------------------------------------------------------

def test_text_is_everything_typed_this_session():
    j = TextJoiner()
    outs = feed(j, ["Hello", "world,"], "This is", ["a test."])
    assert j.text == "".join(outs) == " Hello world, this is a test."
    j.start_session()
    assert j.text == ""


def test_deterministic():
    script = (["So", "I think"], "We should", ["go (now", ")."], "Monday works.")
    assert typed(*script) == typed(*script) == " So I think we should go (now). Monday works."
