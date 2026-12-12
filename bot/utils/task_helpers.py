import asyncio
import logging
from typing import Any

from discord.ext.tasks import Loop


async def cancel_and_wait(*tasks: Loop | asyncio.Task | None) -> None:
    """Drain owned loops and tasks before closing the resources they use."""
    current = asyncio.current_task()
    pending = set()
    for task in tasks:
        if isinstance(task, Loop):
            task = task.get_task()
        if task is not None and task is not current:
            pending.add(task)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


async def wait_until_ready_or_stop(bot: Any, loop: Any, loop_name: str) -> bool:
    """Wait for a logged-in bot, or stop a background loop during offline smoke."""
    try:
        await bot.wait_until_ready()
    except RuntimeError:
        logging.info(
            "Skipping %s background loop because the Discord client is not logged in.",
            loop_name,
        )
        loop.stop()
        return False
    return True
