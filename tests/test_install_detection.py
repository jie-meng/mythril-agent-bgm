#!/usr/bin/env python3
"""Install detection for ``bgm setup``: a leftover config dir alone is no CLI install."""

from pathlib import Path
from typing import Optional

import pytest

from mythril_agent_bgm.commands.integrations.registry import IntegrationRegistry
from mythril_agent_bgm.commands.setup import check_tool_installed

CLI_ONLY = {
    "cline": "cline",
    "gemini": "gemini",
    "copilot": "copilot",
    "pi": "pi",
}
DIR_ONLY = [
    "claude",
    "codebuddy",
    "workbuddy",
    "cursor-agent",
    "mimo",
    "opencode",
    "dsh",
    "qoder",
    "zcode",
]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for var in ("COPILOT_HOME", "WORKBUDDY_CONFIG_DIR", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def _on_path(monkeypatch: pytest.MonkeyPatch, found: Optional[str]) -> None:
    import mythril_agent_bgm.commands.integrations as base

    monkeypatch.setattr(
        base.shutil, "which", lambda name: f"/usr/bin/{name}" if name == found else None
    )


def _integration(tool_id: str):
    return IntegrationRegistry.get_integration_by_id(tool_id)


def test_registry_covers_every_integration() -> None:
    ids = {i.get_tool_info()[0] for i in IntegrationRegistry.get_all_integrations()}
    assert ids == set(CLI_ONLY) | set(DIR_ONLY)


@pytest.mark.parametrize("tool_id", sorted(CLI_ONLY))
def test_cli_tool_with_leftover_dir_is_not_installed(
    tool_id: str, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    integration = _integration(tool_id)
    integration.get_config_dir().mkdir(parents=True)
    _on_path(monkeypatch, None)
    assert not check_tool_installed(integration)


@pytest.mark.parametrize("tool_id", sorted(CLI_ONLY))
def test_cli_tool_with_command_is_installed(
    tool_id: str, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    integration = _integration(tool_id)
    _on_path(monkeypatch, CLI_ONLY[tool_id])
    assert not check_tool_installed(integration)
    integration.get_config_dir().mkdir(parents=True)
    assert check_tool_installed(integration)


@pytest.mark.parametrize("tool_id", DIR_ONLY)
def test_dir_only_tool_ignores_path(
    tool_id: str, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    integration = _integration(tool_id)
    _on_path(monkeypatch, None)
    assert not check_tool_installed(integration)
    integration.get_config_dir().mkdir(parents=True)
    assert check_tool_installed(integration)
