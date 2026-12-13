"""Shared policy and Discord actions for manual and automatic moderation."""

import logging
import re
from datetime import datetime, timedelta

import discord

from bot.utils import fmt_channel, fmt_guild, fmt_user
from bot.utils.i18n import t

from .scheduler import UnbanScheduler
from .views import (
    RejoinServerView,
    build_ban_notification_embed,
    build_mute_dm_embed,
    build_mute_notification_embed,
    build_tempban_dm_embed,
)


DISCORD_INVITE_PREFIXES = ('https://discord.gg/', 'https://discord.com/invite/')


def parse_duration(duration_str: str) -> timedelta | None:
    """Parse compact durations supported by slash commands and spam defense."""
    match = re.fullmatch(r'(\d+)([mhdw])', duration_str.strip().lower())
    if not match:
        return None
    amount, unit = match.groups()
    minutes = {'m': 1, 'h': 60, 'd': 1440, 'w': 10080}
    try:
        duration = timedelta(minutes=int(amount) * minutes[unit])
        # Every consumer needs an actual UTC deadline.
        discord.utils.utcnow() + duration
    except (ValueError, OverflowError):
        return None
    return duration or None


def member_has_ban_permission(member: discord.Member, ban_config: dict) -> bool:
    return (
        member.guild_permissions.administrator
        or any(role.id in ban_config.get('admin_roles', []) for role in member.roles)
        or member.id in ban_config.get('admin_users', [])
    )


class TempbanWriteError(Exception):
    """Discord accepted the ban but we could not persist its deadline."""


class Moderation:
    def __init__(self, bot, db, settings):
        self.bot = bot
        self.db = db
        self.settings = settings
        self.unbans = UnbanScheduler(bot, db)

    async def ban(self, guild, user, reason, delete_days):
        async with self.unbans.member_lock(guild.id, user.id):
            await guild.ban(user, reason=reason, delete_message_days=delete_days)
            # A permanent ban issued by this bot supersedes any earlier timer.
            self.unbans.cancel(guild.id, user.id)
            try:
                await self.db.deactivate_tempban_by_user(user.id, guild.id)
            except Exception:
                logging.exception(
                    "Failed to retire previous tempban for %s in %s. Manual review required",
                    fmt_user(user), fmt_guild(guild),
                )

    async def tempban(
        self, guild, user, reason, duration, period, *, moderator=None, delete_days=0, delete_seconds=None,
    ) -> datetime | None:
        """Return the deadline or None when this member already has a temporary ban."""
        automatic = moderator is None
        if automatic:
            audit = f"Automatic @everyone spam defense: {reason} (Duration: {duration})"
            window = {'delete_message_seconds': delete_seconds}
            # The retained schema stores whole days, even for a shorter purge.
            delete_days = delete_seconds // 86400
        else:
            audit = f"Temporary ban: {reason} (Duration: {duration})"
            window = {'delete_message_days': delete_days}

        async with self.unbans.member_lock(guild.id, user.id):
            if await self.db.get_user_tempban(user.id, guild.id):
                return None
            deadline = discord.utils.utcnow() + period
            await self.send_tempban_dm(user, guild, reason, duration, deadline)
            await guild.ban(user, reason=audit, **window)

            try:
                ban_id = await self.db.add_tempban(
                    user.id, guild.id, self.bot.user.id if automatic else moderator.id, reason, deadline, delete_days,
                )
            except Exception as exc:
                if automatic:
                    await self._rollback_spam_ban(guild, user)
                else:
                    # A manual target may already have been banned. Blind rollback
                    # could remove an unrelated sanction.
                    logging.exception(
                        "Manual tempban of %s in %s was not persisted. Review the Discord ban",
                        fmt_user(user), fmt_guild(guild),
                    )
                raise TempbanWriteError from exc

            try:
                self.unbans.schedule(guild, user, deadline, ban_id)
            except Exception:
                logging.exception(
                    "Could not schedule unban of %s in %s. Periodic sweep will check the record",
                    fmt_user(user), fmt_guild(guild),
                )
            return deadline

    @staticmethod
    async def _rollback_spam_ban(guild, user):
        logging.exception("Failed to persist @everyone spam-defense tempban for %s in %s", fmt_user(user), fmt_guild(guild))
        try:
            await guild.unban(user, reason="Rolled back automatic spam ban because persistence failed")
            logging.warning("Rolled back @everyone spam-defense ban for %s in %s", fmt_user(user), fmt_guild(guild))
        except Exception:
            logging.critical(
                "Failed to roll back unpersisted spam-defense ban for %s in %s. Manual review required",
                fmt_user(user), fmt_guild(guild), exc_info=True,
            )

    async def mute(self, guild, user, reason, duration, period):
        deadline = discord.utils.utcnow() + period
        await user.timeout(deadline, reason=reason)
        await self.send_mute_dm(user, guild, reason, duration, deadline)
        return deadline

    async def send_ban_notification(self, user: discord.User, reason: str, duration: str | None = None,
                                    unban_time: datetime | None = None):
        """Send ban notification to configured channel"""
        channel_id = self.settings.get('ban_notification_channel_id')
        if not channel_id:
            logging.warning("Ban notification channel ID not configured")
            return

        channel = self.bot.get_channel(channel_id)
        if not channel:
            logging.error("Ban notification channel %s not found", fmt_channel(channel_id))
            return

        guild = channel.guild
        bot_member = guild.get_member(self.bot.user.id)
        perms = channel.permissions_for(bot_member)

        if not perms.send_messages:
            logging.error("Bot lacks Send Messages permission in %s", fmt_channel(channel))
            return

        if not perms.embed_links:
            logging.error("Bot lacks Embed Links permission in %s", fmt_channel(channel))
            return

        embed = build_ban_notification_embed(
            self.bot.user,
            user,
            reason,
            duration,
            unban_time,
        )

        try:
            await channel.send(embed=embed)
            logging.info(
                "Successfully sent ban notification for %s to %s",
                fmt_user(user),
                fmt_channel(channel),
            )
        except discord.Forbidden:
            logging.error("Bot lacks permission to send message in %s", fmt_channel(channel))
        except discord.HTTPException as e:
            logging.error("Failed to send ban notification for %s: %s", fmt_user(user), e)
        except Exception as e:
            logging.error(f"Unexpected error sending ban notification: {type(e).__name__}: {e}")

    async def send_mute_notification(self, user: discord.User, reason: str, duration: str, unmute_time: datetime):
        """Send mute notification to configured channel"""
        channel_id = self.settings.get('ban_notification_channel_id')
        if not channel_id:
            return

        channel = self.bot.get_channel(channel_id)
        if not channel:
            return

        embed = build_mute_notification_embed(
            self.bot.user,
            user,
            reason,
            duration,
            unmute_time,
        )

        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            logging.error("Failed to send mute notification for %s", fmt_user(user))

    async def send_tempban_dm(self, user: discord.User, guild: discord.Guild, reason: str, duration: str, unban_time: datetime):
        """Send tempban notification DM to user"""
        try:
            embed = build_tempban_dm_embed(user, guild, reason, duration, unban_time)

            # Create view with rejoin button if invite link is set
            view = None
            invite_link = self.settings.get('invite_link')
            if invite_link:
                view = RejoinServerView(invite_link, t('ban.rejoin_button_label'))

            # Send DM
            await user.send(embed=embed, view=view)
            logging.info("Sent tempban DM to %s", fmt_user(user))

        except discord.Forbidden:
            logging.warning("Cannot send DM to %s - DMs disabled or blocked", fmt_user(user))
        except Exception as e:
            logging.error("Failed to send tempban DM to %s: %s", fmt_user(user), e)

    async def send_mute_dm(self, user: discord.User, guild: discord.Guild, reason: str, duration: str, unmute_time: datetime):
        """Send mute notification DM to user"""
        try:
            embed = build_mute_dm_embed(user, guild, reason, duration, unmute_time)

            # Send DM
            await user.send(embed=embed)
            logging.info("Sent mute DM to %s", fmt_user(user))

        except discord.Forbidden:
            logging.warning("Cannot send DM to %s - DMs disabled or blocked", fmt_user(user))
        except Exception as e:
            logging.error("Failed to send mute DM to %s: %s", fmt_user(user), e)
