#!/usr/bin/env python3
"""Tests for the vim-style navigation keys of `bgm select`."""

import curses
from unittest import mock

from mythril_agent_bgm.commands.select import _handle_nav_key, curses_single_select


def test_g_then_g_jumps_to_first_item():
    cursor, pending = _handle_nav_key(ord("g"), 5, False)
    assert cursor is None
    assert pending is True

    cursor, pending = _handle_nav_key(ord("g"), 5, pending)
    assert cursor == 0
    assert pending is False


def test_shift_g_jumps_to_last_item():
    cursor, pending = _handle_nav_key(ord("G"), 5, False)
    assert cursor == 4
    assert pending is False


def test_g_prefix_is_dropped_when_followed_by_another_key():
    _, pending = _handle_nav_key(ord("g"), 5, False)
    assert pending is True

    cursor, pending = _handle_nav_key(ord("j"), 5, pending)
    assert cursor is None
    assert pending is False


def test_other_keys_are_not_navigation():
    for key in (ord("j"), ord("k"), ord("q"), 27):
        assert _handle_nav_key(key, 5, False) == (None, False)


def _run_keys(keys, items, current_index=0):
    """Drive the real curses loop with scripted keys and a fake screen."""
    stdscr = mock.MagicMock()
    stdscr.getmaxyx.return_value = (20, 80)
    stdscr.getch.side_effect = list(keys)
    with (
        mock.patch("mythril_agent_bgm.commands.select.curses.curs_set"),
        mock.patch("mythril_agent_bgm.commands.select.curses.use_default_colors"),
        mock.patch("mythril_agent_bgm.commands.select.curses.init_pair"),
        mock.patch("mythril_agent_bgm.commands.select.curses.color_pair", return_value=0),
    ):
        return curses_single_select(stdscr, "title", items, current_index=current_index)


def test_shift_g_moves_the_cursor_to_the_last_item():
    assert _run_keys([ord("G"), curses.KEY_ENTER], list("abcde"), 2) == 4


def test_gg_moves_the_cursor_to_the_first_item():
    assert _run_keys([ord("g"), ord("g"), curses.KEY_ENTER], list("abcde"), 2) == 0


def test_g_prefix_cancelled_by_another_key():
    assert _run_keys([ord("g"), ord("j"), curses.KEY_ENTER], list("abcde"), 2) == 3
