"""Automatic @everyone defense. Only genuine, non-exempt pings can trigger a ban."""

import logging

import discord

from bot.utils import config, fmt_channel, fmt_guild, fmt_user
from bot.utils.i18n import t

from .service import Moderation, TempbanWriteError, member_has_ban_permission, parse_duration


def deletion_window(settings: dict) -> int | None:
    seconds = settings.get('delete_message_seconds')
    if seconds is None:
        days = settings.get('delete_message_days')
        if days is None:
            return 3600
        if not isinstance(days, int) or isinstance(days, bool) or not 0 <= days <= 7:
            logging.error("Invalid BanCog spam_defense.delete_message_days value: %r", days)
            return None
        return days * 86400
    if not isinstance(seconds, int) or isinstance(seconds, bool) or not 0 <= seconds <= 604800:
        logging.error("Invalid BanCog spam_defense.delete_message_seconds value: %r", seconds)
        return None
    return seconds


class SpamDefense:
    def __init__(self, actions: Moderation):
        self.actions = actions
        self.pending = set()

    def _exempt(self, author, guild, admin_channel_id) -> bool | None:
        if author.id == guild.owner_id or member_has_ban_permission(author, self.actions.settings):
            return True
        if not admin_channel_id:
            return False
        channel = guild.get_channel(admin_channel_id) or self.actions.bot.get_channel(admin_channel_id)
        return channel.permissions_for(author).send_messages if channel else None

    async def handle(self, message: discord.Message):
        settings = self.actions.settings.get('spam_defense', {})
        if not isinstance(settings, dict) or not settings.get('enabled', False):
            return
        user, guild = message.author, message.guild
        if guild is None or user.bot or getattr(message, 'webhook_id', None) is not None:
            return
        if not message.mention_everyone or '@everyone' not in message.content.lower():
            return

        main = config.get_config('main')
        if main.get('guild_id') and guild.id != main['guild_id']:
            return
        admin_channel_id = main.get('admin_channel_id')
        exempt = self._exempt(user, guild, admin_channel_id)
        if exempt is None:
            logging.warning(
                "Skipping automatic ban for %s in %s, cannot check exemption in %s",
                fmt_user(user), fmt_guild(guild), fmt_channel(admin_channel_id),
            )
            return
        if exempt:
            logging.info("Ignored @everyone spam defense for administrator %s in %s", fmt_user(user), fmt_guild(guild))
            return

        key = (guild.id, user.id)
        if key in self.pending:
            return
        duration = str(settings.get('tempban_duration', '1d')).strip()
        period = parse_duration(duration)
        if period is None:
            logging.error("Invalid BanCog spam_defense.tempban_duration value: %r", duration)
            return
        seconds = deletion_window(settings)
        if seconds is None:
            return

        reason = t('ban.spam_defense_reason').format(channel=message.channel.mention)
        self.pending.add(key)
        try:
            deadline = await self.actions.tempban(guild, user, reason, duration, period, delete_seconds=seconds)
            if deadline is None:
                logging.warning(
                    "Skipped @everyone spam defense for %s in %s: active tempban already exists",
                    fmt_user(user), fmt_guild(guild),
                )
                return
            await self.actions.send_ban_notification(user, reason, duration, deadline)
            logging.warning(
                "%s automatically tempbanned for %s after @everyone spam in %s at %s",
                fmt_user(user), duration, fmt_guild(guild), fmt_channel(message.channel),
            )
        except TempbanWriteError:
            return  # The shared action already logged the rollback outcome.
        except discord.Forbidden:
            logging.error("Bot lacks permission to apply @everyone spam defense to %s in %s", fmt_user(user), fmt_guild(guild))
        except discord.HTTPException as exc:
            logging.error("Discord rejected @everyone spam defense for %s in %s: %s", fmt_user(user), fmt_guild(guild), exc)
        except Exception:
            logging.exception("Unexpected @everyone spam-defense failure for %s in %s", fmt_user(user), fmt_guild(guild))
        finally:
            self.pending.discard(key)
