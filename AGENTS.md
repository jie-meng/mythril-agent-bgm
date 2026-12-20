# AGENTS.md

AI agent guidelines for working on the AI BGM project.

## System Context

**Project Type**: CLI tool for AI-assisted work sessions
**Language**: Python 3.9+
**Audio**: pygame.mixer
**Package**: pyproject.toml

## Key Facts for AI Agents

### What This Project Does

- Plays background music during AI-assisted work
- Auto-stops when AI finishes (via hooks)
- Supports multiple BGM configurations
- Runs as daemon process

### Important Conventions

- Use **Black** (line length 100) for formatting
- Type hints required for function signatures
- Use `pathlib.Path`, not `os.path`
- Config paths (cross-platform):
  - Linux/macOS: `~/.config/mythril-agent-bgm/`
  - Windows: `%APPDATA%\mythril-agent-bgm\`
- User selection in `selection.json` within config directory
- **opencode & MiMo-Code share the same plugin system** (MiMo is a fork of opencode). Keep their integrations in sync when making changes.

### Design Principles

Follow these core principles when writing code:

#### 1. Single Responsibility Principle (SRP)
Each module/class should have one reason to change. Platform logic is isolated in `platform_utils.py` and `process.py`.

#### 2. Separation of Concerns (SoC)
Keep platform-specific code out of business logic. Use `ProcessManager`, `FileLock`, and platform helpers instead.

#### 3. Don't Repeat Yourself (DRY)
Don't check `platform.system()` multiple times. Use the provided helpers: `is_windows()`, `is_unix()`.

#### 4. Open/Closed Principle
Code should be open for extension, closed for modification. Add new platform support by extending utilities, not by adding conditionals everywhere.

#### 5. Cross-Platform Implementation
- Always use `mythril_agent_bgm.utils.platform_utils` for platform detection
- Always use `mythril_agent_bgm.utils.process` for process management
- Never write `if platform.system() == "Windows"` in business code
- See [docs/Refactoring.md](docs/Refactoring.md) for detailed examples

### Critical Paths

| Path | Purpose |
|------|---------|
| `mythril_agent_bgm/config.json` | BGM configurations |
| `mythril_agent_bgm/sounds/` | Built-in audio files (mp3s directly, no subdirs) |
| `mythril_agent_bgm/cli.py` | Unified CLI entry point |
| `main.py` | Local development entry (not packaged) |
| `mythril_agent_bgm/utils/platform_utils.py` | Platform detection utilities |
| `mythril_agent_bgm/utils/process.py` | Cross-platform process management |

### Daemon Behavior

- PID file: `bgm_player.pid` in config directory
- Log file: `bgm_player.log` in config directory
  - Auto-rotates at 1000 lines
  - Keeps last 500 lines
- Kill with `SIGTERM`, fallback `SIGKILL`
- File locks used on Unix (fcntl), Windows uses PID file only

## Common Tasks

### Bump Version

Use the version bump script to keep version fields in sync:

```bash
# Show current versions
python3 scripts/bump-version.py

# Bump version in all tracked files
python3 scripts/bump-version.py 0.2.0
```

This updates:
- `pyproject.toml` (`[project].version`)
- `mythril_agent_bgm/__init__.py` (`__version__`)

### Platform-Specific Code

Use utilities from `mythril_agent_bgm.utils.platform_utils` and `mythril_agent_bgm.utils.process`:
- **Platform detection**: `is_windows()`, `is_unix()`
- **Process management**: `ProcessManager.kill_process()`, `ProcessManager.check_process_exists()`
- **File locking**: `FileLock` context manager
- **Signal handlers**: `setup_signal_handlers()`

See source files for detailed usage (docstrings and type hints).

### Add Music Config

```bash
# Built-in (repo) config:
# 1. Add files directly to mythril_agent_bgm/sounds/ (no subdirs, use default_ prefix for built-ins)
# 2. Update mythril_agent_bgm/config.json

# User-local custom config:
# 1. Add files directly to ~/.config/mythril-agent-bgm/sounds/ (no subdirs)
# 2. Update ~/.config/mythril-agent-bgm/config.json
{
  "<name>": {
    "work": ["file.mp3"],
    "done": ["done.mp3"]
  }
}
# 3. Test: bgm select
# Note: if a user file has the same name as a built-in file, user file wins
```

### Add CLI Option

In `cli.py`, use Click decorators:
```python
@cli.command()
@click.option("--option", is_flag=True)
def my_command(option):
    # Use: option
    pass
```

### AI Tool Integrations

**MiMo-Code is a fork of opencode.** Their plugin systems are identical (same event bus, same hook interface, same JS plugin format). When modifying opencode or mimo integrations, always check if the change should apply to both. The only difference is the config directory:
- opencode: `~/.config/opencode/plugins/`
- mimo: `~/.config/mimocode/plugins/`

**WorkBuddy AI runs the CodeBuddy engine.** Hook events, matcher semantics and
the declarative `hooks` schema in `settings.json` are identical, so
`WorkBuddyIntegration` *inherits* from `CodeBuddyIntegration` and only
overrides the tool identity and config location. When changing the CodeBuddy
hook set, WorkBuddy follows automatically — but if the two ever need to
diverge, break the inheritance and give WorkBuddy its own `setup_hooks` /
`cleanup_hooks`. The config directory differs:
- CodeBuddy Code: `~/.codebuddy/settings.json`
- WorkBuddy AI: `<config-dir>/settings.json`, where the config dir is
  `$WORKBUDDY_CONFIG_DIR` if set, else the first existing of
  `~/.workbuddy-ai` (overseas edition) / `~/.workbuddy` (other editions)

### Add AI Tool

Adding a new AI tool integration:

1. Create `mythril_agent_bgm/commands/integrations/<toolname>.py`
2. Implement `AIToolIntegration` abstract class (including `cleanup_hooks`)
3. Register in `mythril_agent_bgm/commands/integrations/registry.py`
4. CLI-only tool → override `get_executable_names()` so a leftover config dir after uninstall is not
   reported as installed. Leave it empty for GUI apps or tools with a desktop front end sharing the config.

Example:
```python
from mythril_agent_bgm.commands.integrations import AIToolIntegration

class NewToolIntegration(AIToolIntegration):
    def get_tool_info(self) -> Tuple[str, str]:
        return ("newtool", "New Tool Name")
    
    def get_settings_path(self) -> Path:
        return Path.home() / ".newtool" / "settings.json"
    
    def setup_hooks(self, settings: dict) -> dict:
        # Configure hooks
        return settings

    def cleanup_hooks(self, settings: dict) -> dict:
        # Remove hooks
        return settings
```

Then register:
```python
# In registry.py
_integrations = [
    ClaudeIntegration,
    NewToolIntegration,  # Add here
]
```

## Testing

### Unit Tests
```bash
# Run cross-platform compatibility tests
python tests/test_windows_compat.py
```

### Code Quality
```bash
# Format
black mythril_agent_bgm/

# Lint
flake8 mythril_agent_bgm/

# Type check
mypy mythril_agent_bgm/
```

### Manual Testing
```bash
# Test basic functionality
bgm play work 0
bgm stop
bgm select

# Test integration management (hook + unhook in one screen)
bgm setup
```

### When Adding New Features

1. **Run existing tests first** to ensure baseline works
2. **Add tests** for new functionality in `tests/`
3. **Test on current platform** (macOS/Linux/Windows)
4. **Verify cross-platform** if touching platform-specific code

## Constraints

- Don't modify `docs/Dev.md` (user maintains)
- Don't add new dependencies without approval
- Keep changes minimal and focused
- Test before committing

## Getting Help

- User guide: [README.md](README.md)
- Dev setup: [docs/Dev.md](docs/Dev.md)
