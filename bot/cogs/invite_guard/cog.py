"""Discord entry points, task lifecycle and invite snapshot ownership."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo

import aiohttp
import discord
from discord import app_commands
from discord.app_commands import locale_str
from discord.ext import commands, tasks

from bot.utils import (
    InviteGuardDatabaseManager,
    ShopDatabaseManager,
    check_channel_validity,
    config,
    fmt_guild,
    fmt_user,
)
from bot.utils.invite_guard_db import InviteLinkRecord, InviteLinkSyncSummary
from bot.utils.invite_monthly_db import InviteMonthlyDatabaseManager
from bot.utils.i18n import t
from bot.utils.task_helpers import cancel_and_wait, wait_until_ready_or_stop

from . import leaderboard
from .attribution import attribute_batch, invite_deltas
from .cleanup import InviteCleanupSummary, clean_invites
from .links import InviteSnapshot, invite_record, invite_records
from .monthly import settle_months
from .rewards import pay_pending_rewards
from .settings import (
    DEFAULT_INTERVAL_HOURS,
    DEFAULT_LEADERBOARD_INTERVAL_MINUTES,
    InviteCleanerSettings,
    InviteLeaderboardSettings,
    cleaner_settings,
    leaderboard_settings,
    normalize_invite_code,
)
from .views import format_user_record


def _now_iso() -> str:
    return discord.utils.utcnow().isoformat()


class InviteGuardCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.settings = self._load_settings()
        self.leaderboard_settings = self._load_leaderboard_settings()
        self.db_path = config.get_config('main')['db_path']
        self.db = InviteGuardDatabaseManager(self.db_path)
        self.monthly_db = InviteMonthlyDatabaseManager(self.db_path)
        self._monthly_settlement_lock = asyncio.Lock()
        shop_config = config.get_config('shop', silent=True)
        self.shop_db = ShopDatabaseManager(self.db_path, shop_config if isinstance(shop_config, dict) else {})
        # Last consumed uses for attribution. Leaderboard refreshes update
        # invite_links in SQLite independently of this in-memory baseline.
        self.invite_cache: dict[str, InviteSnapshot] = {}
        self._invite_cache_initialized = False
        self._invite_cache_lock = asyncio.Lock()
        self._runtime_leaderboard_channel_id = self.leaderboard_settings.channel_id
        self._runtime_leaderboard_message_id = self.leaderboard_settings.message_id
        self._pending_joins: list[discord.Member] = []
        self._settle_task: asyncio.Task | None = None
        self._unloading = False

    def _load_settings(self) -> InviteCleanerSettings:
        raw = config.get_config('invite_guard', silent=True)
        return cleaner_settings(raw if isinstance(raw, dict) else {}, config.get_config('main').get('guild_id'))

    def _load_leaderboard_settings(self) -> InviteLeaderboardSettings:
        raw = config.get_config('invite_guard', silent=True)
        return leaderboard_settings(raw if isinstance(raw, dict) else {}, self._load_settings())

    async def cog_load(self):
        self._unloading = False
        await self.db.initialize_database()
        settings = self.leaderboard_settings
        if settings.reward_points_per_invite > 0 or settings.monthly_enabled or (
            settings.enabled and await self.db.pending_rewards(settings.guild_id)
        ):
            await self.shop_db.initialize_database()
        if settings.enabled and settings.monthly_enabled:
            await self.monthly_db.ensure_tracking(
                settings.guild_id, discord.utils.utcnow(), settings.monthly_timezone,
            )
            self.invite_monthly_task.change_interval(
                time=time(0, tzinfo=ZoneInfo(settings.monthly_timezone)),
            )
            self.invite_monthly_task.start()

        self._apply_loop_interval(self.settings)
        if self.settings.enabled and not self.invite_cleanup_task.is_running():
            self.invite_cleanup_task.start()
            logging.info(
                "[InviteCleaner] Scheduled cleanup every %s hour(s) for %s.",
                self.settings.interval_hours,
                fmt_guild(self.settings.guild_id),
            )
        else:
            logging.info("[InviteCleaner] Scheduled cleanup is disabled by config.")

        self._apply_leaderboard_loop_interval(settings)
        if settings.enabled and not self.invite_leaderboard_task.is_running():
            self.invite_leaderboard_task.start()
            logging.info(
                "[InviteLeaderboard] Scheduled sync every %s minute(s) for %s.",
                settings.interval_minutes,
                fmt_guild(settings.guild_id),
            )
        else:
            logging.info("[InviteLeaderboard] Scheduled leaderboard sync is disabled by config.")

    async def cog_unload(self):
        self._unloading = True
        await cancel_and_wait(
            self.invite_monthly_task, self.invite_cleanup_task, self.invite_leaderboard_task, self._settle_task,
        )
        self._settle_task = None
        self._pending_joins.clear()
        self._invite_cache_initialized = False
        self.invite_cache.clear()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self.leaderboard_settings.enabled or self._invite_cache_initialized:
            return
        await self.initialize_invite_cache(source="ready")

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        settings = self._load_leaderboard_settings()
        if not settings.enabled:
            return

        guild = getattr(invite, "guild", None)
        if guild is None or guild.id != settings.guild_id:
            return

        now = _now_iso()
        record = invite_record(guild.id, invite, settings)
        if record is None:
            return

        try:
            async with self._invite_cache_lock:
                await self.db.upsert_invite_link(guild.id, record, now)
                self.invite_cache.setdefault(record.code, InviteSnapshot.from_record(record))
            logging.info(
                "[InviteLeaderboard] Recorded new invite %s for %s by %s.",
                record.code,
                fmt_guild(guild),
                fmt_user(getattr(invite, "inviter", None) or record.inviter_id),
            )
        except Exception as e:
            logging.error(
                "[InviteLeaderboard] Failed to persist invite create %s in %s: %s",
                record.code,
                fmt_guild(guild),
                e,
                exc_info=True,
            )

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite):
        settings = self._load_leaderboard_settings()
        if not settings.enabled:
            return

        guild = getattr(invite, "guild", None)
        if guild is None or guild.id != settings.guild_id:
            return

        code = normalize_invite_code(getattr(invite, "code", ""))
        if not code:
            return

        try:
            async with self._invite_cache_lock:
                await self.db.mark_invite_inactive(guild.id, code, _now_iso())
                self.invite_cache.pop(code, None)
            logging.info("[InviteLeaderboard] Marked invite %s inactive in %s.", code, fmt_guild(guild))
        except Exception as e:
            logging.error(
                "[InviteLeaderboard] Failed to mark deleted invite %s in %s: %s",
                code,
                fmt_guild(guild),
                e,
                exc_info=True,
            )

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        settings = self._load_leaderboard_settings()
        if not settings.enabled or member.guild.id != settings.guild_id:
            return

        now = _now_iso()
        try:
            await self.db.record_member_join(member.guild.id, member.id, now)
        except Exception as e:
            logging.error(
                "[InviteLeaderboard] Failed to record join for %s in %s: %s",
                fmt_user(member),
                fmt_guild(member.guild),
                e,
                exc_info=True,
            )
            return

        # Locked members still consume a use on rejoin. Include them in the
        # snapshot, and let the database enforce the one-time attribution.
        if not self._invite_cache_initialized:
            await self.initialize_invite_cache(source="join-before-cache")

        if not self._unloading:
            self._enqueue_pending_join(member, settings)

    def _enqueue_pending_join(self, member: discord.Member, settings: InviteLeaderboardSettings) -> None:
        if member.id not in {existing.id for existing in self._pending_joins}:
            self._pending_joins.append(member)

        if self._settle_task is None or self._settle_task.done():
            self._settle_task = asyncio.create_task(
                self._run_settlement_after_window(settings.attribution_batch_window_seconds)
            )

    async def _run_settlement_after_window(self, window_seconds: float) -> None:
        # No await between observing an empty queue and returning. A join
        # arriving during a fetch or payout is handled in the next iteration.
        while self._pending_joins:
            if window_seconds > 0:
                await asyncio.sleep(window_seconds)
            try:
                await self._settle_pending_joins()
            except Exception:
                logging.exception("[InviteLeaderboard] Pending join settlement failed.")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        settings = self._load_leaderboard_settings()
        if not settings.enabled or member.guild.id != settings.guild_id:
            return

        try:
            await self.db.record_member_leave(member.guild.id, member.id, _now_iso())
        except Exception as e:
            logging.error(
                "[InviteLeaderboard] Failed to record leave for %s in %s: %s",
                fmt_user(member),
                fmt_guild(member.guild),
                e,
                exc_info=True,
            )

    @tasks.loop(hours=DEFAULT_INTERVAL_HOURS)
    async def invite_cleanup_task(self):
        await self.run_cleanup(source="scheduled")

    @invite_cleanup_task.before_loop
    async def before_invite_cleanup_task(self):
        await wait_until_ready_or_stop(
            self.bot,
            self.invite_cleanup_task,
            'InviteGuardCog.invite_cleanup_task',
        )

    @tasks.loop(minutes=DEFAULT_LEADERBOARD_INTERVAL_MINUTES)
    async def invite_leaderboard_task(self):
        settings = self._load_leaderboard_settings()
        self.leaderboard_settings = settings
        self._apply_leaderboard_loop_interval(settings)
        if not settings.enabled:
            return

        # The loop runs as soon as the bot is ready, including after reload.
        # Recover old payments even if Discord invite lookup is unavailable.
        await pay_pending_rewards(self, settings)
        await self.sync_invite_links(settings=settings, source="scheduled")
        await self._settle_monthly_safely(settings)
        await self.update_leaderboard_message(settings=settings)

    async def _settle_monthly_safely(self, settings):
        try:
            await settle_months(self, settings)
        except Exception:
            logging.exception('[InviteMonthly] Settlement interrupted; frozen payments will be retried.')

    @tasks.loop(hours=24)
    async def invite_monthly_task(self):
        settings = self._load_leaderboard_settings()
        await self._settle_monthly_safely(settings)
        if settings.enabled and settings.monthly_enabled:
            await self.update_leaderboard_message(settings=settings)

    @invite_monthly_task.before_loop
    async def before_invite_monthly_task(self):
        if not await wait_until_ready_or_stop(self.bot, self.invite_monthly_task, 'InviteGuardCog.invite_monthly_task'):
            return
        # Catch up missed month boundaries when the bot was offline.
        await self._settle_monthly_safely(self._load_leaderboard_settings())

    @invite_leaderboard_task.before_loop
    async def before_invite_leaderboard_task(self):
        if not await wait_until_ready_or_stop(
            self.bot,
            self.invite_leaderboard_task,
            'InviteGuardCog.invite_leaderboard_task',
        ):
            return
        if self.leaderboard_settings.enabled and not self._invite_cache_initialized:
            await self.initialize_invite_cache(source="task-before-loop")

    @app_commands.command(
        name="invite_sync",
        description=locale_str(
            "Sync current Discord invite links and refresh the leaderboard",
            key="invite_guard.invite_sync.description",
        ),
    )
    async def invite_sync(self, interaction: discord.Interaction):
        if not await check_channel_validity(interaction):
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        settings = self._load_leaderboard_settings()
        summary = await self.sync_invite_links(settings=settings, source="manual")
        if summary is None:
            await interaction.followup.send(t('invite_guard.messages.sync_failed'), ephemeral=True)
            return
        message_id = await self.update_leaderboard_message(settings=settings)
        await interaction.followup.send(
            t(
                'invite_guard.messages.sync_summary',
                scanned=summary.scanned,
                inserted=summary.inserted,
                updated=summary.updated,
                marked_inactive=summary.marked_inactive,
                message_id=message_id or t('invite_guard.labels.none'),
            ),
            ephemeral=True,
        )

    @app_commands.command(
        name="invite_check_user",
        description=locale_str(
            "Show invite attribution and leaderboard stats for a member",
            key="invite_guard.invite_check_user.description",
        ),
    )
    @app_commands.describe(
        member=locale_str(
            "Member to inspect.",
            key="invite_guard.invite_check_user.params.member",
        ),
    )
    async def invite_check_user(self, interaction: discord.Interaction, member: discord.Member):
        if not await check_channel_validity(interaction):
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        settings = self._load_leaderboard_settings()
        record = await self.db.get_user(settings.guild_id, member.id)
        if record is None:
            await interaction.followup.send(t('invite_guard.messages.user_not_found'), ephemeral=True)
            return
        await interaction.followup.send(format_user_record(record), ephemeral=True)

    @app_commands.command(
        name="invite_create_embed",
        description=locale_str(
            "Create a new invite leaderboard panel in a channel",
            key="invite_guard.invite_create_embed.description",
        ),
    )
    @app_commands.describe(
        channel=locale_str(
            "Channel where the invite leaderboard panel should be created.",
            key="invite_guard.invite_create_embed.params.channel",
        ),
    )
    async def invite_create_embed(self, interaction: discord.Interaction, channel: discord.TextChannel):
        if not await check_channel_validity(interaction):
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        settings = self._load_leaderboard_settings()
        if channel.guild.id != settings.guild_id:
            await interaction.followup.send(t('invite_guard.messages.channel_wrong_guild'), ephemeral=True)
            return

        summary = await self.sync_invite_links(settings=settings, source="manual-create-panel")
        message_id = await self.update_leaderboard_message(
            settings=settings,
            channel_id=channel.id,
            create_new=True,
        )
        await interaction.followup.send(
            t(
                'invite_guard.messages.create_panel',
                scanned=summary.scanned if summary else 0,
                channel=channel.mention,
                message_id=message_id or t('invite_guard.labels.none'),
            ),
            ephemeral=True,
        )

    async def run_cleanup(
        self,
        *,
        dry_run: bool | None = None,
        source: str = "manual",
        respect_enabled: bool = True,
        now: datetime | None = None,
        settings: InviteCleanerSettings | None = None,
    ) -> InviteCleanupSummary:
        settings = settings or self._load_settings()
        self.settings = settings
        self._apply_loop_interval(settings)

        effective_dry_run = settings.dry_run if dry_run is None else bool(dry_run)
        summary = InviteCleanupSummary(dry_run=effective_dry_run)

        if respect_enabled and not settings.enabled:
            logging.info("[InviteCleaner] Cleanup skipped because invite_guard.enabled is false.")
            return summary

        guild = self._get_target_guild(settings)
        invites = None if guild is None else await self._fetch_guild_invites(guild, log_prefix="[InviteCleaner]")
        if invites is None:
            summary.failed += 1
        else:
            await clean_invites(self.bot, guild, invites, settings, summary, now)
        summary.log(source)
        return summary

    async def initialize_invite_cache(self, *, source: str) -> InviteLinkSyncSummary | None:
        async with self._invite_cache_lock:
            if self._invite_cache_initialized:
                return None

            settings = self._load_leaderboard_settings()
            if not settings.enabled:
                return None

            return await self._sync_invite_links_locked(settings=settings, source=source)

    async def sync_invite_links(
        self,
        *,
        settings: InviteLeaderboardSettings | None = None,
        source: str,
    ) -> InviteLinkSyncSummary | None:
        async with self._invite_cache_lock:
            return await self._sync_invite_links_locked(settings=settings, source=source)

    async def _sync_invite_links_locked(
        self,
        *,
        settings: InviteLeaderboardSettings | None = None,
        source: str,
    ) -> InviteLinkSyncSummary | None:
        """Refresh the leaderboard and seed missing attribution counters."""
        settings = settings or self._load_leaderboard_settings()
        guild = self._get_target_guild(settings)
        if guild is None:
            return None

        invites = await self._fetch_guild_invites(guild, log_prefix="[InviteLeaderboard]")
        if invites is None:
            return None

        records = invite_records(guild.id, invites, settings)
        summary = await self._persist_invite_snapshot(guild.id, records, _now_iso(), source=source)
        if summary is None:
            return None
        # A successful sync repairs a lookup gap or a missed invite-create event.
        # Only settlement may advance a known counter, even before a join is queued.
        for record in records:
            if record.code not in self.invite_cache:
                self.invite_cache[record.code] = InviteSnapshot.from_record(record)
        self._invite_cache_initialized = True
        logging.info(
            "[InviteLeaderboard] source=%s scanned=%s inserted=%s updated=%s marked_inactive=%s",
            source,
            summary.scanned,
            summary.inserted,
            summary.updated,
            summary.marked_inactive,
        )
        return summary

    async def update_leaderboard_message(
        self,
        *,
        settings: InviteLeaderboardSettings | None = None,
        channel_id: int | None = None,
        create_new: bool = False,
    ) -> int | None:
        settings = settings or self._load_leaderboard_settings()
        if not settings.enabled:
            return None
        effective_channel_id = channel_id or self._runtime_leaderboard_channel_id or settings.channel_id
        if not effective_channel_id:
            logging.warning("[InviteLeaderboard] No leaderboard channel configured.")
            return None
        if settings.message_id and not self._runtime_leaderboard_message_id and not create_new:
            self._runtime_leaderboard_message_id = settings.message_id

        channel = await leaderboard.message_channel(self.bot, effective_channel_id)
        if channel is None:
            return None

        view = await self._build_leaderboard_view(settings)
        message_id = None if create_new else (self._runtime_leaderboard_message_id or settings.message_id)
        published = await leaderboard.publish(channel, message_id, view)
        if published is not None:
            self._runtime_leaderboard_channel_id = channel.id
            self._runtime_leaderboard_message_id = published
        return published

    async def _build_leaderboard_view(self, settings: InviteLeaderboardSettings) -> discord.ui.LayoutView:
        # Snapshot all rows first. Counts can change while Discord resolves accounts.
        candidates = await self.db.get_leaderboard(settings.guild_id, limit=None)
        monthly_db = self.monthly_db if settings.monthly_enabled else None
        return await leaderboard.build_view(self.bot, settings, candidates, monthly_db)

    async def _persist_invite_snapshot(
        self,
        guild_id: int,
        records: list[InviteLinkRecord],
        now: str,
        *,
        source: str,
    ) -> InviteLinkSyncSummary | None:
        try:
            return await self.db.sync_invite_links(guild_id, records, now)
        except Exception as e:
            logging.error(
                "[InviteLeaderboard] Failed to persist invite snapshot from %s for %s: %s",
                source,
                fmt_guild(guild_id),
                e,
                exc_info=True,
            )
            return None

    async def _settle_pending_joins(self) -> None:
        async with self._invite_cache_lock:
            if not self._pending_joins:
                return
            batch, self._pending_joins = self._pending_joins, []
            settings = self._load_leaderboard_settings()
            guild = batch[0].guild
            now = _now_iso()
            invites = await self._fetch_guild_invites(guild)
            if invites is None:
                # A failed lookup leaves an unknown gap. Never apply those uses
                # to the next member as if the failed batch had not happened.
                self.invite_cache.clear()
                self._invite_cache_initialized = False
                deltas = []
            else:
                records = invite_records(guild.id, invites, settings)
                deltas = invite_deltas(records, self.invite_cache)
                self.invite_cache = {record.code: InviteSnapshot.from_record(record) for record in records}
                self._invite_cache_initialized = True
                await self._persist_invite_snapshot(guild.id, records, now, source="member_join_settlement")
            await attribute_batch(self.db, batch, deltas, settings, now)

        # No invite lock or SQLite write transaction is held during Shop or DM I/O.
        await pay_pending_rewards(self, settings)

    async def _fetch_guild_invites(
        self,
        guild: discord.Guild,
        *,
        log_prefix: str = "[InviteLeaderboard]",
    ) -> list[discord.Invite] | None:
        try:
            return await guild.invites()
        except discord.Forbidden:
            logging.error(
                "%s Cannot list invites for %s. The bot needs permission to view server invites; "
                "usually Manage Guild / Manage Server is required.",
                log_prefix,
                fmt_guild(guild),
            )
        except (discord.HTTPException, aiohttp.ClientError, OSError) as e:
            logging.error("%s Failed to list invites for %s: %s", log_prefix, fmt_guild(guild), e)
        return None

    def _get_target_guild(self, settings: InviteCleanerSettings | InviteLeaderboardSettings) -> discord.Guild | None:
        if settings.guild_id is None:
            logging.warning("[InviteGuard] No target guild configured; set main.guild_id.")
            return None

        guild = self.bot.get_guild(settings.guild_id)
        if guild is None:
            logging.warning(
                "[InviteGuard] Target guild %s was not found in bot cache; operation skipped.",
                fmt_guild(settings.guild_id),
            )
            return None
        return guild

    def _apply_loop_interval(self, settings: InviteCleanerSettings) -> None:
        if self.invite_cleanup_task.hours != settings.interval_hours:
            self.invite_cleanup_task.change_interval(hours=settings.interval_hours)

    def _apply_leaderboard_loop_interval(self, settings: InviteLeaderboardSettings) -> None:
        if self.invite_leaderboard_task.minutes != settings.interval_minutes:
            self.invite_leaderboard_task.change_interval(minutes=settings.interval_minutes)
