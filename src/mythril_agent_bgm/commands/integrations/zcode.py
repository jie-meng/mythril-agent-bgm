#!/usr/bin/env python3
"""
ZCode integration for AI BGM.

ZCode stores hooks in ``~/.zcode/cli/config.json`` under a top-level
``hooks`` object shaped as::

    { "enabled": true, "events": { "<Event>": [ { "matcher": "...", "hooks": [...] } ] } }

Configuration-file hooks only run when ``hooks.enabled`` is true, so setup
sets it. ZCode supports exactly seven events (``SessionStart``,
``UserPromptSubmit``, ``PreToolUse``, ``PermissionRequest``, ``PostToolUse``,
``PostToolUseFailure``, ``Stop``) - there is no ``SessionEnd`` and no
``Notification``.

Hook commands are written with the absolute path of the ``bgm`` executable
(resolved via ``shutil.which``, then ``sys.argv[0]``, at setup time; the bare
name is kept only when neither yields a usable absolute path). ZCode 3.17.1
runs hooks with a sanitized PATH (homebrew + system + its bundled tools) that
has no pyenv shims, so a bare ``bgm`` fails with exit 127 (command not found)
and no music plays.

ZCode's ``Stop`` fires when the main turn ends, while background subagents
may still be working, and its payload carries no list of background tasks.
ZCode keeps a status record per subagent under ``~/.zcode/cli/agents``, so
``bgm hook zcode-stop`` keeps work music while a subagent of the session is
still marked running (see ``has_running_subagents``). When the
child finishes, ZCode runs a follow-up main turn whose ``Stop`` plays done.

Reference: the ``zcode-configuration-guide`` and ``diagnosing-hooks`` skills
shipped with the ZCode client.
"""

import json
import re
import shlex
import shutil
import sys
import time
from pathlib import Path
from typing import Dict, List, Tuple

from mythril_agent_bgm.commands.integrations import AIToolIntegration


def _bgm_path() -> str:
    """Resolve the executable embedded in ZCode hook commands.

    ``which`` is the normal case, but only an absolute result is usable: a
    relative PATH entry would bake a cwd-relative command into the hook.
    When setup was itself launched by absolute path under a sanitized PATH
    (``/abs/bin/bgm setup``), ``sys.argv[0]`` still carries that absolute
    path, so a rerun never downgrades an existing absolute hook back to a
    bare command. ``argv[0]`` is only trusted when it is absolute and looks
    like bgm, so a non-bgm entry point (e.g. the local ``main.py``) is never
    embedded.
    """
    which_path = shutil.which("bgm")
    if which_path and Path(which_path).is_absolute():
        return which_path

    argv0 = sys.argv[0] if sys.argv else ""
    if argv0 and Path(argv0).is_absolute() and Path(argv0).stem.lower().startswith("bgm"):
        return argv0

    return "bgm"


def _bgm_command(*args: str) -> str:
    """Build a bgm hook command using the absolute executable path."""
    return " ".join([shlex.quote(_bgm_path()), *args])


#: A "running" record older than this is a leftover from a crashed host, not
#: live work. ZCode rewrites the record when an agent starts or is resumed.
RUNNING_SUBAGENT_MAX_AGE_SECONDS = 12 * 60 * 60

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def zcode_agents_dir() -> Path:
    """Directory where ZCode keeps one folder per subagent, grouped by parent session."""
    return Path.home() / ".zcode" / "cli" / "agents"


def _subagent_records(session_id: str, now: float) -> List[Tuple[str, bool]]:
    """``(child session id, is running)`` for each subagent ``session_id`` spawned."""
    if not _SESSION_ID_RE.fullmatch(session_id):
        return []

    records: List[Tuple[str, bool]] = []
    for metadata_file in (zcode_agents_dir() / session_id).glob("*/metadata.json"):
        try:
            age = now - metadata_file.stat().st_mtime
            metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(metadata, dict):
            continue
        child = metadata.get("childSessionId")
        running = metadata.get("status") == "running" and age <= RUNNING_SUBAGENT_MAX_AGE_SECONDS
        records.append((child if isinstance(child, str) else "", running))
    return records


def has_running_subagents(session_id: str) -> bool:
    """Whether a subagent spawned by ``session_id`` (or by its subagents) still runs.

    ZCode writes ``metadata.json`` with status ``running`` when a subagent starts
    or resumes and ``completed`` / ``failed`` / ``stopped`` when it ends. The
    files are private to ZCode, so anything unreadable counts as "not running"
    and the caller falls back to playing done.
    """
    now = time.time()
    pending = [session_id]
    seen = set()
    while pending:
        current = pending.pop()
        if not current or current in seen:
            continue
        seen.add(current)
        for child, running in _subagent_records(current, now):
            if running:
                return True
            pending.append(child)
    return False


class ZcodeIntegration(AIToolIntegration):
    """Integration for ZCode."""

    def get_tool_info(self) -> Tuple[str, str]:
        """Get ZCode tool information."""
        return ("zcode", "ZCode")

    def get_settings_path(self) -> Path:
        """Get ZCode settings path."""
        return Path.home() / ".zcode" / "cli" / "config.json"

    def setup_hooks(self, settings: dict) -> dict:
        """
        Setup ZCode hooks.

        Configures hooks for:
        - UserPromptSubmit: Start work music
        - Stop: Keep work music while subagents of the session still run,
          otherwise play done
        - PermissionRequest: Play notification music
        - PostToolUse: Switch back to work music once the user answers a
          permission prompt. ``bgm play work 0`` is idempotent (a no-op while
          work music is already playing), so hooking it on a frequent event
          never restarts the current track.

        ZCode has no session-end event, so playback is not stopped when the
        session closes.

        Args:
            settings: Existing settings dictionary

        Returns:
            Updated settings dictionary
        """
        hooks = settings.setdefault("hooks", {})
        # Configuration-file hooks are skipped unless explicitly enabled.
        hooks["enabled"] = True
        events = hooks.setdefault("events", {})
        events.update(self._bgm_events())
        return settings

    def cleanup_hooks(self, settings: dict) -> dict:
        """Remove BGM hooks from ZCode settings."""
        hooks = settings.get("hooks", {})
        events = hooks.get("events", {})
        for event in self._bgm_events():
            events.pop(event, None)
        if not events:
            hooks.pop("events", None)
            hooks.pop("enabled", None)
        if not hooks:
            settings.pop("hooks", None)
        return settings

    @staticmethod
    def _bgm_events() -> Dict[str, List[dict]]:
        """Build the BGM hook matchers keyed by ZCode event name."""

        def entry(command: str) -> List[dict]:
            return [{"hooks": [{"type": "command", "command": command}]}]

        return {
            "UserPromptSubmit": entry(_bgm_command("play", "work", "0")),
            "Stop": entry(_bgm_command("hook", "zcode-stop")),
            "PermissionRequest": entry(_bgm_command("play", "notification", "0")),
            "PostToolUse": entry(_bgm_command("play", "work", "0")),
        }
