#!/usr/bin/env python3
"""Tests for the bgm hook entry points."""

import json
from unittest import mock

import pytest
from click.testing import CliRunner

from mythril_agent_bgm.cli import cli
from mythril_agent_bgm.commands.hook import _read_stdin_payload, hook


class _TtyStdin:
    """Terminal stand-in: reading it would block, so it must not be read."""

    def isatty(self) -> bool:
        return True

    def read(self) -> str:
        raise AssertionError("a TTY stdin must not be read")


@pytest.fixture(autouse=True)
def _owner_dir(tmp_path, monkeypatch):
    """Keep the ownership file and lock inside the test's temporary directory."""
    monkeypatch.setattr("mythril_agent_bgm.commands.hook.get_config_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "mythril_agent_bgm.commands.hook.get_lock_file",
        lambda: tmp_path / "bgm_player.lock",
    )
    monkeypatch.setattr(
        "mythril_agent_bgm.commands.hook.LogManager.get_log_file",
        lambda: tmp_path / "bgm_player.log",
    )


def _owner_file(tmp_path):
    return tmp_path / "bgm_work_owner"


def _invoke(command, input_text=None, bgm_enabled=True, work_playing=False):
    """Invoke a hook subcommand with playback mocked; return (result, start)."""
    with (
        mock.patch(
            "mythril_agent_bgm.commands.hook.is_bgm_enabled",
            return_value=bgm_enabled,
        ),
        mock.patch(
            "mythril_agent_bgm.commands.hook.is_music_type_playing",
            return_value=work_playing,
        ),
        mock.patch("mythril_agent_bgm.commands.hook.start_background_player") as start,
    ):
        result = CliRunner().invoke(hook, command, input=input_text)
    return result, start


def _invoke_end(input_text, bgm_enabled=True):
    """Invoke ``hook end`` with both the player and playback mocked."""
    with (
        mock.patch(
            "mythril_agent_bgm.commands.hook.is_bgm_enabled",
            return_value=bgm_enabled,
        ),
        mock.patch("mythril_agent_bgm.commands.hook.kill_existing_player") as kill,
    ):
        result = CliRunner().invoke(hook, ["end"], input=input_text)
    return result, kill


def test_stop_keeps_work_while_background_tasks_run():
    payload = json.dumps({"background_tasks": [{"type": "subagent", "id": "a1"}]})
    result, start = _invoke(["stop"], input_text=payload)
    assert result.exit_code == 0
    assert result.stdout == ""
    start.assert_called_once_with("work", 0)


def test_stop_plays_done_without_background_tasks():
    result, start = _invoke(["stop"], input_text=json.dumps({"background_tasks": []}))
    assert result.exit_code == 0
    assert result.stdout == ""
    start.assert_called_once_with("done", 1)


def test_stop_ignores_session_crons():
    payload = json.dumps({"background_tasks": [], "session_crons": [{"id": "c1"}]})
    result, start = _invoke(["stop"], input_text=payload)
    assert result.exit_code == 0
    assert result.stdout == ""
    start.assert_called_once_with("done", 1)


@pytest.mark.parametrize(
    "stdin",
    [
        "",
        "not-json",
        "{}",
        "[]",
        '{"background_tasks": null}',
        '{"background_tasks": "subagent"}',
    ],
)
def test_stop_treats_unusable_input_as_no_background_tasks(stdin):
    result, start = _invoke(["stop"], input_text=stdin)
    assert result.exit_code == 0
    assert result.stdout == ""
    assert "Traceback" not in result.stderr
    start.assert_called_once_with("done", 1)


def test_read_stdin_payload_without_stdin():
    with mock.patch("mythril_agent_bgm.commands.hook.sys.stdin", None):
        assert _read_stdin_payload() == {}


def test_read_stdin_payload_on_a_terminal():
    with mock.patch("mythril_agent_bgm.commands.hook.sys.stdin", _TtyStdin()):
        assert _read_stdin_payload() == {}


def test_work_starts_work_music_and_claims_ownership(tmp_path):
    result, start = _invoke(["work"], input_text=json.dumps({"session_id": "session-a"}))
    assert result.exit_code == 0
    assert result.stdout == ""
    start.assert_called_once_with("work", 0)
    assert _owner_file(tmp_path).read_text() == "session-a"


def test_work_survives_an_unwritable_owner_file(tmp_path):
    with mock.patch("pathlib.Path.write_text", side_effect=OSError):
        result, start = _invoke(["work"], input_text=json.dumps({"session_id": "session-a"}))
    assert result.exit_code == 0
    assert result.stdout == ""
    assert "Traceback" not in result.stderr
    start.assert_called_once_with("work", 0)


def test_work_does_not_restart_track_already_playing(tmp_path):
    result, start = _invoke(
        ["work"], input_text=json.dumps({"session_id": "session-a"}), work_playing=True
    )
    assert result.exit_code == 0
    start.assert_not_called()
    assert _owner_file(tmp_path).read_text() == "session-a"


def test_stop_with_background_tasks_claims_ownership(tmp_path):
    payload = json.dumps({"session_id": "session-a", "background_tasks": [{"type": "subagent"}]})
    result, start = _invoke(["stop"], input_text=payload)
    assert result.exit_code == 0
    start.assert_called_once_with("work", 0)
    assert _owner_file(tmp_path).read_text() == "session-a"


def test_stop_leaves_another_sessions_music_alone(tmp_path):
    _owner_file(tmp_path).write_text("session-a")
    payload = json.dumps({"session_id": "session-b", "background_tasks": []})
    result, start = _invoke(["stop"], input_text=payload)
    assert result.exit_code == 0
    start.assert_not_called()
    assert _owner_file(tmp_path).read_text() == "session-a"


def test_stop_plays_done_for_the_owning_session(tmp_path):
    _owner_file(tmp_path).write_text("session-a")
    payload = json.dumps({"session_id": "session-a", "background_tasks": []})
    result, start = _invoke(["stop"], input_text=payload)
    assert result.exit_code == 0
    start.assert_called_once_with("done", 1)
    assert not _owner_file(tmp_path).exists()


def test_idle_leaves_another_sessions_music_alone(tmp_path):
    _owner_file(tmp_path).write_text("session-a")
    result, start = _invoke(
        ["idle"], input_text=json.dumps({"session_id": "session-b"}), work_playing=True
    )
    assert result.exit_code == 0
    start.assert_not_called()


WAITING_STOP = json.dumps(
    {"session_id": "session-a", "background_tasks": [{"type": "shell", "id": "b1"}]}
)
SESSION_A = json.dumps({"session_id": "session-a"})


def _invoke_idle(session="session-a"):
    return _invoke(["idle"], input_text=json.dumps({"session_id": session}), work_playing=True)


def test_idle_keeps_work_while_background_tasks_run(tmp_path):
    _invoke(["stop"], input_text=WAITING_STOP, work_playing=True)
    result, start = _invoke_idle()
    assert result.exit_code == 0
    assert result.stdout == ""
    start.assert_not_called()
    assert _owner_file(tmp_path).read_text() == "session-a"


def test_idle_plays_done_when_a_resumed_turn_never_stops():
    """An interrupted turn fires no Stop, so the idle fallback must return."""
    _invoke(["stop"], input_text=WAITING_STOP, work_playing=True)
    _invoke(["work"], input_text=SESSION_A, work_playing=True)
    _, start = _invoke_idle()
    start.assert_called_once_with("done", 1)


def test_stop_without_background_tasks_ends_the_wait(tmp_path):
    _invoke(["stop"], input_text=WAITING_STOP, work_playing=True)
    _, start = _invoke(["stop"], input_text=SESSION_A, work_playing=True)
    start.assert_called_once_with("done", 1)
    assert not (tmp_path / "bgm_background_wait").exists()


def test_end_ends_the_wait_even_without_ownership(tmp_path):
    _invoke(["stop"], input_text=WAITING_STOP, work_playing=True)
    _owner_file(tmp_path).write_text("session-b")
    _, kill = _invoke_end(SESSION_A)
    kill.assert_not_called()
    assert not (tmp_path / "bgm_background_wait").exists()


@pytest.mark.parametrize("command", ["work", "stop", "end"])
def test_other_sessions_do_not_end_the_wait(tmp_path, command):
    _invoke(["stop"], input_text=WAITING_STOP, work_playing=True)
    other = json.dumps({"session_id": "session-b"})
    if command == "end":
        _invoke_end(other)
    else:
        _invoke([command], input_text=other, work_playing=True)
    assert (tmp_path / "bgm_background_wait").read_text() == "session-a"


def test_newest_waiting_session_replaces_the_note(tmp_path):
    """The replaced session no longer owns the music, so its idle stays quiet."""
    _invoke(["stop"], input_text=WAITING_STOP, work_playing=True)
    other = json.dumps({"session_id": "session-b", "background_tasks": [{"type": "shell"}]})
    _invoke(["stop"], input_text=other, work_playing=True)
    for session in ("session-a", "session-b"):
        _, start = _invoke_idle(session)
        start.assert_not_called()


def test_stop_keeps_ownership_claimed_while_done_starts(tmp_path):
    _owner_file(tmp_path).write_text("session-a")
    with (
        mock.patch("mythril_agent_bgm.commands.hook.is_bgm_enabled", return_value=True),
        mock.patch(
            "mythril_agent_bgm.commands.hook.start_background_player",
            side_effect=lambda *_: _owner_file(tmp_path).write_text("session-b"),
        ),
    ):
        CliRunner().invoke(hook, ["stop"], input=SESSION_A)
    assert _owner_file(tmp_path).read_text() == "session-b"


def test_hooks_log_what_they_decided(tmp_path):
    first = json.dumps({"session_id": "aaaaaaaa-1111"})
    waiting = json.dumps({"session_id": "aaaaaaaa-1111", "background_tasks": [{"type": "shell"}]})
    second = json.dumps({"session_id": "bbbbbbbb-2222"})
    _invoke(["work"], input_text=first)
    _invoke(["stop"], input_text=waiting, work_playing=True)
    _invoke(["idle"], input_text=first, work_playing=True)
    _invoke(["stop"], input_text=second, work_playing=True)
    _invoke(["idle"], input_text=second, work_playing=True)
    _invoke_end(second)
    _invoke(["stop"], input_text=first, work_playing=True)
    _invoke(["idle"], input_text=first, work_playing=False)
    _invoke(["idle"], input_text=first, work_playing=True)
    _invoke(["work"], input_text=first)
    _invoke_end(first)
    lines = (tmp_path / "bgm_player.log").read_text().splitlines()
    assert [line.split("] HOOK ", 1)[1] for line in lines] == [
        "work session=aaaaaaaa: work",
        "stop session=aaaaaaaa: keep work, background tasks running",
        "idle session=aaaaaaaa: keep work, background tasks running",
        "stop session=bbbbbbbb: ignored, another session owns the music",
        "idle session=bbbbbbbb: ignored, another session owns the music",
        "end session=bbbbbbbb: ignored, not the owner",
        "stop session=aaaaaaaa: done",
        "idle session=aaaaaaaa: ignored, work is not playing",
        "idle session=aaaaaaaa: done",
        "work session=aaaaaaaa: work",
        "end session=aaaaaaaa: stop",
    ]


def test_hooks_survive_an_unwritable_log(tmp_path):
    (tmp_path / "bgm_player.log").mkdir()
    result, start = _invoke(["stop"], input_text=SESSION_A)
    assert result.exit_code == 0
    assert result.stdout == ""
    start.assert_called_once_with("done", 1)


def test_end_stops_music_for_the_owning_session(tmp_path):
    _owner_file(tmp_path).write_text("session-a")
    result, kill = _invoke_end(json.dumps({"session_id": "session-a"}))
    assert result.exit_code == 0
    assert result.stdout == ""
    kill.assert_called_once_with()
    assert not _owner_file(tmp_path).exists()


def test_end_stops_music_even_when_bgm_is_disabled(tmp_path):
    """Ending a session must not leave a daemon looping after ``bgm disable``."""
    _owner_file(tmp_path).write_text("session-a")
    result, kill = _invoke_end(json.dumps({"session_id": "session-a"}), bgm_enabled=False)
    assert result.exit_code == 0
    kill.assert_called_once_with()
    assert not _owner_file(tmp_path).exists()


def test_end_leaves_another_sessions_owner_untouched(tmp_path):
    _owner_file(tmp_path).write_text("session-a")
    result, kill = _invoke_end(json.dumps({"session_id": "session-b"}))
    assert result.exit_code == 0
    kill.assert_not_called()
    assert _owner_file(tmp_path).read_text() == "session-a"


def test_end_without_an_owner_does_nothing(tmp_path):
    result, kill = _invoke_end(json.dumps({"session_id": "session-a"}))
    assert result.exit_code == 0
    kill.assert_not_called()
    assert not _owner_file(tmp_path).exists()


def test_idle_plays_done_while_work_is_playing():
    result, start = _invoke(["idle"], work_playing=True)
    assert result.exit_code == 0
    assert result.stdout == ""
    start.assert_called_once_with("done", 1)


def test_idle_leaves_other_states_untouched():
    result, start = _invoke(["idle"], work_playing=False)
    assert result.exit_code == 0
    assert result.stdout == ""
    start.assert_not_called()


@pytest.mark.parametrize("command", [["stop"], ["idle"], ["work"]])
def test_disabled_bgm_does_nothing(command):
    result, start = _invoke(
        command,
        input_text=json.dumps({"background_tasks": [{"id": "a1"}]}),
        bgm_enabled=False,
        work_playing=True,
    )
    assert result.exit_code == 0
    assert result.stdout == ""
    start.assert_not_called()


def test_cli_registers_hook():
    assert cli.commands["hook"] is hook


def test_hook_help_lists_phases():
    with mock.patch("mythril_agent_bgm.cli.ensure_user_config_dir"):
        result = CliRunner().invoke(cli, ["hook", "--help"])
    assert result.exit_code == 0
    for name in ("work", "stop", "idle", "end"):
        assert f"\n  {name} " in result.stdout


def _invoke_zcode_stop(input_text, running, work_playing=False, env=None, bgm_enabled=True):
    """Invoke ``hook zcode-stop`` with the subagent probe and playback mocked."""
    with (
        mock.patch("mythril_agent_bgm.commands.hook.is_bgm_enabled", return_value=bgm_enabled),
        mock.patch(
            "mythril_agent_bgm.commands.hook.has_running_subagents", return_value=running
        ) as probe,
        mock.patch(
            "mythril_agent_bgm.commands.hook.is_music_type_playing",
            return_value=work_playing,
        ),
        mock.patch("mythril_agent_bgm.commands.hook.start_background_player") as start,
    ):
        result = CliRunner().invoke(hook, ["zcode-stop"], input=input_text, env=env or {})
    return result, probe, start


ZCODE_PAYLOAD = json.dumps({"session_id": "sess_main", "hook_event_name": "Stop"})


def test_zcode_stop_plays_done_without_subagents():
    result, probe, start = _invoke_zcode_stop(ZCODE_PAYLOAD, running=False)
    assert result.exit_code == 0
    probe.assert_called_once_with("sess_main")
    start.assert_called_once_with("done", 1)


def test_zcode_stop_keeps_work_while_subagents_run():
    result, _, start = _invoke_zcode_stop(ZCODE_PAYLOAD, running=True)
    assert result.exit_code == 0
    start.assert_called_once_with("work", 0)


def test_zcode_stop_does_not_restart_playing_work():
    result, _, start = _invoke_zcode_stop(ZCODE_PAYLOAD, running=True, work_playing=True)
    assert result.exit_code == 0
    start.assert_not_called()


def test_zcode_stop_falls_back_to_session_env():
    result, probe, start = _invoke_zcode_stop(
        "not json", running=True, env={"ZCODE_SESSION_ID": "sess_env"}
    )
    assert result.exit_code == 0
    probe.assert_called_once_with("sess_env")
    start.assert_called_once_with("work", 0)


def test_zcode_stop_leaves_claude_owner_untouched(tmp_path):
    _owner_file(tmp_path).write_text("claude-session", encoding="utf-8")
    result, _, start = _invoke_zcode_stop(ZCODE_PAYLOAD, running=False)
    assert result.exit_code == 0
    start.assert_called_once_with("done", 1)
    assert _owner_file(tmp_path).read_text(encoding="utf-8") == "claude-session"


def test_zcode_stop_noop_when_disabled():
    result, probe, start = _invoke_zcode_stop(ZCODE_PAYLOAD, running=True, bgm_enabled=False)
    assert result.exit_code == 0
    probe.assert_not_called()
    start.assert_not_called()
