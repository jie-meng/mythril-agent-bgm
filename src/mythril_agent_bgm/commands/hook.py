#!/usr/bin/env python3
"""
Host hook entry points for AI BGM.
"""

import json
import os
import sys
import time
from pathlib import Path

import click

from mythril_agent_bgm.commands.integrations.zcode import has_running_subagents
from mythril_agent_bgm.commands.play import is_music_type_playing, start_background_player
from mythril_agent_bgm.commands.stop import kill_existing_player
from mythril_agent_bgm.utils.common import get_config_dir, get_lock_file, is_bgm_enabled
from mythril_agent_bgm.utils.logger import LogManager
from mythril_agent_bgm.utils.process import FileLock


def _read_stdin_payload() -> dict:
    """Read the JSON object a hook host writes to stdin.

    A human running ``bgm hook stop`` in a terminal must not block until
    Ctrl-D, and hook hosts always feed the payload through a pipe.
    """
    if sys.stdin is None or sys.stdin.isatty():
        return {}

    try:
        raw = sys.stdin.read()
    except (OSError, AttributeError, UnicodeDecodeError):
        return {}

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {}

    if isinstance(payload, dict):
        return payload
    return {}


def _has_background_tasks(payload: dict) -> bool:
    """Check whether the Stop payload reports in-flight background work.

    ``session_crons`` is deliberately ignored: a scheduled wake-up does not
    mean work is happening now, and honouring it would keep music on all night.
    """
    tasks = payload.get("background_tasks")
    return isinstance(tasks, list) and bool(tasks)


def _owner_file() -> Path:
    """File naming the host session that most recently started work music.

    Claude Code runs every session against one global player, so a session
    ending must not silence music another session is still using. The file is
    advisory: when it is missing, commands keep their previous behaviour.
    """
    return get_config_dir() / "bgm_work_owner"


def _session_id(payload: dict) -> str:
    session_id = payload.get("session_id")
    return session_id if isinstance(session_id, str) else ""


def _owner() -> str:
    try:
        return _owner_file().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _set_owner(session_id: str) -> None:
    if not session_id:
        return
    try:
        _owner_file().write_text(session_id, encoding="utf-8")
    except OSError:
        pass


def _clear_owner() -> None:
    try:
        _owner_file().unlink()
    except OSError:
        pass


def _belongs_elsewhere(session_id: str) -> bool:
    """Whether another session owns the music this payload's session sees."""
    owner = _owner()
    return bool(owner) and bool(session_id) and owner != session_id


def _waiting_file() -> Path:
    """File naming the session whose turn ended with background tasks running.

    Claude Code only holds ``idle_prompt`` back for background agents, so it
    still fires about 60 seconds into a background shell command, and its
    payload does not list background tasks. ``stop`` leaves this note for
    ``idle``.
    """
    return get_config_dir() / "bgm_background_wait"


def _is_waiting(session_id: str) -> bool:
    if not session_id:
        return False
    try:
        return _waiting_file().read_text(encoding="utf-8").strip() == session_id
    except OSError:
        return False


def _set_waiting(session_id: str) -> None:
    if not session_id:
        return
    try:
        _waiting_file().write_text(session_id, encoding="utf-8")
    except OSError:
        pass


def _clear_waiting(session_id: str) -> None:
    """Drop the note, unless another session wrote it."""
    if not _is_waiting(session_id):
        return
    try:
        _waiting_file().unlink()
    except OSError:
        pass


def _log(phase: str, session_id: str, action: str) -> None:
    """Record which hook acted, next to the daemon's own log lines."""
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] HOOK {phase} session={session_id[:8] or '-'}: {action}\n"
    try:
        with open(LogManager.get_log_file(), "a", encoding="utf-8") as log:
            log.write(line)
    except OSError:
        pass


@click.group()
def hook():
    """Entry points for host application hooks (not for direct use)."""


@hook.command()
def work():
    """Start work music for a new turn and claim its ownership."""
    if not is_bgm_enabled():
        return

    session_id = _session_id(_read_stdin_payload())
    _set_owner(session_id)
    _clear_waiting(session_id)
    _log("work", session_id, "work")
    if not is_music_type_playing("work"):
        start_background_player("work", 0)


@hook.command()
def stop():
    """Keep work music while background tasks run, otherwise play done."""
    if not is_bgm_enabled():
        return

    payload = _read_stdin_payload()
    session_id = _session_id(payload)

    if _has_background_tasks(payload):
        _set_owner(session_id)
        _set_waiting(session_id)
        _log("stop", session_id, "keep work, background tasks running")
        if not is_music_type_playing("work"):
            start_background_player("work", 0)
        return

    _clear_waiting(session_id)
    if _belongs_elsewhere(session_id):
        _log("stop", session_id, "ignored, another session owns the music")
        return

    _log("stop", session_id, "done")
    # Release ownership first: starting the player takes a while, and another
    # session may claim the music meanwhile.
    _clear_owner()
    start_background_player("done", 1)


@hook.command()
def idle():
    """Replace this session's work music with done once it goes idle.

    A session waiting for background tasks is not idle: their completion
    starts a new turn, whose own ``stop`` decides what to play.
    """
    if not is_bgm_enabled():
        return

    session_id = _session_id(_read_stdin_payload())
    if _belongs_elsewhere(session_id):
        _log("idle", session_id, "ignored, another session owns the music")
        return

    if _is_waiting(session_id):
        _log("idle", session_id, "keep work, background tasks running")
        return

    if not is_music_type_playing("work"):
        _log("idle", session_id, "ignored, work is not playing")
        return

    _log("idle", session_id, "done")
    start_background_player("done", 1)


@hook.command()
def end():
    """Stop music only when the ending session is the one playing it."""
    session_id = _session_id(_read_stdin_payload())
    if not session_id:
        return

    _clear_waiting(session_id)

    # Re-read under the same lock start/stop use: a prompt from another
    # session may have claimed the music between our read and the kill.
    with FileLock(str(get_lock_file())):
        if _owner() != session_id:
            _log("end", session_id, "ignored, not the owner")
            return
        _log("end", session_id, "stop")
        kill_existing_player()
        _clear_owner()


@hook.command("zcode-stop")
def zcode_stop():
    """Keep work music while ZCode subagents run, otherwise play done."""
    if not is_bgm_enabled():
        return

    session_id = _session_id(_read_stdin_payload()) or os.environ.get("ZCODE_SESSION_ID", "")
    if has_running_subagents(session_id):
        if not is_music_type_playing("work"):
            start_background_player("work", 0)
        return

    start_background_player("done", 1)
