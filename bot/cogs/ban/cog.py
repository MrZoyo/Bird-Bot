"""Discord command entry points and lifecycle for server moderation."""

import asyncio
import logging
from copy import deepcopy
from datetime import timedelta
from typing import Optional

import discord
from discord import app_commands
from discord.app_commands import locale_str
from discord.ext import commands, tasks

from bot.utils import BanDatabaseManager, config, fmt_guild, fmt_user
from bot.utils.i18n import t
from bot.utils.task_helpers import cancel_and_wait, wait_until_ready_or_stop

from .service import DISCORD_INVITE_PREFIXES, Moderation, TempbanWriteError, member_has_ban_permission, parse_duration
from .spam import SpamDefense
from .views import admin_list_embed, tempban_list_embed


class BanCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = BanDatabaseManager(config.get_config()['db_path'])
        self.actions = Moderation(bot, self.db, config.get_config('ban'))
        self.spam = SpamDefense(self.actions)
        self._settings_lock = asyncio.Lock()

    async def cog_load(self):
        await self.db.initialize_database()
        self.actions.unbans.stopping = False
        self.check_expired_tempbans.start()

    async def cog_unload(self):
        await cancel_and_wait(self.check_expired_tempbans)
        await self.actions.unbans.close()

    @tasks.loop(minutes=5)
    async def check_expired_tempbans(self):
        if not self.bot.is_ready():
            return
        try:
            # One recovery pass per load also covers hot reload without another READY.
            await self.actions.unbans.scan(startup=self.check_expired_tempbans.current_loop == 0)
        except Exception:
            logging.exception("Error checking expired tempbans")

    @check_expired_tempbans.before_loop
    async def before_check_expired_tempbans(self):
        await wait_until_ready_or_stop(self.bot, self.check_expired_tempbans, "BanCog.check_expired_tempbans")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        await self.spam.handle(message)

    async def _allowed(self, interaction, *, admin_channel=False):
        if not member_has_ban_permission(interaction.user, self.actions.settings):
            await interaction.response.send_message(t('ban.no_permission'), ephemeral=False)
            return False
        if admin_channel:
            channel_id = config.get_config('main').get('admin_channel_id')
            if not channel_id or channel_id != interaction.channel_id:
                await interaction.response.send_message(t('ban.admin_channel_only'), ephemeral=False)
                return False
        return True

    async def _duration(self, interaction, duration, *, mute=False):
        period = parse_duration(duration)
        if not period:
            message = t('ban.invalid_duration')
        elif period < timedelta(minutes=1):
            message = t('ban.duration_too_short')
        elif mute and period > timedelta(days=28):
            message = t('ban.mute_duration_too_long')
        else:
            return period
        await interaction.response.send_message(message, ephemeral=False)
        return None

    async def _delete_days(self, interaction, days):
        if days is None:
            return 0
        if 0 <= days <= 7:
            return days
        await interaction.response.send_message(t('ban.invalid_delete_days'), ephemeral=False)
        return None

    async def _ban_error(self, interaction, user, error):
        if isinstance(error, discord.Forbidden):
            message = t('ban.ban_failed_permissions')
        else:
            message = t('ban.ban_failed_error')
            logging.error("Failed to ban %s: %s", fmt_user(user), error)
        await interaction.response.send_message(message, ephemeral=False)

    async def _save(self, interaction, key, value) -> bool:
        # Write a candidate mapping first. A failed save must not grant in-memory privileges.
        settings = deepcopy(self.actions.settings)
        settings[key] = value
        try:
            self.actions.settings = await config.save_config('ban', settings)
        except Exception:
            logging.exception("Could not save ban setting %s for %s", key, fmt_user(interaction.user))
            await interaction.response.send_message(t('ban.settings_save_failed'), ephemeral=True)
            return False
        return True

    async def _change_admin(self, interaction, target, *, role, add):
        async with self._settings_lock:
            if not await self._allowed(interaction, admin_channel=True):
                return
            key = 'admin_roles' if role else 'admin_users'
            members = deepcopy(self.actions.settings.get(key, []))
            if add and target.id in members:
                message = t('ban.role_already_admin') if role else t('ban.user_already_admin')
            elif not add and target.id not in members:
                message = t('ban.role_not_admin') if role else t('ban.user_not_admin')
            else:
                if add:
                    members.append(target.id)
                    message = t('ban.role_added_success') if role else t('ban.user_added_success')
                else:
                    members.remove(target.id)
                    message = t('ban.role_removed_success') if role else t('ban.user_removed_success')
                if not await self._save(interaction, key, members):
                    return
        await interaction.response.send_message(message.format(role=target.mention, user=target.mention), ephemeral=False)

    @app_commands.command(
        name="ban",
        description=locale_str(
            "Ban a user from the server",
            key="ban.ban.description",
        ),
    )
    @app_commands.describe(
        user=locale_str(
            "The user to ban",
            key="ban.ban.params.user",
        ),
        reason=locale_str(
            "Reason for the ban",
            key="ban.ban.params.reason",
        ),
        delete_message_days=locale_str(
            "Number of days of messages to delete (0-7)",
            key="ban.ban.params.delete_message_days",
        ),
    )
    async def ban_command(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        reason: str,
        delete_message_days: Optional[int] = 0
    ):
        if not await self._allowed(interaction):
            return
        days = await self._delete_days(interaction, delete_message_days)
        if days is None:
            return
        try:
            await self.actions.ban(interaction.guild, user, reason, days)
        except discord.HTTPException as exc:
            await self._ban_error(interaction, user, exc)
            return

        await interaction.response.send_message(t('ban.ban_success').format(user=user.mention), ephemeral=False)
        await self.actions.send_ban_notification(user, reason)
        logging.info("%s banned by %s in %s", fmt_user(user), fmt_user(interaction.user), fmt_guild(interaction.guild))

    @app_commands.command(
        name="tempban",
        description=locale_str(
            "Temporarily ban a user from the server",
            key="ban.tempban.description",
        ),
    )
    @app_commands.describe(
        user=locale_str(
            "The user to temporarily ban",
            key="ban.tempban.params.user",
        ),
        duration=locale_str(
            "Duration of the ban (e.g., 1m, 1h, 1d, 1w)",
            key="ban.tempban.params.duration",
        ),
        reason=locale_str(
            "Reason for the ban",
            key="ban.tempban.params.reason",
        ),
        delete_message_days=locale_str(
            "Number of days of messages to delete (0-7)",
            key="ban.tempban.params.delete_message_days",
        ),
    )
    async def tempban_command(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        duration: str,
        reason: str,
        delete_message_days: Optional[int] = 0
    ):
        if not await self._allowed(interaction):
            return
        period = await self._duration(interaction, duration)
        if period is None:
            return
        days = await self._delete_days(interaction, delete_message_days)
        if days is None:
            return

        try:
            deadline = await self.actions.tempban(
                interaction.guild, user, reason, duration, period, moderator=interaction.user, delete_days=days,
            )
        except TempbanWriteError:
            await interaction.response.send_message(
                t('ban.tempban_untracked').format(user=user.mention), ephemeral=False,
            )
            return
        except discord.HTTPException as exc:
            await self._ban_error(interaction, user, exc)
            return
        if deadline is None:
            await interaction.response.send_message(
                t('ban.user_already_tempbanned').format(user=user.mention), ephemeral=False,
            )
            return

        await interaction.response.send_message(
            t('ban.tempban_success').format(user=user.mention, duration=duration), ephemeral=False,
        )
        await self.actions.send_ban_notification(user, reason, duration, deadline)
        logging.info(
            "%s temporarily banned for %s by %s in %s",
            fmt_user(user), duration, fmt_user(interaction.user), fmt_guild(interaction.guild),
        )

    @app_commands.command(
        name="mute",
        description=locale_str(
            "Mute a user in the server",
            key="ban.mute.description",
        ),
    )
    @app_commands.describe(
        user=locale_str(
            "The user to mute",
            key="ban.mute.params.user",
        ),
        duration=locale_str(
            "Duration of the mute (e.g., 1m, 1h, 1d, 1w)",
            key="ban.mute.params.duration",
        ),
        reason=locale_str(
            "Reason for the mute",
            key="ban.mute.params.reason",
        ),
    )
    async def mute_command(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        duration: str,
        reason: str
    ):
        if not await self._allowed(interaction):
            return
        period = await self._duration(interaction, duration, mute=True)
        if period is None:
            return
        try:
            deadline = await self.actions.mute(interaction.guild, user, reason, duration, period)
        except discord.Forbidden:
            await interaction.response.send_message(t('ban.mute_failed_permissions'), ephemeral=False)
            return
        except discord.HTTPException as exc:
            await interaction.response.send_message(t('ban.mute_failed_error'), ephemeral=False)
            logging.error("Failed to mute %s: %s", fmt_user(user), exc)
            return

        await interaction.response.send_message(
            t('ban.mute_success').format(user=user.mention, duration=duration), ephemeral=False,
        )
        await self.actions.send_mute_notification(user, reason, duration, deadline)
        logging.info(
            "%s muted for %s by %s in %s", fmt_user(user), duration, fmt_user(interaction.user), fmt_guild(interaction.guild),
        )

    @app_commands.command(
        name="ban_admin_list",
        description=locale_str(
            "Show current ban admin permissions",
            key="ban.ban_admin_list.description",
        ),
    )
    async def ban_admin_list(self, interaction: discord.Interaction):
        if await self._allowed(interaction, admin_channel=True):
            embed = await admin_list_embed(self.bot, interaction.guild, self.actions.settings)
            await interaction.response.send_message(embed=embed, ephemeral=False)

    @app_commands.command(
        name="ban_admin_add_role",
        description=locale_str(
            "Add a role to ban admin permissions",
            key="ban.ban_admin_add_role.description",
        ),
    )
    @app_commands.describe(
        role=locale_str(
            "The role to add to ban admin permissions",
            key="ban.ban_admin_add_role.params.role",
        ),
    )
    async def ban_admin_add_role(self, interaction: discord.Interaction, role: discord.Role):
        await self._change_admin(interaction, role, role=True, add=True)

    @app_commands.command(
        name="ban_admin_delete_role",
        description=locale_str(
            "Remove a role from ban admin permissions",
            key="ban.ban_admin_delete_role.description",
        ),
    )
    @app_commands.describe(
        role=locale_str(
            "The role to remove from ban admin permissions",
            key="ban.ban_admin_delete_role.params.role",
        ),
    )
    async def ban_admin_delete_role(self, interaction: discord.Interaction, role: discord.Role):
        await self._change_admin(interaction, role, role=True, add=False)

    @app_commands.command(
        name="ban_admin_add_user",
        description=locale_str(
            "Add a user to ban admin permissions",
            key="ban.ban_admin_add_user.description",
        ),
    )
    @app_commands.describe(
        user=locale_str(
            "The user to add to ban admin permissions",
            key="ban.ban_admin_add_user.params.user",
        ),
    )
    async def ban_admin_add_user(self, interaction: discord.Interaction, user: discord.User):
        await self._change_admin(interaction, user, role=False, add=True)

    @app_commands.command(
        name="ban_admin_delete_user",
        description=locale_str(
            "Remove a user from ban admin permissions",
            key="ban.ban_admin_delete_user.description",
        ),
    )
    @app_commands.describe(
        user=locale_str(
            "The user to remove from ban admin permissions",
            key="ban.ban_admin_delete_user.params.user",
        ),
    )
    async def ban_admin_delete_user(self, interaction: discord.Interaction, user: discord.User):
        await self._change_admin(interaction, user, role=False, add=False)

    @app_commands.command(
        name="ban_set_notification_channel",
        description=locale_str(
            "Set the channel for ban notifications",
            key="ban.ban_set_notification_channel.description",
        ),
    )
    @app_commands.describe(
        channel=locale_str(
            "The channel where ban notifications will be sent",
            key="ban.ban_set_notification_channel.params.channel",
        ),
    )
    async def ban_set_notification_channel(self, interaction: discord.Interaction, channel: discord.TextChannel):
        async with self._settings_lock:
            if not await self._allowed(interaction, admin_channel=True):
                return
            if not await self._save(interaction, 'ban_notification_channel_id', channel.id):
                return
        await interaction.response.send_message(
            t('ban.notification_channel_set').format(channel=channel.mention), ephemeral=False,
        )

    @app_commands.command(
        name="ban_remove_notification_channel",
        description=locale_str(
            "Remove the ban notification channel",
            key="ban.ban_remove_notification_channel.description",
        ),
    )
    async def ban_remove_notification_channel(self, interaction: discord.Interaction):
        async with self._settings_lock:
            if not await self._allowed(interaction, admin_channel=True):
                return
            if self.actions.settings.get('ban_notification_channel_id'):
                if not await self._save(interaction, 'ban_notification_channel_id', None):
                    return
                message = t('ban.notification_channel_removed')
            else:
                message = t('ban.notification_channel_not_set')
        await interaction.response.send_message(message, ephemeral=False)

    @app_commands.command(
        name="ban_set_invite_link",
        description=locale_str(
            "Set the invite link for tempbanned users",
            key="ban.ban_set_invite_link.description",
        ),
    )
    @app_commands.describe(
        invite_link=locale_str(
            "The permanent invite link for rejoining the server",
            key="ban.ban_set_invite_link.params.invite_link",
        ),
    )
    async def ban_set_invite_link(self, interaction: discord.Interaction, invite_link: str):
        async with self._settings_lock:
            if not await self._allowed(interaction, admin_channel=True):
                return
            if invite_link.startswith(DISCORD_INVITE_PREFIXES):
                if not await self._save(interaction, 'invite_link', invite_link):
                    return
                message = t('ban.invite_link_set').format(link=invite_link)
            else:
                message = t('ban.invalid_invite_link')
        await interaction.response.send_message(message, ephemeral=False)

    @app_commands.command(
        name="ban_list_tempbans",
        description=locale_str(
            "List all active temporary bans",
            key="ban.ban_list_tempbans.description",
        ),
    )
    async def ban_list_tempbans(self, interaction: discord.Interaction):
        if not await self._allowed(interaction):
            return
        try:
            rows = await self.db.get_active_tempbans(interaction.guild.id)
            if not rows:
                await interaction.response.send_message(t('ban.no_active_tempbans'), ephemeral=False)
                return
            embed = await tempban_list_embed(self.bot, rows)
            await interaction.response.send_message(embed=embed, ephemeral=False)
        except Exception:
            logging.exception("Error listing tempbans")
            await interaction.response.send_message(t('ban.tempban_list_error'), ephemeral=False)

    @app_commands.command(
        name="ban_remove_invite_link",
        description=locale_str(
            "Remove the invite link for tempbanned users",
            key="ban.ban_remove_invite_link.description",
        ),
    )
    async def ban_remove_invite_link(self, interaction: discord.Interaction):
        async with self._settings_lock:
            if not await self._allowed(interaction, admin_channel=True):
                return
            if self.actions.settings.get('invite_link'):
                if not await self._save(interaction, 'invite_link', None):
                    return
                message = t('ban.invite_link_removed')
            else:
                message = t('ban.invite_link_not_set')
        await interaction.response.send_message(message, ephemeral=False)

    @mute_command.error
    async def mute_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        """Handle mute command errors"""
        if isinstance(error, app_commands.TransformerError):
            await interaction.response.send_message(
                t('ban.member_not_found'),
                ephemeral=False
            )
        else:
            # Re-raise other errors for default handling
            raise error
