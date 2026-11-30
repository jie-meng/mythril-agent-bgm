#!/usr/bin/env python3
"""Tests for the bgm disable command."""

import os
import signal
import subprocess
import time
from pathlib import Path
from unittest import mock

import pytest
from click.testing import CliRunner

from mythril_agent_bgm.commands.disable import disable
from mythril_agent_bgm.utils.common import is_bgm_enabled
from mythril_agent_bgm.utils.platform_utils import is_windows


def _invoke_disable(tmp_path: Path):
    with (
        mock.patch("mythril_agent_bgm.utils.common.get_config_dir", return_value=tmp_path),
        mock.patch(
            "mythril_agent_bgm.commands.stop._kill_all_daemon_processes", return_value=False
        ),
    ):
        result = CliRunner().invoke(disable)
        enabled = is_bgm_enabled()
    return result, enabled


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _spawn_detached_player() -> int:
    # Orphan the sleeper like the real daemon, so init reaps it instead of leaving a zombie.
    out = subprocess.run(
        ["sh", "-c", "sleep 60 >/dev/null 2>&1 & echo $!"], capture_output=True, text=True
    )
    return int(out.stdout.strip())


@pytest.mark.skipif(is_windows(), reason="spawns the fake player with sh")
def test_disable_stops_running_player(tmp_path):
    pid = _spawn_detached_player()
    pid_file = tmp_path / "bgm_player.pid"
    pid_file.write_text(str(pid), encoding="utf-8")
    try:
        result, enabled = _invoke_disable(tmp_path)
        assert result.exit_code == 0, result.output
        deadline = time.time() + 5
        while _alive(pid) and time.time() < deadline:
            time.sleep(0.05)
        assert not _alive(pid)
        assert not pid_file.exists()
        assert not enabled
        assert "Stopped BGM player" in result.output
    finally:
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)


def test_disable_without_player_only_switches_off(tmp_path):
    result, enabled = _invoke_disable(tmp_path)
    assert result.exit_code == 0, result.output
    assert not enabled
    assert result.output.strip() == "bgm: disabled"


def test_disable_switches_off_before_stopping(tmp_path):
    enabled_at_kill = []
    with (
        mock.patch("mythril_agent_bgm.utils.common.get_config_dir", return_value=tmp_path),
        mock.patch(
            "mythril_agent_bgm.commands.disable.kill_existing_player",
            side_effect=lambda: enabled_at_kill.append(is_bgm_enabled()) or True,
        ),
    ):
        result = CliRunner().invoke(disable)
    assert result.exit_code == 0, result.output
    assert enabled_at_kill == [False]
