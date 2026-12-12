"""Persisted temporary bans have one timer per guild member and a periodic sweep."""

import asyncio
import logging
from datetime import UTC, datetime
from weakref import WeakValueDictionary

import discord

from bot.utils import fmt_guild, fmt_user
from bot.utils.task_helpers import cancel_and_wait


def unban_time(value: datetime | str) -> datetime:
    timestamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=UTC)


class UnbanScheduler:
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self.timers = {}
        self._locks = WeakValueDictionary()
        self.stopping = False

    def member_lock(self, guild_id, user_id):
        """Serialize manual actions, spam defense and expiry for the same member."""
        return self._locks.setdefault((guild_id, user_id), asyncio.Lock())

    async def close(self):
        self.stopping = True
        await cancel_and_wait(*self.timers.values())
        self.timers.clear()

    def cancel(self, guild_id, user_id):
        timer = self.timers.pop((guild_id, user_id), None)
        if timer is not None:
            timer.cancel()

    def schedule(self, guild, user, deadline, ban_id):
        # A listener awaiting Discord during unload may finish after close.
        if self.stopping:
            return
        self.cancel(guild.id, user.id)
        self.timers[guild.id, user.id] = asyncio.create_task(self._run(guild, user, deadline, ban_id))

    async def _run(self, guild, user, deadline, ban_id):
        key = guild.id, user.id
        try:
            await discord.utils.sleep_until(deadline)
            await self._expire(guild, user, deadline, ban_id, startup=False)
        except Exception:
            logging.exception("Failed to process scheduled unban of %s in %s", fmt_user(user), fmt_guild(guild))
        finally:
            if self.timers.get(key) is asyncio.current_task():
                self.timers.pop(key)

    async def _expire(self, guild, user, deadline, ban_id, *, startup):
        async with self.member_lock(guild.id, user.id):
            # The DB reuses a user's row id for a later term. A stale snapshot
            # or timer must never remove a replacement ban.
            current = await self.db.get_user_tempban(user.id, guild.id)
            if not current or current[0] != ban_id or unban_time(current[6]) != deadline:
                return False
            reason = "Automatic unban after tempban period"
            if startup:
                reason += " (startup recovery)"
            try:
                await guild.unban(user, reason=reason)
                logging.info("Successfully unbanned %s from %s", fmt_user(user), fmt_guild(guild))
            except discord.NotFound:
                logging.info("%s was already unbanned from %s", fmt_user(user), fmt_guild(guild))
            except Exception:
                # The API addresses the member, not the original sanction. A later
                # blind retry could revoke a moderator's replacement permanent ban.
                logging.exception(
                    "Failed to unban %s in %s for tempban %s. Manual review required",
                    fmt_user(user), fmt_guild(guild), ban_id,
                )
            return await self.db.deactivate_tempban(ban_id)

    async def scan(self, *, startup: bool):
        """Restore timers once after READY, then sweep missed deadlines every five minutes."""
        if startup:
            rows = await self.db.get_all_active_tempbans_including_expired()
        else:
            rows = await self.db.get_expired_tempbans()
            if rows:
                logging.info("Processing %s expired tempbans", len(rows))

        recovered = expired = 0
        for ban_id, user_id, guild_id, _, _, _, unban_at, _ in rows:
            if (guild_id, user_id) in self.timers:
                continue
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                # No unban was attempted. Leave this record for the next expiry scan.
                logging.warning("Guild %s unavailable for tempban %s of %s",
                                fmt_guild(guild_id), ban_id, fmt_user(user_id))
                continue

            # Guild.unban only needs the ID. A failed profile lookup must not lose a deadline.
            user = self.bot.get_user(user_id) or discord.Object(id=user_id)
            deadline = unban_time(unban_at)
            if deadline <= discord.utils.utcnow():
                if await self._expire(guild, user, deadline, ban_id, startup=startup):
                    expired += 1
            elif startup and (guild_id, user_id) not in self.timers:
                self.schedule(guild, user, deadline, ban_id)
                recovered += 1
        if startup:
            logging.info("Tempban recovery completed: %s recovered, %s expired and processed", recovered, expired)
