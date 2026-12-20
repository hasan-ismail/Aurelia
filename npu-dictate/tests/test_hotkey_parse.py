# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hotkey strings -> (modifiers, vk), and back."""

from __future__ import annotations

import pytest

from npu_dictate.hotkey import display_hotkey, format_hotkey, parse_hotkey
from npu_dictate.win32 import MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT, MOD_WIN

CA = MOD_CONTROL | MOD_ALT


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ctrl+alt+v", (CA, 0x56)),
        ("ctrl+alt+space", (CA, 0x20)),
        ("alt+ctrl+v", (CA, 0x56)),
        ("ctrl+shift+a", (MOD_CONTROL | MOD_SHIFT, 0x41)),
        ("win+shift+z", (MOD_WIN | MOD_SHIFT, 0x5A)),
        ("ctrl+alt+shift+win+k", (CA | MOD_SHIFT | MOD_WIN, 0x4B)),
        ("alt+1", (MOD_ALT, 0x31)),
        ("ctrl+0", (MOD_CONTROL, 0x30)),
    ],
)
def test_basic(text: str, expected: tuple[int, int]) -> None:
    assert parse_hotkey(text) == expected


@pytest.mark.parametrize(
    "text",
    ["Ctrl+Alt+V", "CTRL+ALT+V", "Ctrl + Alt + V", "  ctrl  +alt+   v  ", "\tctrl+\talt+v\n", "Alt + Ctrl + v"],
)
def test_case_and_whitespace(text: str) -> None:
    assert parse_hotkey(text) == (CA, 0x56)


@pytest.mark.parametrize(
    ("text", "modifier"),
    [
        ("control+q", MOD_CONTROL),
        ("ctrl+q", MOD_CONTROL),
        ("alt+q", MOD_ALT),
        ("win+q", MOD_WIN),
        ("windows+q", MOD_WIN),
        ("super+q", MOD_WIN),
        ("meta+q", MOD_WIN),
        ("cmd+q", MOD_WIN),
    ],
)
def test_modifier_aliases(text: str, modifier: int) -> None:
    assert parse_hotkey(text) == (modifier, 0x51)


def test_modifiers_never_include_norepeat() -> None:
    mods, _ = parse_hotkey("ctrl+alt+shift+win+v")
    assert not mods & MOD_NOREPEAT


@pytest.mark.parametrize(
    ("key", "vk"),
    [
        ("space", 0x20),
        ("enter", 0x0D),
        ("return", 0x0D),
        ("tab", 0x09),
        ("esc", 0x1B),
        ("escape", 0x1B),
        ("backspace", 0x08),
        ("delete", 0x2E),
        ("del", 0x2E),
        ("insert", 0x2D),
        ("ins", 0x2D),
        ("home", 0x24),
        ("end", 0x23),
        ("pageup", 0x21),
        ("pgup", 0x21),
        ("Page Up", 0x21),
        ("pagedown", 0x22),
        ("pgdn", 0x22),
        ("up", 0x26),
        ("down", 0x28),
        ("left", 0x25),
        ("right", 0x27),
        ("pause", 0x13),
        ("printscreen", 0x2C),
        ("prtsc", 0x2C),
        ("Print Screen", 0x2C),
    ],
)
def test_named_keys(key: str, vk: int) -> None:
    assert parse_hotkey(f"ctrl+alt+{key}") == (CA, vk)


@pytest.mark.parametrize("n", range(1, 25))
def test_function_keys_with_modifier(n: int) -> None:
    assert parse_hotkey(f"ctrl+f{n}") == (MOD_CONTROL, 0x6F + n)
    assert parse_hotkey(f"Alt+F{n}") == (MOD_ALT, 0x6F + n)


@pytest.mark.parametrize("n", range(13, 25))
def test_f13_to_f24_alone_are_allowed(n: int) -> None:
    assert parse_hotkey(f"f{n}") == (0, 0x6F + n)
    assert parse_hotkey(f"shift+f{n}") == (MOD_SHIFT, 0x6F + n)


@pytest.mark.parametrize(
    ("key", "vk"),
    [
        ("`", 0xC0),
        ("-", 0xBD),
        ("=", 0xBB),
        ("[", 0xDB),
        ("]", 0xDD),
        ("\\", 0xDC),
        (";", 0xBA),
        ("'", 0xDE),
        (",", 0xBC),
        (".", 0xBE),
        ("/", 0xBF),
        ("comma", 0xBC),
        ("period", 0xBE),
        ("slash", 0xBF),
        ("backslash", 0xDC),
        ("semicolon", 0xBA),
        ("minus", 0xBD),
        ("plus", 0xBB),
        ("OemPeriod", 0xBE),
        ("OemQuestion", 0xBF),
        ("Oem3", 0xC0),
    ],
)
def test_oem_keys(key: str, vk: int) -> None:
    assert parse_hotkey(f"ctrl+alt+{key}") == (CA, vk)
    assert parse_hotkey(f"ctrl + alt + {key}") == (CA, vk)


@pytest.mark.parametrize("n", range(10))
def test_numpad_digits(n: int) -> None:
    assert parse_hotkey(f"ctrl+alt+numpad{n}") == (CA, 0x60 + n)
    assert parse_hotkey(f"ctrl+alt+num{n}") == (CA, 0x60 + n)
    assert parse_hotkey(f"Ctrl + Alt + Num {n}") == (CA, 0x60 + n)


@pytest.mark.parametrize(
    ("text", "vk"),
    [
        ("ctrl+alt+num+", 0x6B),
        ("ctrl + alt + num +", 0x6B),
        ("num+ + ctrl", 0x6B),
        ("ctrl+alt+numadd", 0x6B),
        ("ctrl+alt+num-", 0x6D),
        ("ctrl+alt+num*", 0x6A),
        ("ctrl+alt+num/", 0x6F),
        ("ctrl+alt+num.", 0x6E),
        ("ctrl+alt+multiply", 0x6A),
    ],
)
def test_numpad_operators(text: str, vk: int) -> None:
    mods, got = parse_hotkey(text)
    assert got == vk
    assert mods & MOD_CONTROL


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("ctrl+alt+banana", "Unknown key 'banana'"),
        ("ctrl+hyper+v", "Unknown key 'hyper'"),
        ("ctrl+alt", "has no key"),
        ("shift", "has no key"),
        ("ctrl+a+b", "two keys"),
        ("ctrl+alt+v+space", "two keys"),
        ("ctrl+control+v", "Ctrl twice"),
        ("ctrl+alt+ctrl+v", "Ctrl twice"),
        ("win+cmd+v", "Win twice"),
        ("ctrl++v", "empty part"),
        ("ctrl+alt+", "empty part"),
        ("+v", "empty part"),
        ("v", "on its own would block normal typing"),
        ("space", "on its own would block normal typing"),
        ("f1", "used by apps"),
        ("f12", "used by apps"),
        ("shift+v", "would block typing capitals"),
        ("shift+space", "would block typing capitals"),
        ("shift+f5", "would block typing capitals"),
    ],
)
def test_errors(text: str, fragment: str) -> None:
    with pytest.raises(ValueError) as info:
        parse_hotkey(text)
    assert fragment in str(info.value)


def test_error_messages_are_readable() -> None:
    with pytest.raises(ValueError) as info:
        parse_hotkey("shift+v")
    assert str(info.value) == "Shift + V would block typing capitals; add Ctrl, Alt or Win"


ROUND_TRIP = [
    "ctrl+alt+v",
    "ctrl+alt+space",
    "ctrl+shift+f5",
    "alt+win+enter",
    "ctrl+alt+shift+win+z",
    "f13",
    "f24",
    "shift+f20",
    "ctrl+alt+numpad7",
    "ctrl+alt+numadd",
    "ctrl+alt+nummul",
    "ctrl+alt+numsub",
    "ctrl+alt+numdec",
    "ctrl+alt+numdiv",
    "ctrl+alt+pageup",
    "ctrl+alt+printscreen",
    "win+`",
    "ctrl+-",
    "ctrl+=",
    "ctrl+[",
    "ctrl+]",
    "ctrl+\\",
    "ctrl+;",
    "ctrl+'",
    "ctrl+,",
    "ctrl+.",
    "ctrl+/",
    "alt+0",
    "alt+9",
    "ctrl+delete",
    "ctrl+esc",
]


@pytest.mark.parametrize("text", ROUND_TRIP)
def test_format_round_trip(text: str) -> None:
    mods, vk = parse_hotkey(text)
    canonical = format_hotkey(mods, vk)
    assert canonical == text
    assert parse_hotkey(canonical) == (mods, vk)


@pytest.mark.parametrize("text", ROUND_TRIP)
def test_display_round_trip(text: str) -> None:
    assert parse_hotkey(display_hotkey(text)) == parse_hotkey(text)


def test_format_canonical_order_and_aliases() -> None:
    assert format_hotkey(*parse_hotkey("Win + Shift + Alt + Control + Return")) == "ctrl+alt+shift+win+enter"
    assert format_hotkey(*parse_hotkey("cmd+escape")) == "win+esc"
    assert format_hotkey(*parse_hotkey("ctrl+pgdn")) == "ctrl+pagedown"
    assert format_hotkey(*parse_hotkey("ctrl+alt+num+")) == "ctrl+alt+numadd"


def test_format_all_letters_and_digits() -> None:
    for ch in "abcdefghijklmnopqrstuvwxyz0123456789":
        assert format_hotkey(MOD_CONTROL | MOD_ALT, ord(ch.upper())) == f"ctrl+alt+{ch}"


def test_format_unknown_vk() -> None:
    with pytest.raises(ValueError):
        format_hotkey(MOD_CONTROL, 0xFF)


@pytest.mark.parametrize(
    ("text", "pretty"),
    [
        ("ctrl+alt+v", "Ctrl + Alt + V"),
        ("ctrl+alt+space", "Ctrl + Alt + Space"),
        ("shift+ctrl+f5", "Ctrl + Shift + F5"),
        ("win+alt+pgup", "Alt + Win + Page Up"),
        ("ctrl+alt+/", "Ctrl + Alt + /"),
        ("ctrl+alt+num+", "Ctrl + Alt + Num +"),
        ("ctrl+alt+numpad3", "Ctrl + Alt + Num 3"),
        ("f13", "F13"),
        ("not a hotkey", "not a hotkey"),
        ("  ", ""),
    ],
)
def test_display_hotkey(text: str, pretty: str) -> None:
    assert display_hotkey(text) == pretty
