#!/usr/bin/env python3
"""
Disable command for AI BGM.
"""

import click

from mythril_agent_bgm.commands.stop import kill_existing_player
from mythril_agent_bgm.utils.common import get_lock_file, set_bgm_enable
from mythril_agent_bgm.utils.process import FileLock


@click.command()
def disable():
    """Turn the global AI BGM switch off and stop any music that is playing.

    While off, ``bgm play`` becomes a no-op (AI tool hooks still fire but
    play no audio). This does NOT remove hooks from your AI tools — to do
    that, run ``bgm setup`` and uncheck the rows you want to unhook.
    """
    # Switch off before stopping so a hook that checks after this write sees "disabled".
    set_bgm_enable(False)
    with FileLock(str(get_lock_file())):
        killed = kill_existing_player()
    click.echo("bgm: disabled")
    if killed:
        click.echo("Stopped BGM player")
