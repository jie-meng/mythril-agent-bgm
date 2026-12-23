#!/usr/bin/env python3
"""Behavior tests for the generated OpenCode BGM plugin, driven under Node."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

from mythril_agent_bgm.commands.integrations.opencode import OpenCodeIntegration

NODE = shutil.which("node")
HARNESS = Path(__file__).with_name("opencode_plugin_harness.mjs")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or NODE is None,
    reason="plugin harness needs Node and a POSIX fake bgm executable",
)

PROJECT = "/work/proj"
OTHER = "/work/other"
STALE_MS = 10 * 60 * 1000

# Like the real `bgm play`, asking for work music that is already playing changes
# nothing, so the log lists what the user hears; "$BGM_LOG.raw" has every launch.
FAKE_BGM = """#!/bin/sh
printf '%s\\n' "$*" >> "$BGM_LOG.raw"
if [ "$*" = "play work 0" ] && [ "$(tail -n 1 "$BGM_LOG" 2>/dev/null)" = "$*" ]; then
  exit 0
fi
printf '%s\\n' "$*" >> "$BGM_LOG"
"""


def created(session_id: str, parent_id: str = "", directory: str = PROJECT) -> Dict[str, Any]:
    data: Dict[str, Any] = {"sessionID": session_id, "location": {"directory": directory}}
    if parent_id:
        data["parentID"] = parent_id
    return {"type": "session.created", "data": data}


def enqueued(session_id: str, directory: str = PROJECT) -> Dict[str, Any]:
    return {
        "type": "session.inbox.enqueued",
        "location": {"directory": directory},
        "data": {"sessionID": session_id, "item": {"type": "user"}},
    }


def started(session_id: str) -> Dict[str, Any]:
    return {"type": "session.execution.started", "data": {"sessionID": session_id}}


def status(session_id: str, value: str) -> Dict[str, Any]:
    return {
        "type": "session.status",
        "location": {"directory": PROJECT},
        "data": {"sessionID": session_id, "status": {"type": value}},
    }


def idle(session_id: str) -> Dict[str, Any]:
    return {
        "type": "session.idle",
        "location": {"directory": PROJECT},
        "data": {"sessionID": session_id},
    }


def deleted(session_id: str) -> Dict[str, Any]:
    return {
        "type": "session.deleted",
        "location": {"directory": PROJECT},
        "data": {"sessionID": session_id},
    }


def permission(kind: str, session_id: str) -> Dict[str, Any]:
    return {
        "type": kind,
        "location": {"directory": PROJECT},
        "data": {"sessionID": session_id},
    }


SCENARIOS: Dict[str, List[Dict[str, Any]]] = {
    # SC1: a second main session in the same directory still drives the music.
    "second_main_session": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"expect": ["play work 0"]},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play done"]},
        {"push": created("S2")},
        {"push": started("S2")},
        {"expect": ["play work 0", "play done", "play work 0"]},
        {"push": idle("S2")},
        {"expect": ["play work 0", "play done", "play work 0", "play done"]},
    ],
    # SC1 fallback: session.created can be missed; adopt on the user inbox item.
    "missed_session_created": [
        {"push": enqueued("S1")},
        {"expect": ["play work 0"]},
        {"push": started("S1")},
        {"expect": ["play work 0"]},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play done"]},
    ],
    # SC2: concurrent main sessions play work once and only done when all idle.
    "concurrent_sessions": [
        {"push": created("S1")},
        {"push": enqueued("S1")},
        {"expect": ["play work 0"]},
        {"push": created("S2")},
        {"push": status("S2", "busy")},
        {"expect": ["play work 0"]},
        {"push": status("S1", "idle")},
        {"expect": ["play work 0"], "settle": 250},
        {"push": idle("S2")},
        {"expect": ["play work 0", "play done"]},
    ],
    # SC2 filters: subagent sessions and other directories never start music.
    "ignores_subagents_and_other_locations": [
        {"push": created("S1")},
        {"push": created("SUB", parent_id="S1")},
        {"push": enqueued("SUB")},
        {"push": started("SUB")},
        {"push": idle("SUB")},
        {"push": created("X", directory=OTHER)},
        {"push": enqueued("X", directory=OTHER)},
        {"push": started("X")},
        {"push": idle("X")},
        {"expect": [], "settle": 200},
        {"push": started("S1")},
        {"expect": ["play work 0"]},
        {"push": idle("SUB")},
        {"push": idle("X")},
        {"expect": ["play work 0"], "settle": 250},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play done"]},
    ],
    # A subagent outliving the main turn keeps work music; the main session it
    # wakes keeps the same track, and done plays once everything is idle.
    "subagent_outlives_main_turn": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": created("SUB", parent_id="S1")},
        {"push": started("SUB")},
        {"push": idle("S1")},
        {"expect": ["play work 0"], "settle": 300},
        {"push": idle("SUB")},
        {"push": started("S1")},
        {"expect": ["play work 0"], "settle": 2500},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play done"]},
    ],
    # Done waits for the last subagent, and still plays if nothing wakes up.
    "last_subagent_ends_without_wake": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": created("SUB1", parent_id="S1")},
        {"push": created("SUB2", parent_id="S1")},
        {"push": started("SUB1")},
        {"push": status("SUB2", "busy")},
        {"push": idle("S1")},
        {"push": idle("SUB1")},
        {"expect": ["play work 0"], "settle": 2500},
        {"push": status("SUB2", "idle")},
        {"expect": ["play work 0"], "settle": 300},
        {"expect": ["play work 0", "play done"]},
    ],
    # A subagent that never reports its end is released without a new event.
    "stuck_subagent_released": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": created("SUB", parent_id="S1")},
        {"push": started("SUB")},
        {"push": idle("S1")},
        {"advance": STALE_MS - 60_000},
        {"push": {"type": "session.tool.called", "data": {"sessionID": "SUB"}}},
        {"advance": 120_000},
        {"expect": ["play work 0"], "settle": 250},
        {"advance": STALE_MS},
        {"expect": ["play work 0", "play done"]},
    ],
    # The timer must not release a main session that is merely silent.
    "silent_main_session_not_swept": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"expect": ["play work 0"]},
        {"advance": STALE_MS + 60_000},
        {"expect": ["play work 0"], "settle": 250},
    ],
    # A main session that resumes after a long silence is still working.
    "silent_main_resumes_before_subagent_ends": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"expect": ["play work 0"]},
        {"advance": STALE_MS + 60_000},
        {"push": {"type": "session.tool.success", "data": {"sessionID": "S1"}}},
        {"push": created("SUB", parent_id="S1")},
        {"push": started("SUB")},
        {"push": idle("SUB")},
        {"expect": ["play work 0"], "settle": 2500},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play done"]},
    ],
    # Waiting on an active subagent does not make the main session stale.
    "main_waits_long_on_active_subagent": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": created("SUB", parent_id="S1")},
        {"push": started("SUB")},
        {"advance": STALE_MS - 60_000},
        {"push": {"type": "session.tool.called", "data": {"sessionID": "SUB"}}},
        {"advance": 120_000},
        {"push": idle("SUB")},
        {"expect": ["play work 0"], "settle": 2500},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play done"]},
    ],
    # A stuck main session does not block done when a subagent ends last.
    "stuck_main_released_when_subagent_ends": [
        {"push": created("GHOST")},
        {"push": started("GHOST")},
        {"advance": STALE_MS - 60_000},
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": created("SUB", parent_id="S1")},
        {"push": started("SUB")},
        {"push": idle("S1")},
        {"advance": 120_000},
        {"push": idle("SUB")},
        {"expect": ["play work 0"], "settle": 300},
        {"expect": ["play work 0", "play done"]},
    ],
    # Deleting the main session also releases nested subagents.
    "deleted_main_with_nested_subagent": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": created("SUB", parent_id="S1")},
        {"push": created("NESTED", parent_id="SUB")},
        {"push": started("NESTED")},
        {"expect": ["play work 0"]},
        {"push": deleted("S1")},
        {"expect": ["play work 0", "stop"]},
    ],
    # Deleting the main session stops the music even with a subagent running.
    "deleted_main_with_subagent": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": created("SUB", parent_id="S1")},
        {"push": started("SUB")},
        {"expect": ["play work 0"]},
        {"push": deleted("S1")},
        {"expect": ["play work 0", "stop"]},
        {"push": deleted("SUB")},
        {"expect": ["play work 0", "stop"], "settle": 2500},
    ],
    # Deleting one session does not cut the music of another working session.
    "deleted_session": [
        {"push": created("S1")},
        {"push": created("S2")},
        {"push": started("S1")},
        {"push": started("S2")},
        {"expect": ["play work 0"]},
        {"push": deleted("S1")},
        {"expect": ["play work 0"], "settle": 250},
        {
            "push": {
                "type": "session.deleted",
                "location": {"directory": PROJECT},
                "data": {"info": {"id": "S2"}},
            }
        },
        {"expect": ["play work 0", "stop"]},
    ],
    # A second session that only enqueues a user item must still join
    # workingSessions, or the first session's idle plays done too early.
    "inbox_only_second_session": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"expect": ["play work 0"]},
        {"push": created("S2")},
        {"push": enqueued("S2")},
        {"expect": ["play work 0"]},
        {"push": idle("S1")},
        {"expect": ["play work 0"], "settle": 250},
        {"push": idle("S2")},
        {"expect": ["play work 0", "play done"]},
    ],
    # A session OpenCode left busy without a terminal event must not hold the
    # music forever: after STALE_MS of silence it stops counting as working.
    "stale_session_released_on_idle": [
        {"push": created("GHOST")},
        {"push": started("GHOST")},
        {"expect": ["play work 0"]},
        {"advance": STALE_MS + 1000},
        {"external": "play done"},
        {"push": created("S1")},
        {"push": started("S1")},
        {"expect": ["play work 0", "play done", "play work 0"]},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play done", "play work 0", "play done"]},
    ],
    "stale_session_released_on_next_work": [
        {"push": created("GHOST")},
        {"push": started("GHOST")},
        {"expect": ["play work 0"]},
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": idle("S1")},
        {"expect": ["play work 0"], "settle": 250},
        {"advance": STALE_MS + 1000},
        {"external": "play done"},
        {"push": enqueued("S1")},
        {"expect": ["play work 0", "play done", "play work 0"]},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play done", "play work 0", "play done"]},
    ],
    # The stuck session itself being resumed must also play work again.
    "stale_session_resumed_itself": [
        {"push": created("GHOST")},
        {"push": started("GHOST")},
        {"expect": ["play work 0"]},
        {"advance": STALE_MS + 1000},
        {"external": "play done"},
        {"push": enqueued("GHOST")},
        {"expect": ["play work 0", "play done", "play work 0"]},
        {"push": idle("GHOST")},
        {"expect": ["play work 0", "play done", "play work 0", "play done"]},
    ],
    # The same without a user prompt: only the execution event arrives.
    "stale_session_resumed_by_execution": [
        {"push": created("GHOST")},
        {"push": started("GHOST")},
        {"expect": ["play work 0"]},
        {"advance": STALE_MS + 1000},
        {"external": "play done"},
        {"push": started("GHOST")},
        {"expect": ["play work 0", "play done", "play work 0"]},
        {"push": idle("GHOST")},
        {"expect": ["play work 0", "play done", "play work 0", "play done"]},
    ],
    # A long permission wait does not drop the session once it resumes.
    "long_permission_wait_keeps_session": [
        {"push": created("S1")},
        {"push": created("S2")},
        {"push": started("S1")},
        {"expect": ["play work 0"]},
        {"push": permission("permission.asked", "S1")},
        {"expect": ["play work 0", "play notification 0"]},
        {"advance": STALE_MS + 60_000},
        {"push": permission("permission.replied", "S1")},
        {"expect": ["play work 0", "play notification 0", "play work 0"]},
        {"push": started("S2")},
        {"push": idle("S2")},
        {"expect": ["play work 0", "play notification 0", "play work 0"], "settle": 250},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play notification 0", "play work 0", "play done"]},
    ],
    # Any event of a working session keeps it alive past STALE_MS.
    "active_session_not_stale": [
        {"push": created("S1")},
        {"push": created("S2")},
        {"push": started("S1")},
        {"push": started("S2")},
        {"expect": ["play work 0"]},
        {"advance": STALE_MS - 60_000},
        {"push": {"type": "session.tool.called", "data": {"sessionID": "S2"}}},
        {"advance": 120_000},
        {"push": idle("S1")},
        {"expect": ["play work 0"], "settle": 250},
        {"push": idle("S2")},
        {"expect": ["play work 0", "play done"]},
    ],
    # Another tool can stop the music while a subagent keeps this directory busy;
    # every new prompt must bring it back.
    "prompt_restarts_music_stopped_during_subagent": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": created("SUB", parent_id="S1")},
        {"push": started("SUB")},
        {"push": idle("S1")},
        {"expect": ["play work 0"], "settle": 300},
        {"external": "play done"},
        {"push": {"type": "session.tool.called", "data": {"sessionID": "SUB"}}},
        {"expect": ["play work 0", "play done"], "settle": 250},
        {"advance": 60_000},
        {"push": enqueued("S1")},
        {"push": started("S1")},
        {"expect": ["play work 0", "play done", "play work 0"]},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play done", "play work 0"], "settle": 250},
        {"external": "play done"},
        {"push": created("S2")},
        {"push": started("S2")},
        {"expect": ["play work 0", "play done", "play work 0", "play done", "play work 0"]},
    ],
    # Subagents never bring the music back by themselves.
    "subagent_does_not_restart_stopped_music": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": created("SUB1", parent_id="S1")},
        {"push": started("SUB1")},
        {"push": idle("S1")},
        {"expect": ["play work 0"], "settle": 300},
        {"external": "play done"},
        {"push": created("SUB2", parent_id="S1")},
        {"push": started("SUB2")},
        {"push": status("SUB2", "busy")},
        {"push": idle("SUB2")},
        {"expect": ["play work 0", "play done"], "settle": 300},
    ],
    # Repeated events within one turn must not launch bgm again and again.
    "one_launch_per_turn": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": status("S1", "busy")},
        {"push": status("S1", "busy")},
        {"push": status("S1", "busy")},
        {"expect": ["play work 0"]},
        {"launches": 1},
    ],
    # The same holds for a prompt queued while its own session is still working.
    "prompt_restarts_music_stopped_mid_turn": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"expect": ["play work 0"]},
        {"external": "play done"},
        {"push": enqueued("S1")},
        {"expect": ["play work 0", "play done", "play work 0"]},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play done", "play work 0", "play done"]},
    ],
    # The main session woken by its last subagent also starts a new turn.
    "wake_restarts_music_stopped_during_subagent": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"push": created("SUB", parent_id="S1")},
        {"push": started("SUB")},
        {"push": idle("S1")},
        {"expect": ["play work 0"], "settle": 300},
        {"external": "play done"},
        {"push": idle("SUB")},
        {"push": started("S1")},
        {"expect": ["play work 0", "play done", "play work 0"], "settle": 2500},
        {"push": idle("S1")},
        {"expect": ["play work 0", "play done", "play work 0", "play done"]},
    ],
    "permission_pauses_and_resumes": [
        {"push": created("S1")},
        {"push": started("S1")},
        {"expect": ["play work 0"]},
        {"push": permission("permission.asked", "S1")},
        {"expect": ["play work 0", "play notification 0"]},
        {"push": permission("permission.replied", "S1")},
        {"expect": ["play work 0", "play notification 0", "play work 0"]},
        {"push": idle("S1")},
        {
            "expect": [
                "play work 0",
                "play notification 0",
                "play work 0",
                "play done",
            ]
        },
    ],
}


@pytest.mark.parametrize("name,steps", SCENARIOS.items())
def test_opencode_plugin_scenario(name: str, steps: List[Dict[str, Any]], tmp_path: Path) -> None:
    fake_bgm = tmp_path / "fake-bgm"
    log_path = tmp_path / "calls.log"
    fake_bgm.write_text(FAKE_BGM, encoding="utf-8")
    fake_bgm.chmod(0o755)

    plugin_path = tmp_path / "plugin.mjs"
    plugin_path.write_text(OpenCodeIntegration._generate_plugin(str(fake_bgm)), encoding="utf-8")
    steps_path = tmp_path / "steps.json"
    steps_path.write_text(json.dumps(steps), encoding="utf-8")

    env = dict(os.environ, BGM_LOG=str(log_path))
    result = subprocess.run(
        [NODE, str(HARNESS), plugin_path.as_uri(), str(steps_path)],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0, f"[{name}] {result.stderr}"


def test_generated_plugin_syntax_with_windows_path(tmp_path: Path) -> None:
    plugin_path = tmp_path / "plugin.mjs"
    plugin_path.write_text(
        OpenCodeIntegration._generate_plugin(r"C:\Users\foo\bgm.cmd"), encoding="utf-8"
    )
    result = subprocess.run(
        [NODE, "--check", str(plugin_path)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
