import asyncio
import logging
from datetime import datetime, timedelta
from functools import cached_property

import discord
from discord import app_commands
from discord.app_commands import locale_str
from discord.ext import commands, tasks

from bot.utils import config, check_channel_validity
from bot.utils.db_backup import create_database_backup
from bot.utils.i18n import t
from bot.utils.paths import project_path, resolve_project_path
from bot.utils.task_helpers import cancel_and_wait, wait_until_ready_or_stop


class BackupCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db_path = resolve_project_path(config.get_config()['db_path'])
        self.backup_folder = project_path('backup', 'db_backup')
        self.backup_folder_manual = project_path('backup', 'db_backup_manual')
        self.file_limit = 20

    @cached_property
    def _backup_lock(self):
        return asyncio.Lock()

    async def cog_load(self):
        self.backup_database.start()

    async def cog_unload(self):
        await cancel_and_wait(self.backup_database)

    @tasks.loop(hours=6)
    async def backup_database(self, manual=False) -> bool:
        folder = self.backup_folder_manual if manual else self.backup_folder
        async with self._backup_lock:
            try:
                path = await create_database_backup(self.db_path, folder, self.file_limit)
            except Exception:
                logging.exception("Database backup failed")
                return False
            logging.info("Database backup created: %s", path)
            return True

    @backup_database.before_loop
    async def before_backup(self):
        if not await wait_until_ready_or_stop(self.bot, self.backup_database, "BackupCog.backup_database"):
            return
        now = datetime.now()
        next_run = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=6 - now.hour % 6)
        await asyncio.sleep((next_run - now).total_seconds())

    @app_commands.command(
        name='backup_now',
        description=locale_str(
            'Manually create a database backup',
            key='backup.backup_now.description',
        ),
    )
    async def backup_now(self, interaction: discord.Interaction):
        if not await check_channel_validity(interaction):
            return

        await interaction.response.defer(ephemeral=True)
        created = t("backup.created")
        failed = t("backup.failed")
        ok = await self.backup_database(manual=True)
        await interaction.followup.send(created if ok else failed, ephemeral=True)
