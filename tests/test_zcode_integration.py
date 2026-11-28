#!/usr/bin/env python3
"""Tests for the ZCode AI tool integration."""

import json
import os
import time
from pathlib import Path
from unittest import mock

import pytest
from click.testing import CliRunner

from mythril_agent_bgm.commands.hook import hook
from mythril_agent_bgm.commands.integrations.registry import IntegrationRegistry
from mythril_agent_bgm.commands.integrations.zcode import (
    RUNNING_SUBAGENT_MAX_AGE_SECONDS,
    ZcodeIntegration,
    has_running_subagents,
)

#: Deterministic stand-in for the bgm executable; hook commands are built
#: from ``shutil.which("bgm")``, which would otherwise leak the developer
#: machine's real path into assertions.
FAKE_BGM = "/fake/bin/bgm"


@pytest.fixture(autouse=True)
def _patch_bgm_which():
    """Resolve bgm to a fixed absolute path for every test in this module."""
    with mock.patch(
        "mythril_agent_bgm.commands.integrations.zcode.shutil.which",
        return_value=FAKE_BGM,
    ):
        yield


@pytest.fixture
def fake_home(tmp_path: Path) -> Path:
    """A fake home directory with a .zcode/cli config root."""
    zcode_dir = tmp_path / ".zcode" / "cli"
    zcode_dir.mkdir(parents=True)
    return tmp_path


@pytest.fixture
def patched_home(fake_home: Path):
    return mock.patch(
        "mythril_agent_bgm.commands.integrations.zcode.Path.home",
        return_value=fake_home,
    )


def _settings_path(fake_home: Path) -> Path:
    return fake_home / ".zcode" / "cli" / "config.json"


def _write_config(fake_home: Path, hooks: dict) -> None:
    _settings_path(fake_home).write_text(json.dumps({"hooks": hooks}), encoding="utf-8")


def _read_config(fake_home: Path) -> dict:
    return json.loads(_settings_path(fake_home).read_text(encoding="utf-8"))


def test_tool_info():
    assert ZcodeIntegration().get_tool_info() == ("zcode", "ZCode")


def test_settings_path_under_zcode_cli(patched_home):
    with patched_home:
        assert ZcodeIntegration().get_settings_path() == (
            Path.home() / ".zcode" / "cli" / "config.json"
        )


def test_config_dir_is_zcode_cli(patched_home):
    with patched_home:
        assert ZcodeIntegration().get_config_dir() == Path.home() / ".zcode" / "cli"


def test_setup_adds_all_hooks(fake_home: Path, patched_home):
    with patched_home:
        ok, _ = ZcodeIntegration().perform_setup()
        assert ok
        hooks = _read_config(fake_home)["hooks"]

    # Configuration-file hooks are skipped by ZCode unless enabled.
    assert hooks["enabled"] is True
    events = hooks["events"]
    assert events["UserPromptSubmit"][0]["hooks"][0]["command"] == f"{FAKE_BGM} play work 0"
    assert events["Stop"][0]["hooks"][0]["command"] == f"{FAKE_BGM} hook zcode-stop"
    assert (
        events["PermissionRequest"][0]["hooks"][0]["command"] == f"{FAKE_BGM} play notification 0"
    )
    assert events["PostToolUse"][0]["hooks"][0]["command"] == f"{FAKE_BGM} play work 0"


def test_setup_keeps_other_settings_and_events(fake_home: Path, patched_home):
    _write_config(
        fake_home,
        {
            "enabled": True,
            "events": {"SessionStart": [{"hooks": [{"type": "command", "command": "x"}]}]},
        },
    )
    path = _settings_path(fake_home)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["mcp"] = {"servers": {}}
    path.write_text(json.dumps(raw), encoding="utf-8")

    with patched_home:
        ok, _ = ZcodeIntegration().perform_setup()
        assert ok
        settings = _read_config(fake_home)

    assert settings["mcp"] == {"servers": {}}
    events = settings["hooks"]["events"]
    assert events["SessionStart"] == [{"hooks": [{"type": "command", "command": "x"}]}]
    assert "PostToolUse" in events


def test_setup_enables_hooks_when_disabled(fake_home: Path, patched_home):
    _write_config(fake_home, {"enabled": False, "events": {}})

    with patched_home:
        ok, _ = ZcodeIntegration().perform_setup()
        assert ok
        assert _read_config(fake_home)["hooks"]["enabled"] is True


def test_setup_cleanup_roundtrip(fake_home: Path, patched_home):
    with patched_home:
        integration = ZcodeIntegration()
        assert not integration.is_configured()

        ok, _ = integration.perform_setup()
        assert ok
        assert integration.is_configured()
        assert integration.is_up_to_date()

        ok, _ = integration.perform_cleanup()
        assert ok
        assert not integration.is_configured()
        assert "hooks" not in _read_config(fake_home)


def test_cleanup_removes_only_bgm_hooks(fake_home: Path, patched_home):
    _write_config(
        fake_home,
        {
            "enabled": True,
            "events": {"SessionStart": [{"hooks": [{"type": "command", "command": "x"}]}]},
        },
    )

    with patched_home:
        ok, _ = ZcodeIntegration().perform_setup()
        assert ok
        ok, _ = ZcodeIntegration().perform_cleanup()
        assert ok
        settings = _read_config(fake_home)

    assert "PostToolUse" not in settings["hooks"]["events"]
    assert settings["hooks"]["events"]["SessionStart"] == [
        {"hooks": [{"type": "command", "command": "x"}]}
    ]


def test_up_to_date_detects_missing_resume_hook(fake_home: Path, patched_home):
    # Simulate a pre-resume config: the three lifecycle hooks but no PostToolUse.
    # Commands already use the absolute path, so the missing event is the only
    # difference from the desired state.
    _write_config(
        fake_home,
        {
            "enabled": True,
            "events": {
                "UserPromptSubmit": [
                    {"hooks": [{"type": "command", "command": f"{FAKE_BGM} play work 0"}]}
                ],
                "Stop": [
                    {"hooks": [{"type": "command", "command": f"{FAKE_BGM} hook zcode-stop"}]}
                ],
                "PermissionRequest": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"{FAKE_BGM} play notification 0",
                            }
                        ]
                    }
                ],
            },
        },
    )
    with patched_home:
        integration = ZcodeIntegration()
        assert integration.is_configured()
        assert not integration.is_up_to_date()


def test_setup_falls_back_to_bare_bgm_when_unresolvable(fake_home: Path, patched_home):
    """which() returning None must not fail setup — bare bgm is the fallback."""
    with patched_home:
        with mock.patch(
            "mythril_agent_bgm.commands.integrations.zcode.shutil.which",
            return_value=None,
        ):
            with mock.patch(
                "mythril_agent_bgm.commands.integrations.zcode.sys.argv",
                ["/usr/bin/python3", "setup"],
            ):
                ok, _ = ZcodeIntegration().perform_setup()
        assert ok
        events = _read_config(fake_home)["hooks"]["events"]

    assert events["UserPromptSubmit"][0]["hooks"][0]["command"] == "bgm play work 0"
    assert events["Stop"][0]["hooks"][0]["command"] == "bgm hook zcode-stop"


def test_setup_uses_absolute_argv0_when_which_fails(fake_home: Path, patched_home):
    """A rerun launched by absolute path must not downgrade to a bare command."""
    bgm_path = "/opt/pyenv/versions/3.12.2/bin/bgm"
    with patched_home:
        with mock.patch(
            "mythril_agent_bgm.commands.integrations.zcode.shutil.which",
            return_value=None,
        ):
            with mock.patch(
                "mythril_agent_bgm.commands.integrations.zcode.sys.argv",
                [bgm_path, "setup"],
            ):
                ok, _ = ZcodeIntegration().perform_setup()
        assert ok
        events = _read_config(fake_home)["hooks"]["events"]

    assert events["UserPromptSubmit"][0]["hooks"][0]["command"] == f"{bgm_path} play work 0"
    assert events["Stop"][0]["hooks"][0]["command"] == f"{bgm_path} hook zcode-stop"


def test_setup_ignores_relative_which_path(fake_home: Path, patched_home):
    """A relative PATH entry must not bake a cwd-relative command into the hook."""
    with patched_home:
        with mock.patch(
            "mythril_agent_bgm.commands.integrations.zcode.shutil.which",
            return_value="bin/bgm",
        ):
            with mock.patch(
                "mythril_agent_bgm.commands.integrations.zcode.sys.argv",
                ["/usr/bin/python3", "setup"],
            ):
                ok, _ = ZcodeIntegration().perform_setup()
        assert ok
        events = _read_config(fake_home)["hooks"]["events"]

    assert events["UserPromptSubmit"][0]["hooks"][0]["command"] == "bgm play work 0"


def test_setup_ignores_relative_argv0(fake_home: Path, patched_home):
    """A relative argv0 would resolve against ZCode's hook cwd, so reject it."""
    with patched_home:
        with mock.patch(
            "mythril_agent_bgm.commands.integrations.zcode.shutil.which",
            return_value=None,
        ):
            with mock.patch(
                "mythril_agent_bgm.commands.integrations.zcode.sys.argv",
                ["bin/bgm", "setup"],
            ):
                ok, _ = ZcodeIntegration().perform_setup()
        assert ok
        events = _read_config(fake_home)["hooks"]["events"]

    assert events["UserPromptSubmit"][0]["hooks"][0]["command"] == "bgm play work 0"


def test_setup_quotes_executable_path_with_spaces(fake_home: Path, patched_home):
    """An executable path containing spaces must be quoted for the hook shell."""
    spaced = "/fake bin/bgm"
    with patched_home:
        with mock.patch(
            "mythril_agent_bgm.commands.integrations.zcode.shutil.which",
            return_value=spaced,
        ):
            ok, _ = ZcodeIntegration().perform_setup()
        assert ok
        events = _read_config(fake_home)["hooks"]["events"]

    assert events["UserPromptSubmit"][0]["hooks"][0]["command"] == f"'{spaced}' play work 0"
    assert events["Stop"][0]["hooks"][0]["command"] == f"'{spaced}' hook zcode-stop"


def test_legacy_bare_command_config_is_upgraded(fake_home: Path, patched_home):
    """A bare-command config is outdated; setup migrates it to absolute paths."""
    _write_config(
        fake_home,
        {
            "enabled": True,
            "events": {
                "UserPromptSubmit": [
                    {"hooks": [{"type": "command", "command": "bgm play work 0"}]}
                ],
                "Stop": [{"hooks": [{"type": "command", "command": "bgm play done"}]}],
                "PermissionRequest": [
                    {"hooks": [{"type": "command", "command": "bgm play notification 0"}]}
                ],
                "PostToolUse": [{"hooks": [{"type": "command", "command": "bgm play work 0"}]}],
            },
        },
    )
    with patched_home:
        integration = ZcodeIntegration()
        assert integration.is_configured()
        assert not integration.is_up_to_date()

        ok, _ = integration.perform_setup()
        assert ok
        assert integration.is_up_to_date()
        events = _read_config(fake_home)["hooks"]["events"]

    for event in ("UserPromptSubmit", "Stop", "PermissionRequest", "PostToolUse"):
        assert events[event][0]["hooks"][0]["command"].startswith(FAKE_BGM)


def test_legacy_play_done_stop_is_upgraded(fake_home: Path, patched_home):
    """A Stop hook still running ``play done`` is outdated and migrated."""
    with patched_home:
        integration = ZcodeIntegration()
        integration.perform_setup()
        config = _read_config(fake_home)
        config["hooks"]["events"]["Stop"][0]["hooks"][0]["command"] = f"{FAKE_BGM} play done"
        _settings_path(fake_home).write_text(json.dumps(config), encoding="utf-8")
        assert not integration.is_up_to_date()

        ok, _ = integration.perform_setup()
        assert ok
        assert integration.is_up_to_date()
        events = _read_config(fake_home)["hooks"]["events"]

    assert events["Stop"][0]["hooks"][0]["command"] == f"{FAKE_BGM} hook zcode-stop"


MAIN = "sess_main"


def _write_agent(fake_home: Path, parent: str, agent: str, status: str, age: float = 0) -> Path:
    """Write a ZCode subagent record the way ZCode lays it out on disk."""
    agent_dir = fake_home / ".zcode" / "cli" / "agents" / parent / agent
    agent_dir.mkdir(parents=True, exist_ok=True)
    metadata_file = agent_dir / "metadata.json"
    metadata = {
        "agentId": agent,
        "childSessionId": f"sess_subagent_{agent}",
        "parentSessionId": parent,
        "status": status,
    }
    metadata_file.write_text(json.dumps(metadata), encoding="utf-8")
    if age:
        stamp = time.time() - age
        os.utime(metadata_file, (stamp, stamp))
    return metadata_file


def test_running_subagent_counts(fake_home: Path, patched_home):
    _write_agent(fake_home, MAIN, "agent_done", "completed")
    _write_agent(fake_home, MAIN, "agent_live", "running")
    with patched_home:
        assert has_running_subagents(MAIN)


def test_finished_subagents_do_not_count(fake_home: Path, patched_home):
    for agent, status in (("agent_a", "completed"), ("agent_b", "failed"), ("agent_c", "stopped")):
        _write_agent(fake_home, MAIN, agent, status)
    with patched_home:
        assert not has_running_subagents(MAIN)


def test_running_grandchild_counts(fake_home: Path, patched_home):
    _write_agent(fake_home, MAIN, "agent_child", "completed")
    _write_agent(fake_home, "sess_subagent_agent_child", "agent_grandchild", "running")
    with patched_home:
        assert has_running_subagents(MAIN)


def test_other_sessions_subagents_do_not_count(fake_home: Path, patched_home):
    _write_agent(fake_home, "sess_other", "agent_live", "running")
    with patched_home:
        assert not has_running_subagents(MAIN)


def test_stale_running_record_does_not_count(fake_home: Path, patched_home):
    _write_agent(
        fake_home, MAIN, "agent_crashed", "running", age=RUNNING_SUBAGENT_MAX_AGE_SECONDS + 60
    )
    with patched_home:
        assert not has_running_subagents(MAIN)


def test_missing_or_unsafe_session_counts_as_none(fake_home: Path, patched_home):
    _write_agent(fake_home, "sess_x", "agent_live", "running")
    with patched_home:
        assert not has_running_subagents(MAIN)
        assert not has_running_subagents("")
        assert not has_running_subagents("../cli/agents/sess_x")
        assert not has_running_subagents("sess_x\n")


def test_unreadable_record_counts_as_none(fake_home: Path, patched_home):
    _write_agent(fake_home, MAIN, "agent_live", "running").write_text("{", encoding="utf-8")
    _write_agent(fake_home, MAIN, "agent_list", "running").write_text("[]", encoding="utf-8")
    with patched_home:
        assert not has_running_subagents(MAIN)


@pytest.mark.parametrize(
    ("status", "expected"),
    [("running", ("work", 0)), ("completed", ("done", 1))],
)
def test_zcode_stop_hook_reads_real_records(fake_home: Path, patched_home, status, expected):
    """End to end: a Stop payload goes through ``hook zcode-stop`` to the record on disk."""
    _write_agent(fake_home, MAIN, "agent_x", status)
    payload = json.dumps({"session_id": MAIN, "hook_event_name": "Stop"})
    with (
        patched_home,
        mock.patch("mythril_agent_bgm.commands.hook.is_bgm_enabled", return_value=True),
        mock.patch("mythril_agent_bgm.commands.hook.is_music_type_playing", return_value=False),
        mock.patch("mythril_agent_bgm.commands.hook.start_background_player") as start,
    ):
        result = CliRunner().invoke(hook, ["zcode-stop"], input=payload)

    assert result.exit_code == 0
    start.assert_called_once_with(*expected)


def test_registry_returns_zcode():
    integration = IntegrationRegistry.get_integration_by_id("zcode")
    assert isinstance(integration, ZcodeIntegration)
