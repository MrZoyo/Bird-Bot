import asyncio
import re
from pathlib import Path
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import discord
import pytest

from bot.cogs.invite_guard import cog as invite_guard_cog
from bot.cogs.invite_guard.cog import (
    InviteCleanerSettings,
    InviteGuardCog,
    InviteLeaderboardSettings,
    InviteSnapshot,
)
from bot.utils.invite_guard_db import InviteGuardDatabaseManager
from bot.utils.shop_db import ShopDatabaseManager
from bot.utils.invite_monthly_db import InviteMonthlyDatabaseManager
from bot.utils.db_connect import connect_database
from bot.utils.i18n import t
from bot.cogs.invite_guard.monthly import settle_months


NOW = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)


class FakeBot:
    def __init__(self, guild):
        self.guild = guild
        self.owner_ids = set()
        self.admin_channel = None
        self.channels = {}
        self.users = {}
        self.user = SimpleNamespace(id=9999, display_avatar=SimpleNamespace(url="https://cdn.example.test/bot.png"))

    def get_guild(self, guild_id):
        return self.guild if self.guild.id == guild_id else None

    def get_channel(self, channel_id):
        if channel_id in self.channels:
            return self.channels[channel_id]
        if self.admin_channel and self.admin_channel.id == channel_id:
            return self.admin_channel
        return None

    async def fetch_channel(self, channel_id):
        channel = self.get_channel(channel_id)
        if channel is None:
            raise discord.NotFound(SimpleNamespace(status=404, reason="missing"), "not found")
        return channel

    def get_user(self, user_id):
        return self.users.get(user_id)

    async def fetch_user(self, user_id):
        user = self.users.get(user_id)
        if user is None:
            raise discord.NotFound(SimpleNamespace(status=404, reason="missing"), "not found")
        return user

    async def is_owner(self, user):
        return getattr(user, "id", None) in self.owner_ids


class FakeUser:
    def __init__(self, user_id, name="user", *, bot=False):
        self.id = user_id
        self.bot = bot
        self.display_name = name
        self.name = name
        self.mention = f"<@{user_id}>"
        self.sent = []
        self.send_exception = None

    async def send(self, *args, **kwargs):
        if self.send_exception is not None:
            raise self.send_exception
        self.sent.append({"args": args, "kwargs": kwargs})


class FakeGuild:
    def __init__(self, invites):
        self.id = 123
        self.name = "Test Guild"
        self._invites = invites
        self.members = {}

    async def invites(self):
        return self._invites

    def get_member(self, user_id):
        return self.members.get(user_id)

    async def fetch_member(self, user_id):
        member = self.members.get(user_id)
        if member is None:
            raise discord.NotFound(SimpleNamespace(status=404, reason="missing"), "not found")
        return member


class FakeInvite:
    def __init__(
        self,
        code,
        created_at,
        *,
        inviter=None,
        uses=0,
        guild=None,
        channel=None,
        delete_exception=None,
    ):
        self.code = code
        self.created_at = created_at
        self.inviter = inviter
        self.uses = uses
        self.max_age = 2_592_000
        self.max_uses = 0
        self.temporary = False
        self.guild = guild
        self.channel = channel
        self.delete_exception = delete_exception
        self.deleted_reasons = []

    async def delete(self, *, reason=None):
        if self.delete_exception:
            raise self.delete_exception
        self.deleted_reasons.append(reason)


class FakeResponse:
    def __init__(self, events):
        self.events = events

    async def defer(self, *, ephemeral=False, thinking=False):
        self.events.append(("defer", ephemeral, thinking))


class FakeFollowup:
    def __init__(self, events):
        self.events = events
        self.messages = []

    async def send(self, content=None, *, ephemeral=False):
        self.events.append(("followup", content, ephemeral))
        self.messages.append({"content": content, "ephemeral": ephemeral})


class FakeInteraction:
    def __init__(self, events):
        self.user = SimpleNamespace(id=10, display_name="Admin", name="admin")
        self.channel_id = 999
        self.response = FakeResponse(events)
        self.followup = FakeFollowup(events)


class FakeMessage:
    def __init__(self, message_id):
        self.id = message_id
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


class FakeChannel:
    def __init__(self, channel_id, guild=None):
        self.id = channel_id
        self.name = "leaderboard"
        self.guild = guild
        self.mention = f"<#{channel_id}>"
        self.messages = {}
        self.sent_messages = []

    async def fetch_message(self, message_id):
        if message_id not in self.messages:
            raise discord.NotFound(SimpleNamespace(status=404, reason="missing"), "not found")
        return self.messages[message_id]

    async def send(self, content=None, **kwargs):
        message = FakeMessage(999)
        message.edits.append({"content": content, **kwargs})
        self.messages[message.id] = message
        self.sent_messages.append({"content": content, **kwargs})
        return message


class FakeShopDB:
    def __init__(self):
        self.transactions = []

    async def initialize_database(self):
        return None

    async def update_user_balance_with_record(
        self, user_id, amount, operation_type, operator_id, note=None, *, idempotency_key,
    ):
        assert idempotency_key
        self.transactions.append(
            {
                "user_id": user_id,
                "amount": amount,
                "operation_type": operation_type,
                "operator_id": operator_id,
                "note": note,
            }
        )
        return sum(transaction["amount"] for transaction in self.transactions if transaction["user_id"] == user_id)


def _settings(**overrides):
    data = {
        "enabled": True,
        "guild_id": 123,
        "max_age_days": 3,
        "interval_hours": 24,
        "dry_run": False,
        "invite_code_whitelist": frozenset(),
        "invite_creator_whitelist": frozenset(),
        "audit_reason": "cleanup after {max_age_days} days",
    }
    data.update(overrides)
    return InviteCleanerSettings(**data)


def _build_cog(bot):
    cog = object.__new__(InviteGuardCog)
    cog.bot = bot
    cog.settings = _settings()
    return cog


def _leaderboard_settings(**overrides):
    data = {
        "enabled": True,
        "guild_id": 123,
        "channel_id": None,
        "message_id": None,
        "interval_minutes": 5,
        "top_n": 15,
        "ignored_codes": frozenset(),
        "ignored_inviter_ids": frozenset(),
        "unknown_allow_reattribution": True,
        "ambiguous_allow_reattribution": True,
        "require_single_delta_for_attribution": True,
        "reward_points_per_invite": 60,
        "pooled_attribution_enabled": True,
        # Tests settle synchronously via cog._settle_pending_joins(), so the batch
        # window is irrelevant to them; keep it at 0 to avoid any real sleep.
        "attribution_batch_window_seconds": 0,
        "reward_notification_enabled": True,
        "reward_notification_image": "invite_reward.png",
        "monthly_enabled": False,
    }
    data.update(overrides)
    return InviteLeaderboardSettings(**data)


async def _build_leaderboard_cog(tmp_path, guild, settings=None):
    bot = FakeBot(guild)
    cog = _build_cog(bot)
    cog.leaderboard_settings = settings or _leaderboard_settings()
    cog.db = InviteGuardDatabaseManager(str(tmp_path / "invite_guard.db"))
    await cog.db.initialize_database()
    cog.shop_db = FakeShopDB()
    cog.invite_cache = {}
    cog._invite_cache_initialized = True
    cog._invite_cache_lock = asyncio.Lock()
    cog._pending_joins = []
    cog._settle_task = None
    cog._unloading = False
    cog._runtime_leaderboard_channel_id = cog.leaderboard_settings.channel_id
    cog._runtime_leaderboard_message_id = cog.leaderboard_settings.message_id
    cog._load_leaderboard_settings = lambda: cog.leaderboard_settings
    return cog


async def _join_and_settle(cog, member):
    """Drive on_member_join then synchronously settle the pending batch.

    Mirrors production behavior (join enqueues, a background task settles after
    attribution_batch_window_seconds) without depending on real wall-clock sleep.
    """
    await InviteGuardCog.on_member_join(cog, member)
    if cog._settle_task is not None:
        await cog._settle_task
    else:
        await cog._settle_pending_joins()


def _http_exception():
    response = SimpleNamespace(status=500, reason="server error")
    return discord.HTTPException(response, "boom")


@pytest.mark.parametrize("options, points", [
    ({}, 60),
    ({"guild_id": 222, "leaderboard_guild_id": 333, "reward_points_per_invite": 75}, 75),
])
def test_invite_guard_uses_main_guild_and_configured_reward(monkeypatch, options, points):
    configs = {
        "main": {"guild_id": 111},
        "invite_guard": {"leaderboard_channel_id": 444, **options},
    }
    monkeypatch.setattr(invite_guard_cog.config, "get_config", lambda name, silent=False: configs[name])
    monkeypatch.setenv("INVITE_LEADERBOARD_GUILD_ID", "555")
    monkeypatch.setenv("INVITE_CLEANER_GUILD_ID", "666")

    cog = object.__new__(InviteGuardCog)
    assert cog._load_settings().guild_id == 111
    leaderboard = cog._load_leaderboard_settings()
    assert leaderboard.guild_id == 111
    assert leaderboard.channel_id == 444
    assert leaderboard.top_n == 15
    assert leaderboard.reward_points_per_invite == points


def test_run_cleanup_deletes_only_expired_non_whitelisted_invites():
    async def scenario():
        old = FakeInvite("old", NOW - timedelta(days=4), inviter=SimpleNamespace(id=1, name="user"))
        young = FakeInvite("young", NOW - timedelta(days=2))
        no_created_at = FakeInvite("missing", None)
        code_whitelist = FakeInvite("official", NOW - timedelta(days=30))
        user_whitelist = FakeInvite("admin-made", NOW - timedelta(days=30), inviter=SimpleNamespace(id=42, name="admin"))
        no_creator = FakeInvite("unknown", NOW - timedelta(days=7))
        guild = FakeGuild([old, young, no_created_at, code_whitelist, user_whitelist, no_creator])
        cog = _build_cog(FakeBot(guild))

        summary = await cog.run_cleanup(
            now=NOW,
            settings=_settings(
                invite_code_whitelist=frozenset({"official"}),
                invite_creator_whitelist=frozenset({42}),
            ),
        )

        assert summary.scanned == 6
        assert summary.skipped_missing_creator == 1
        assert no_creator.deleted_reasons == []
        assert summary.deleted == 1
        assert summary.skipped_young == 1
        assert summary.skipped_missing_created_at == 1
        assert summary.skipped_whitelist == 2
        assert summary.failed == 0
        assert old.deleted_reasons == ["cleanup after 3 days"]
        assert young.deleted_reasons == []
        assert no_created_at.deleted_reasons == []
        assert code_whitelist.deleted_reasons == []
        assert user_whitelist.deleted_reasons == []

    asyncio.run(scenario())


def test_dry_run_reports_would_delete_without_deleting():
    async def scenario():
        old = FakeInvite("old", NOW - timedelta(days=4), inviter=FakeUser(1))
        guild = FakeGuild([old])
        cog = _build_cog(FakeBot(guild))

        summary = await cog.run_cleanup(now=NOW, dry_run=True, settings=_settings())

        assert summary.scanned == 1
        assert summary.deleted == 0
        assert summary.would_delete == 1
        assert old.deleted_reasons == []

    asyncio.run(scenario())


def test_single_delete_failure_does_not_stop_remaining_invites():
    async def scenario():
        failing = FakeInvite("failing", NOW - timedelta(days=4), inviter=FakeUser(1), delete_exception=_http_exception())
        ok = FakeInvite("ok", NOW - timedelta(days=5), inviter=FakeUser(1))
        guild = FakeGuild([failing, ok])
        cog = _build_cog(FakeBot(guild))

        summary = await cog.run_cleanup(now=NOW, settings=_settings())

        assert summary.scanned == 2
        assert summary.deleted == 1
        assert summary.failed == 1
        assert ok.deleted_reasons == ["cleanup after 3 days"]

    asyncio.run(scenario())


def test_admin_channel_access_whitelists_invite_creator(monkeypatch):
    async def scenario():
        monkeypatch.setattr(invite_guard_cog.config, "get_config", lambda name: {"admin_channel_id": 999})
        creator = SimpleNamespace(id=42, display_name="Admin", name="admin")
        member = SimpleNamespace(
            id=42,
            display_name="Admin",
            name="admin",
            guild_permissions=SimpleNamespace(administrator=False),
        )
        old = FakeInvite("admin-made", NOW - timedelta(days=30), inviter=creator)
        guild = FakeGuild([old])
        guild.members[42] = member
        bot = FakeBot(guild)
        bot.admin_channel = SimpleNamespace(
            id=999,
            name="admin",
            permissions_for=lambda checked_member: SimpleNamespace(view_channel=checked_member.id == 42),
        )
        cog = _build_cog(bot)

        summary = await cog.run_cleanup(now=NOW, settings=_settings())

        assert summary.skipped_whitelist == 1
        bot.admin_channel = None
        summary = await cog.run_cleanup(now=NOW, settings=_settings())
        assert summary.failed == 1
        guild.members.clear()
        with patch.object(guild, "fetch_member", side_effect=_http_exception()):
            summary = await cog.run_cleanup(now=NOW, settings=_settings())
        assert summary.failed == 1
        assert summary.deleted == 0
        assert old.deleted_reasons == []

    asyncio.run(scenario())


def test_member_join_attributes_single_invite_delta_and_locks_rejoins(tmp_path):
    async def scenario():
        guild = FakeGuild([])
        member = SimpleNamespace(id=200, display_name="Newbie", name="newbie", guild=guild)
        cog = await _build_leaderboard_cog(tmp_path, guild)

        # A periodic refresh can discover a code whose creation event was missed.
        invite = FakeInvite("abc", NOW, inviter=FakeUser(100), guild=guild)
        guild._invites = [invite]
        await cog.sync_invite_links(source="scheduled")

        invite.uses += 1
        await _join_and_settle(cog, member)

        joined = await cog.db.get_user(123, 200)
        inviter_record = await cog.db.get_user(123, 100)
        assert joined["attribution_status"] == "attributed"
        assert joined["attribution_locked"] == 1
        assert joined["allow_reattribution"] == 0
        assert joined["invited_by_user_id"] == 100
        assert inviter_record["invited_count"] == 1
        assert cog.shop_db.transactions == [
            {
                "user_id": 100,
                "amount": 60,
                "operation_type": "invite_reward",
                "operator_id": 9999,
                "note": "Invite reward: 200 via abc",
            }
        ]

        invite.uses += 1
        await _join_and_settle(cog, member)

        joined_again = await cog.db.get_user(123, 200)
        inviter_again = await cog.db.get_user(123, 100)
        assert joined_again["join_count"] == 2
        assert inviter_again["invited_count"] == 1
        assert len(cog.shop_db.transactions) == 1
        # A rejoin must consume its own use before the next new member arrives.
        invite.uses += 1
        await _join_and_settle(cog, SimpleNamespace(id=201, guild=guild))
        assert (await cog.db.get_user(123, 201))["invited_by_user_id"] == 100
        assert len(cog.shop_db.transactions) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("pooled", [False, True], ids=["direct", "pooled"])
def test_invite_rewards_recover_once_across_shop_and_ack_failures(tmp_path, pooled):
    async def scenario():
        guild = FakeGuild([])
        inviter = FakeUser(100)
        codes = [("abc", inviter)]
        if pooled:
            codes.extend([("second", inviter), ("other", FakeUser(101))])
        guild._invites = [FakeInvite(code, NOW, inviter=user, guild=guild) for code, user in codes]
        points = 120 if pooled else 60

        async def open_cog(rate):
            settings = _leaderboard_settings(channel_id=555, message_id=777, reward_points_per_invite=rate)
            cog = await _build_leaderboard_cog(tmp_path, guild, settings)
            cog.bot.users = {user.id: user for _, user in codes}
            cog.bot.channels[555] = FakeChannel(555, guild)
            cog.bot.channels[555].messages[777] = FakeMessage(777)
            cog.shop_db = ShopDatabaseManager(cog.db.db_path)
            await cog.shop_db.initialize_database()
            return cog

        cog = await open_cog(60)
        try:
            cog._invite_cache_initialized = False
            await cog.initialize_invite_cache(source="startup")
            await cog.shop_db._execute_write("""
                CREATE TRIGGER reject_payment BEFORE INSERT ON shop_transactions WHEN NEW.user_id=100
                BEGIN SELECT RAISE(ABORT, 'ledger unavailable'); END
            """)
            for index, invite in enumerate(guild._invites):
                invite.uses = 1
                await _enqueue_join(cog, SimpleNamespace(id=200 + index, guild=guild))
            await cog._settle_pending_joins()
            assert await cog.shop_db.get_user_balance(100) == 0
            assert [(r.inviter_id, r.points) for r in await cog.db.pending_rewards(123)] == [(100, points)]
            if pooled:
                assert await cog.shop_db.get_user_balance(101) == 60

            # Next tick credits the wallet, but the process fails to acknowledge it.
            await cog.shop_db._execute_write("DROP TRIGGER reject_payment")
            await cog.shop_db._execute_write("""
                CREATE TRIGGER reject_ack BEFORE DELETE ON invite_pending_rewards
                BEGIN SELECT RAISE(ABORT, 'ack unavailable'); END
            """)
            await cog.invite_leaderboard_task.coro(cog)
            assert await cog.shop_db.get_user_balance(100) == points
            assert inviter.sent == []
            await cog.shop_db._execute_write("DROP TRIGGER reject_ack")
            await cog.shop_db.close()

            cog = await open_cog(0)  # A changed reward setting only applies to new joins.
            await asyncio.gather(*(cog.invite_leaderboard_task.coro(cog) for _ in range(2)))
            assert await cog.db.pending_rewards(123) == []
            assert await cog.shop_db.get_user_balance(100) == points
            transaction, = await cog.shop_db.get_transaction_history(100)
            assert (transaction[2], transaction[3], transaction[5]) == ("invite_reward", points, 9999)
            assert len(inviter.sent) == 1
            if pooled:
                assert (await cog.db.get_user(123, 100))["pooled_count"] == 2
                assert await cog.shop_db.get_transaction_count(101) == 1
            else:
                assert transaction[6] == "Invite reward: 200 via abc"
        finally:
            await cog.shop_db.close()
            for user in cog.bot.users.values():
                _close_sent_files(user)

    asyncio.run(scenario())


def test_ignored_join_can_be_reattributed_by_later_regular_invite(tmp_path):
    async def scenario():
        inviter = SimpleNamespace(id=100, display_name="Inviter", name="inviter")
        guild = FakeGuild([])
        member = SimpleNamespace(id=201, display_name="Later", name="later", guild=guild)
        cog = await _build_leaderboard_cog(
            tmp_path,
            guild,
            _leaderboard_settings(ignored_codes=frozenset({"birdgaming"})),
        )

        cog.invite_cache = {
            "birdgaming": InviteSnapshot(code="birdgaming", uses=0, inviter_id=None, ignored=True),
        }
        guild._invites = [
            FakeInvite("birdgaming", NOW, inviter=None, uses=1, guild=guild),
        ]

        await _join_and_settle(cog, member)
        ignored = await cog.db.get_user(123, 201)
        assert ignored["attribution_status"] == "ignored"
        assert ignored["attribution_locked"] == 0
        assert ignored["allow_reattribution"] == 1

        cog.invite_cache = {
            "abc": InviteSnapshot(code="abc", uses=0, inviter_id=100, ignored=False),
        }
        guild._invites = [
            FakeInvite("abc", NOW, inviter=inviter, uses=1, guild=guild),
        ]

        await _join_and_settle(cog, member)
        attributed = await cog.db.get_user(123, 201)
        inviter_record = await cog.db.get_user(123, 100)
        assert attributed["attribution_status"] == "attributed"
        assert attributed["attribution_locked"] == 1
        assert inviter_record["invited_count"] == 1
        assert len(cog.shop_db.transactions) == 1

    asyncio.run(scenario())


def test_ambiguous_join_does_not_increment_inviter_counts(tmp_path):
    async def scenario():
        inviter_a = SimpleNamespace(id=100, display_name="A", name="a")
        inviter_b = SimpleNamespace(id=101, display_name="B", name="b")
        guild = FakeGuild([])
        member = SimpleNamespace(id=202, display_name="Ambiguous", name="ambiguous", guild=guild)
        cog = await _build_leaderboard_cog(tmp_path, guild)

        cog.invite_cache = {
            "a": InviteSnapshot(code="a", uses=0, inviter_id=100, ignored=False),
            "b": InviteSnapshot(code="b", uses=0, inviter_id=101, ignored=False),
        }
        guild._invites = [
            FakeInvite("a", NOW, inviter=inviter_a, uses=1, guild=guild),
            FakeInvite("b", NOW, inviter=inviter_b, uses=1, guild=guild),
        ]

        await _join_and_settle(cog, member)

        joined = await cog.db.get_user(123, 202)
        assert joined["attribution_status"] == "ambiguous"
        assert joined["attribution_locked"] == 0
        assert await cog.db.get_user(123, 100) is None
        assert await cog.db.get_user(123, 101) is None
        assert cog.shop_db.transactions == []

    asyncio.run(scenario())


async def _enqueue_join(cog, member):
    """Directly append to the pending-join queue without triggering the
    background settle task (tests call cog._settle_pending_joins() themselves)."""
    await InviteGuardCog.on_member_join(cog, member)
    # on_member_join schedules a settlement task; cancel it since these tests
    # drive settlement explicitly and synchronously instead.
    if cog._settle_task is not None and not cog._settle_task.done():
        cog._settle_task.cancel()
        try:
            await cog._settle_task
        except asyncio.CancelledError:
            pass
        cog._settle_task = None


def test_pooled_join_two_members_two_invites_credits_each_inviter(tmp_path):
    async def scenario():
        inviter_a = SimpleNamespace(id=100, display_name="A", name="a")
        inviter_b = SimpleNamespace(id=101, display_name="B", name="b")
        guild = FakeGuild([])
        member_a = SimpleNamespace(id=300, display_name="Pooled A", name="pooled_a", guild=guild)
        member_b = SimpleNamespace(id=301, display_name="Pooled B", name="pooled_b", guild=guild)
        cog = await _build_leaderboard_cog(tmp_path, guild)

        cog.invite_cache = {
            "a": InviteSnapshot(code="a", uses=0, inviter_id=100, ignored=False),
            "b": InviteSnapshot(code="b", uses=0, inviter_id=101, ignored=False),
        }
        guild._invites = [
            FakeInvite("a", NOW, inviter=inviter_a, uses=1, guild=guild),
            FakeInvite("b", NOW, inviter=inviter_b, uses=1, guild=guild),
        ]

        await _enqueue_join(cog, member_a)
        await _enqueue_join(cog, member_b)
        await cog._settle_pending_joins()

        record_a = await cog.db.get_user(123, 300)
        record_b = await cog.db.get_user(123, 301)
        for record in (record_a, record_b):
            assert record["attribution_status"] == "pooled"
            assert record["attribution_locked"] == 1
            assert record["invited_by_user_id"] is None

        inviter_a_record = await cog.db.get_user(123, 100)
        inviter_b_record = await cog.db.get_user(123, 101)
        assert inviter_a_record["pooled_count"] == 1
        assert inviter_b_record["pooled_count"] == 1

        amounts_by_user = {t["user_id"]: t for t in cog.shop_db.transactions}
        assert amounts_by_user[100]["amount"] == 60
        assert amounts_by_user[101]["amount"] == 60
        assert amounts_by_user[100]["operation_type"] == "invite_reward"

    asyncio.run(scenario())


def test_pooled_join_two_members_single_invite_full_attribution(tmp_path):
    async def scenario():
        inviter = SimpleNamespace(id=100, display_name="Inviter", name="inviter")
        guild = FakeGuild([])
        member_a = SimpleNamespace(id=310, display_name="A", name="a", guild=guild)
        member_b = SimpleNamespace(id=311, display_name="B", name="b", guild=guild)
        cog = await _build_leaderboard_cog(tmp_path, guild)

        cog.invite_cache = {
            "abc": InviteSnapshot(code="abc", uses=0, inviter_id=100, ignored=False),
        }
        guild._invites = [
            FakeInvite("abc", NOW, inviter=inviter, uses=2, guild=guild),
        ]

        await _enqueue_join(cog, member_a)
        await _enqueue_join(cog, member_b)
        await cog._settle_pending_joins()

        record_a = await cog.db.get_user(123, 310)
        record_b = await cog.db.get_user(123, 311)
        for record in (record_a, record_b):
            assert record["attribution_status"] == "attributed"
            assert record["attribution_locked"] == 1
            assert record["invited_by_user_id"] == 100

        inviter_record = await cog.db.get_user(123, 100)
        assert inviter_record["invited_count"] == 2
        assert inviter_record["pooled_count"] == 0
        assert len(cog.shop_db.transactions) == 2
        assert all(t["amount"] == 60 for t in cog.shop_db.transactions)

    asyncio.run(scenario())


def test_pooled_join_total_delta_mismatch_falls_back_to_ambiguous(tmp_path):
    async def scenario():
        inviter = SimpleNamespace(id=100, display_name="Inviter", name="inviter")
        guild = FakeGuild([])
        member_a = SimpleNamespace(id=320, display_name="A", name="a", guild=guild)
        member_b = SimpleNamespace(id=321, display_name="B", name="b", guild=guild)
        cog = await _build_leaderboard_cog(tmp_path, guild)

        cog.invite_cache = {
            "abc": InviteSnapshot(code="abc", uses=0, inviter_id=100, ignored=False),
        }
        # Two members joined but only one invite use was observed: total mismatch.
        guild._invites = [
            FakeInvite("abc", NOW, inviter=inviter, uses=1, guild=guild),
        ]

        await _enqueue_join(cog, member_a)
        await _enqueue_join(cog, member_b)
        await cog._settle_pending_joins()

        record_a = await cog.db.get_user(123, 320)
        record_b = await cog.db.get_user(123, 321)
        for record in (record_a, record_b):
            assert record["attribution_status"] == "ambiguous"
            assert record["attribution_locked"] == 0
        assert await cog.db.get_user(123, 100) is None
        assert cog.shop_db.transactions == []

    asyncio.run(scenario())


def test_pooled_join_with_ignored_invite_delta_falls_back_to_ambiguous(tmp_path):
    async def scenario():
        inviter_a = SimpleNamespace(id=100, display_name="A", name="a")
        guild = FakeGuild([])
        member_a = SimpleNamespace(id=330, display_name="A", name="a", guild=guild)
        member_b = SimpleNamespace(id=331, display_name="B", name="b", guild=guild)
        cog = await _build_leaderboard_cog(
            tmp_path,
            guild,
            _leaderboard_settings(ignored_codes=frozenset({"birdgaming"})),
        )

        cog.invite_cache = {
            "a": InviteSnapshot(code="a", uses=0, inviter_id=100, ignored=False),
            "birdgaming": InviteSnapshot(code="birdgaming", uses=0, inviter_id=None, ignored=True),
        }
        guild._invites = [
            FakeInvite("a", NOW, inviter=inviter_a, uses=1, guild=guild),
            FakeInvite("birdgaming", NOW, inviter=None, uses=1, guild=guild),
        ]

        await _enqueue_join(cog, member_a)
        await _enqueue_join(cog, member_b)
        await cog._settle_pending_joins()

        record_a = await cog.db.get_user(123, 330)
        record_b = await cog.db.get_user(123, 331)
        for record in (record_a, record_b):
            assert record["attribution_status"] == "ambiguous"
        assert await cog.db.get_user(123, 100) is None
        assert cog.shop_db.transactions == []

    asyncio.run(scenario())


def test_pooled_join_self_invite_in_batch_falls_back_to_ambiguous(tmp_path):
    async def scenario():
        guild = FakeGuild([])
        member_a = SimpleNamespace(id=340, display_name="A", name="a", guild=guild)
        member_b = SimpleNamespace(id=341, display_name="B", name="b", guild=guild)
        # member_a is itself the inviter behind one of the two deltas (self-invite).
        inviter_a = SimpleNamespace(id=340, display_name="A", name="a")
        inviter_b = SimpleNamespace(id=101, display_name="B", name="b")
        cog = await _build_leaderboard_cog(tmp_path, guild)

        cog.invite_cache = {
            "a": InviteSnapshot(code="a", uses=0, inviter_id=340, ignored=False),
            "b": InviteSnapshot(code="b", uses=0, inviter_id=101, ignored=False),
        }
        guild._invites = [
            FakeInvite("a", NOW, inviter=inviter_a, uses=1, guild=guild),
            FakeInvite("b", NOW, inviter=inviter_b, uses=1, guild=guild),
        ]

        await _enqueue_join(cog, member_a)
        await _enqueue_join(cog, member_b)
        await cog._settle_pending_joins()

        record_a = await cog.db.get_user(123, 340)
        record_b = await cog.db.get_user(123, 341)
        for record in (record_a, record_b):
            assert record["attribution_status"] == "ambiguous"
        assert cog.shop_db.transactions == []

    asyncio.run(scenario())


def test_pooled_join_rolled_back_when_batch_member_already_locked(tmp_path):
    async def scenario():
        inviter_a = SimpleNamespace(id=100, display_name="A", name="a")
        inviter_b = SimpleNamespace(id=101, display_name="B", name="b")
        guild = FakeGuild([])
        member_a = SimpleNamespace(id=350, display_name="A", name="a", guild=guild)
        member_b = SimpleNamespace(id=351, display_name="B", name="b", guild=guild)
        cog = await _build_leaderboard_cog(tmp_path, guild)

        # member_b already joined and got locked via an earlier, unrelated attribution.
        await cog.db.record_member_join(123, 351, NOW.isoformat())
        assert await cog.db.attribute_member(123, 351, 999, "zzz", NOW.isoformat()) is True

        cog.invite_cache = {
            "a": InviteSnapshot(code="a", uses=0, inviter_id=100, ignored=False),
            "b": InviteSnapshot(code="b", uses=0, inviter_id=101, ignored=False),
        }
        guild._invites = [
            FakeInvite("a", NOW, inviter=inviter_a, uses=1, guild=guild),
            FakeInvite("b", NOW, inviter=inviter_b, uses=1, guild=guild),
        ]

        await _enqueue_join(cog, member_a)
        await _enqueue_join(cog, member_b)
        await cog._settle_pending_joins()

        record_a = await cog.db.get_user(123, 350)
        assert record_a["attribution_status"] == "ambiguous"
        assert record_a["attribution_locked"] == 0
        # inviter 100/101 must not have been credited since the batch was rejected.
        assert await cog.db.get_user(123, 100) is None
        assert await cog.db.get_user(123, 101) is None
        assert cog.shop_db.transactions == []

    asyncio.run(scenario())


def test_pooled_attribution_disabled_falls_back_to_ambiguous(tmp_path):
    async def scenario():
        inviter_a = SimpleNamespace(id=100, display_name="A", name="a")
        inviter_b = SimpleNamespace(id=101, display_name="B", name="b")
        guild = FakeGuild([])
        member_a = SimpleNamespace(id=360, display_name="A", name="a", guild=guild)
        member_b = SimpleNamespace(id=361, display_name="B", name="b", guild=guild)
        cog = await _build_leaderboard_cog(
            tmp_path,
            guild,
            _leaderboard_settings(pooled_attribution_enabled=False),
        )

        cog.invite_cache = {
            "a": InviteSnapshot(code="a", uses=0, inviter_id=100, ignored=False),
            "b": InviteSnapshot(code="b", uses=0, inviter_id=101, ignored=False),
        }
        guild._invites = [
            FakeInvite("a", NOW, inviter=inviter_a, uses=1, guild=guild),
            FakeInvite("b", NOW, inviter=inviter_b, uses=1, guild=guild),
        ]

        await _enqueue_join(cog, member_a)
        await _enqueue_join(cog, member_b)
        await cog._settle_pending_joins()

        record_a = await cog.db.get_user(123, 360)
        record_b = await cog.db.get_user(123, 361)
        for record in (record_a, record_b):
            assert record["attribution_status"] == "ambiguous"
        assert await cog.db.get_user(123, 100) is None
        assert await cog.db.get_user(123, 101) is None
        assert cog.shop_db.transactions == []

    asyncio.run(scenario())


def _close_sent_files(user):
    for sent in user.sent:
        file = sent["kwargs"].get("file")
        if file is not None:
            file.close()


def _check_reward_dm(user, expected_body):
    sent, = user.sent
    kwargs = sent["kwargs"]
    assert kwargs["file"].filename == "invite_reward.png"
    container, row = kwargs["view"].to_components()
    assert (container["type"], row["type"]) == (17, 1)
    assert container["accent_color"] == 0x7C3AED
    items = container["components"]
    assert [item["type"] for item in items] == [10, 14, 12, 14, 10]
    assert items[0]["content"] == f"### {t('invite_guard.notification.title')}\n{expected_body}"
    assert items[2]["items"][0]["media"]["url"] == "attachment://invite_reward.png"
    assert items[4]["content"] == "-# " + t("invite_guard.notification.footer", count=1)
    button, = row["components"]
    assert button["type"] == 2 and button["style"] == discord.ButtonStyle.link.value
    assert button["url"] == "https://discord.com/channels/123/555/777"
    assert button["label"] == t("invite_guard.notification.leaderboard_button")


@pytest.mark.parametrize("options, points, notify", [
    pytest.param({}, 60, True, id="active-panel"),
    pytest.param({"message_id": None}, 60, False, id="missing-panel"),
    pytest.param({"reward_notification_enabled": False}, 60, False, id="dm-disabled"),
    pytest.param({"reward_points_per_invite": 0}, 0, False, id="zero-points"),
])
def test_invitation_reward_and_notification_settings(tmp_path, options, points, notify):
    async def scenario():
        guild = FakeGuild([])
        member = SimpleNamespace(id=200, display_name="Newbie", name="newbie", guild=guild)
        settings = _leaderboard_settings(**{"channel_id": 555, "message_id": 777, **options})
        cog = await _build_leaderboard_cog(tmp_path, guild, settings)
        inviter = FakeUser(100, name="inviter")
        cog.bot.users[100] = inviter
        cog.invite_cache = {"abc": InviteSnapshot(code="abc", uses=0, inviter_id=100, ignored=False)}
        guild._invites = [FakeInvite("abc", NOW, inviter=inviter, uses=1, guild=guild)]
        try:
            await _join_and_settle(cog, member)
            joined = await cog.db.get_user(123, 200)
            assert joined["attribution_status"] == "attributed"
            assert [tx["amount"] for tx in cog.shop_db.transactions] == ([points] if points else [])
            if notify:
                _check_reward_dm(inviter, t("invite_guard.notification.body", member="<@200>", guild=guild.name, points=points))
            else:
                assert inviter.sent == []
        finally:
            _close_sent_files(inviter)

    asyncio.run(scenario())


def test_reward_notification_pooled_sends_body_pooled_to_each_inviter(tmp_path):
    async def scenario():
        inviter_a = SimpleNamespace(id=100, display_name="A", name="a")
        inviter_b = SimpleNamespace(id=101, display_name="B", name="b")
        guild = FakeGuild([])
        member_a = SimpleNamespace(id=700, display_name="Pooled A", name="pooled_a", guild=guild)
        member_b = SimpleNamespace(id=701, display_name="Pooled B", name="pooled_b", guild=guild)
        cog = await _build_leaderboard_cog(
            tmp_path,
            guild,
            _leaderboard_settings(channel_id=555, message_id=777),
        )
        user_a = FakeUser(100, name="a")
        user_b = FakeUser(101, name="b")
        cog.bot.users[100] = user_a
        cog.bot.users[101] = user_b

        cog.invite_cache = {
            "a": InviteSnapshot(code="a", uses=0, inviter_id=100, ignored=False),
            "b": InviteSnapshot(code="b", uses=0, inviter_id=101, ignored=False),
        }
        guild._invites = [
            FakeInvite("a", NOW, inviter=inviter_a, uses=1, guild=guild),
            FakeInvite("b", NOW, inviter=inviter_b, uses=1, guild=guild),
        ]

        try:
            await _enqueue_join(cog, member_a)
            await _enqueue_join(cog, member_b)
            await cog._settle_pending_joins()

            for user in (user_a, user_b):
                _check_reward_dm(user, t("invite_guard.notification.body_pooled", count=1, guild=guild.name, points=60))
        finally:
            _close_sent_files(user_a)
            _close_sent_files(user_b)

    asyncio.run(scenario())


def test_reward_notification_forbidden_does_not_affect_attribution_or_points(tmp_path):
    async def scenario():
        inviter = SimpleNamespace(id=100, display_name="Inviter", name="inviter")
        guild = FakeGuild([])
        member = SimpleNamespace(id=200, display_name="Newbie", name="newbie", guild=guild)
        cog = await _build_leaderboard_cog(
            tmp_path,
            guild,
            _leaderboard_settings(channel_id=555, message_id=777),
        )
        inviter_user = FakeUser(100, name="inviter")
        inviter_user.send_exception = discord.Forbidden(
            SimpleNamespace(status=403, reason="forbidden"), "cannot dm"
        )
        cog.bot.users[100] = inviter_user

        cog.invite_cache = {
            "abc": InviteSnapshot(code="abc", uses=0, inviter_id=100, ignored=False),
        }
        guild._invites = [
            FakeInvite("abc", NOW, inviter=inviter, uses=1, guild=guild),
        ]

        await _join_and_settle(cog, member)

        assert inviter_user.sent == []
        joined = await cog.db.get_user(123, 200)
        inviter_record = await cog.db.get_user(123, 100)
        assert joined["attribution_status"] == "attributed"
        assert inviter_record["invited_count"] == 1
        assert len(cog.shop_db.transactions) == 1

    asyncio.run(scenario())


def test_reward_notification_order_attribution_points_then_dm(tmp_path):
    async def scenario():
        inviter = SimpleNamespace(id=100, display_name="Inviter", name="inviter")
        guild = FakeGuild([])
        member = SimpleNamespace(id=200, display_name="Newbie", name="newbie", guild=guild)
        cog = await _build_leaderboard_cog(
            tmp_path,
            guild,
            _leaderboard_settings(channel_id=555, message_id=777),
        )
        inviter_user = FakeUser(100, name="inviter")
        cog.bot.users[100] = inviter_user

        events = []

        original_attribute = cog.db.attribute_member

        async def tracking_attribute(*args, **kwargs):
            result = await original_attribute(*args, **kwargs)
            events.append("db_attribute")
            return result

        cog.db.attribute_member = tracking_attribute

        original_update = cog.shop_db.update_user_balance_with_record

        async def tracking_update(*args, **kwargs):
            result = await original_update(*args, **kwargs)
            events.append("points")
            return result

        cog.shop_db.update_user_balance_with_record = tracking_update

        original_send = inviter_user.send

        async def tracking_send(*args, **kwargs):
            await original_send(*args, **kwargs)
            events.append("dm")

        inviter_user.send = tracking_send

        cog.invite_cache = {
            "abc": InviteSnapshot(code="abc", uses=0, inviter_id=100, ignored=False),
        }
        guild._invites = [
            FakeInvite("abc", NOW, inviter=inviter, uses=1, guild=guild),
        ]

        try:
            await _join_and_settle(cog, member)
            assert events == ["db_attribute", "points", "dm"]
        finally:
            _close_sent_files(inviter_user)

    asyncio.run(scenario())


def test_invite_check_user_output_includes_pooled_count(monkeypatch, tmp_path):
    async def scenario():
        async def allow_channel(interaction):
            return True

        monkeypatch.setattr(invite_guard_cog, "check_channel_validity", allow_channel)
        guild = FakeGuild([])
        cog = await _build_leaderboard_cog(tmp_path, guild)

        await cog.db.record_member_join(123, 100, NOW.isoformat())
        await cog.db.record_member_join(123, 400, NOW.isoformat())
        await cog.db.record_member_join(123, 401, NOW.isoformat())
        await cog.db.pool_attribute_members(123, [400, 401], [(100, "abc", 2)], NOW.isoformat())

        events = []
        interaction = FakeInteraction(events)
        member = SimpleNamespace(id=100, display_name="Inviter", name="inviter")

        await InviteGuardCog.invite_check_user.callback(cog, interaction, member)

        assert events[0] == ("defer", True, True)
        summary_text = events[1][1]
        assert "pooled_count: 2" in summary_text

    asyncio.run(scenario())


def test_lock_serialization_settlement_blocks_concurrent_sync(tmp_path):
    async def scenario():
        guild = FakeGuild([])
        cog = await _build_leaderboard_cog(tmp_path, guild)

        release_settlement = asyncio.Event()
        entered_settlement = asyncio.Event()

        original_fetch = cog._fetch_guild_invites

        async def blocking_fetch(*args, **kwargs):
            entered_settlement.set()
            await release_settlement.wait()
            return await original_fetch(*args, **kwargs)

        cog._fetch_guild_invites = blocking_fetch
        member = SimpleNamespace(id=500, display_name="Slow", name="slow", guild=guild)
        cog._pending_joins.append(member)

        settlement_task = asyncio.create_task(cog._settle_pending_joins())
        await entered_settlement.wait()

        # sync_invite_links must wait for the settlement's lock to release before
        # it can proceed; confirm it does not complete while the lock is held.
        sync_task = asyncio.create_task(cog.sync_invite_links(source="concurrent-test"))
        await asyncio.sleep(0)
        assert not sync_task.done()

        release_settlement.set()
        await settlement_task
        await asyncio.wait_for(sync_task, timeout=1)

    asyncio.run(scenario())


def test_member_joining_during_settlement_is_settled_by_same_task_loop(tmp_path):
    async def scenario():
        inviter = SimpleNamespace(id=100, display_name="Inviter", name="inviter")
        guild = FakeGuild([])
        member_a = SimpleNamespace(id=600, display_name="First", name="first", guild=guild)
        member_b = SimpleNamespace(id=601, display_name="Second", name="second", guild=guild)
        cog = await _build_leaderboard_cog(tmp_path, guild)

        cog.invite_cache = {
            "abc": InviteSnapshot(code="abc", uses=0, inviter_id=100, ignored=False),
        }

        entered_fetch = asyncio.Event()
        release_fetch = asyncio.Event()
        fetch_calls = 0

        async def blocking_fetch(*args, **kwargs):
            nonlocal fetch_calls
            fetch_calls += 1
            if fetch_calls == 1:
                entered_fetch.set()
                await release_fetch.wait()
                return [FakeInvite("abc", NOW, inviter=inviter, uses=1, guild=guild)]
            return [FakeInvite("abc", NOW, inviter=inviter, uses=2, guild=guild)]

        cog._fetch_guild_invites = blocking_fetch

        # Member A joins; the settlement task starts and blocks inside fetch.
        await InviteGuardCog.on_member_join(cog, member_a)
        settle_task = cog._settle_task
        assert settle_task is not None
        await entered_fetch.wait()

        # Member B joins while the settlement is mid-await: it must be queued
        # without spawning a second task (the running one is not done yet).
        await InviteGuardCog.on_member_join(cog, member_b)
        assert cog._settle_task is settle_task
        assert [member.id for member in cog._pending_joins] == [601]

        # Release the fetch: the same task must settle A, then loop and settle B
        # instead of leaving it stranded in the queue.
        release_fetch.set()
        await settle_task

        assert cog._pending_joins == []
        record_a = await cog.db.get_user(123, 600)
        record_b = await cog.db.get_user(123, 601)
        assert record_a["attribution_status"] == "attributed"
        assert record_a["invited_by_user_id"] == 100
        assert record_b["attribution_status"] == "attributed"
        assert record_b["invited_by_user_id"] == 100
        assert fetch_calls == 2
        assert len(cog.shop_db.transactions) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("sync_first", [False, True])
def test_invite_attribution_is_independent_of_leaderboard_refresh(tmp_path, sync_first):
    async def scenario():
        guild = FakeGuild([])
        invite = FakeInvite("abc", NOW, inviter=FakeUser(100), uses=2, guild=guild)
        guild._invites = [invite]
        cog = await _build_leaderboard_cog(tmp_path, guild)
        cog._invite_cache_initialized = False
        await asyncio.wait_for(cog.initialize_invite_cache(source="startup"), timeout=1)
        # A successful refresh after an outage anchors the next attributable use.
        invite.uses += 1
        with patch.object(guild, "invites", side_effect=_http_exception()):
            await _join_and_settle(cog, SimpleNamespace(id=199, guild=guild))
        assert (await cog.db.get_user(123, 199))["attribution_status"] == "unknown"
        await cog.sync_invite_links(source="scheduled")

        invite.uses += 1
        await _enqueue_join(cog, SimpleNamespace(id=200, guild=guild))
        if not sync_first:
            await cog._settle_pending_joins()
        for source in ("scheduled", "manual"):
            await asyncio.wait_for(cog.sync_invite_links(source=source), timeout=1)
        assert (await cog.db.get_invite_link(123, "abc"))["uses"] == 4
        if sync_first:
            await cog._settle_pending_joins()
        assert (await cog.db.get_user(123, 200))["invited_by_user_id"] == 100
        assert [(tx["user_id"], tx["amount"]) for tx in cog.shop_db.transactions] == [(100, 60)]

    asyncio.run(scenario())


def test_invite_sync_refreshes_configured_message(monkeypatch, tmp_path):
    async def scenario():
        async def allow_channel(interaction):
            return True

        monkeypatch.setattr(invite_guard_cog, "check_channel_validity", allow_channel)
        guild = FakeGuild([])
        channel = FakeChannel(555, guild)
        message = FakeMessage(777)
        channel.messages[777] = message

        cog = await _build_leaderboard_cog(
            tmp_path,
            guild,
            _leaderboard_settings(channel_id=555, message_id=777),
        )
        cog.bot.channels[555] = channel
        cog.bot.users[100] = FakeUser(100)
        cog.bot.users[99] = FakeUser(99, bot=True)
        await cog.db.record_member_join(123, 200, NOW.isoformat())
        await cog.db.attribute_member(123, 200, 100, "abc", NOW.isoformat())
        await cog.db.record_member_join(123, 201, NOW.isoformat())
        await cog.db.attribute_member(123, 201, 99, "promotion", NOW.isoformat())

        events = []
        interaction = FakeInteraction(events)

        await InviteGuardCog.invite_sync.callback(cog, interaction)

        assert events[0] == ("defer", True, True)
        assert events[1][1] == t("invite_guard.messages.sync_summary", scanned=0, inserted=0,
                                 updated=0, marked_inactive=0, message_id=777)
        edit = message.edits[-1]
        assert edit["content"] is None
        assert edit["embed"] is None
        assert edit["attachments"] == []
        view = edit["view"]
        assert view.has_components_v2() is True
        container = view.to_components()[0]
        assert container["accent_color"] == 0x7C3AED
        assert [component["type"] for component in container["components"]] == [10, 14, 9, 14, 10]
        header = container["components"][0]["content"]
        assert t("invite_guard.leaderboard.title") in header
        assert re.search(r"<t:\d+:R>", header)
        assert container["components"][1]["divider"] is True
        assert container["components"][2]["components"][0]["content"] == t(
            "invite_guard.leaderboard.entry", badge="🥇", user="<@100>", count=1,
        )
        assert container["components"][2]["accessory"]["media"]["url"] == "https://cdn.example.test/bot.png"
        assert container["components"][3]["divider"] is True
        assert container["components"][4]["content"] == "-# " + t("invite_guard.leaderboard.footer")

    asyncio.run(scenario())


def test_invite_create_embed_creates_new_runtime_panel(monkeypatch, tmp_path):
    async def scenario():
        async def allow_channel(interaction):
            return True

        monkeypatch.setattr(invite_guard_cog, "check_channel_validity", allow_channel)
        guild = FakeGuild([])
        channel = FakeChannel(555, guild)

        cog = await _build_leaderboard_cog(tmp_path, guild, _leaderboard_settings(channel_id=444, message_id=777))
        cog.bot.channels[555] = channel
        cog.bot.users[100] = FakeUser(100)
        await cog.db.record_member_join(123, 200, NOW.isoformat())
        await cog.db.attribute_member(123, 200, 100, "abc", NOW.isoformat())

        events = []
        interaction = FakeInteraction(events)

        await InviteGuardCog.invite_create_embed.callback(cog, interaction, channel)

        assert events[0] == ("defer", True, True)
        assert events[1][1] == t("invite_guard.messages.create_panel", channel=channel.mention, scanned=0, message_id=999)
        assert len(channel.sent_messages) == 1
        assert channel.sent_messages[0]["view"].has_components_v2() is True
        assert cog._runtime_leaderboard_channel_id == 555
        assert cog._runtime_leaderboard_message_id == 999

    asyncio.run(scenario())


@pytest.mark.parametrize("counts_change_during_lookup", [False, True])
def test_leaderboard_excludes_bots_and_fills_human_places(tmp_path, counts_change_during_lookup):
    async def scenario():
        guild = FakeGuild([])
        cog = await _build_leaderboard_cog(tmp_path, guild, _leaderboard_settings(top_n=2))
        # The original top N contains only bots. Equal totals retain the user-id tie
        # break, including when some of the credit came from pooled attribution.
        for user_id in range(100, 106):
            member_ids = [user_id + 1000, user_id + 2000]
            for member_id in member_ids:
                await cog.db.record_member_join(123, member_id, NOW.isoformat())
            if user_id == 104:
                await cog.db.pool_attribute_members(
                    123, member_ids, [(user_id, "pool", 2)], NOW.isoformat(),
                )
            else:
                for member_id in member_ids:
                    await cog.db.attribute_member(123, member_id, user_id, "abc", NOW.isoformat())

        guild.members[100] = FakeUser(100, bot=True)
        cog.bot.users[101] = FakeUser(101, bot=True)
        guild.members[102] = FakeUser(102)
        fetched_users = {103: FakeUser(103, bot=True), 104: FakeUser(104), 105: FakeUser(105)}
        fetch_calls = []

        async def fetch_user(user_id):
            fetch_calls.append(user_id)
            if counts_change_during_lookup and user_id == 103:
                await cog.db.record_member_join(123, 3000, NOW.isoformat())
                await cog.db.attribute_member(123, 3000, 104, "abc", NOW.isoformat())
            return fetched_users[user_id]

        cog.bot.fetch_user = fetch_user
        before = await cog.db.get_leaderboard(123, 10)
        view = await cog._build_leaderboard_view(cog.leaderboard_settings)
        body = view.to_components()[0]["components"][2]["components"][0]["content"]

        assert body.splitlines() == [
            t("invite_guard.leaderboard.entry", badge="🥇", user="<@102>", count=2),
            t("invite_guard.leaderboard.entry", badge="🥈", user="<@104>", count=2),
        ]
        assert fetch_calls == [103, 104]
        if counts_change_during_lookup:
            updated = await cog.db.get_leaderboard(123, 10)
            assert updated[0]['user_id'] == 104
            assert updated[0]['total_count'] == 3
        else:
            assert await cog.db.get_leaderboard(123, 10) == before
        assert cog.shop_db.transactions == []

    asyncio.run(scenario())


@pytest.mark.parametrize("status", [403, 404, 500])
def test_leaderboard_skips_unresolved_accounts_and_retries_next_refresh(tmp_path, status):
    async def scenario():
        guild = FakeGuild([])
        cog = await _build_leaderboard_cog(tmp_path, guild, _leaderboard_settings(top_n=1))
        for user_id in [100, 101]:
            await cog.db.record_member_join(123, user_id + 1000, NOW.isoformat())
            await cog.db.attribute_member(123, user_id + 1000, user_id, "abc", NOW.isoformat())
        cog.bot.users[101] = FakeUser(101)

        async def unavailable_user(user_id):
            raise discord.HTTPException(SimpleNamespace(status=status, reason="unavailable"), "unavailable")

        cog.bot.fetch_user = unavailable_user
        view = await cog._build_leaderboard_view(cog.leaderboard_settings)
        body = view.to_components()[0]["components"][2]["components"][0]["content"]
        assert body == t("invite_guard.leaderboard.entry", badge="🥇", user="<@101>", count=1)

        cog.bot.users[100] = FakeUser(100)
        view = await cog._build_leaderboard_view(cog.leaderboard_settings)
        body = view.to_components()[0]["components"][2]["components"][0]["content"]
        assert body == t("invite_guard.leaderboard.entry", badge="🥇", user="<@100>", count=1)

    asyncio.run(scenario())


@pytest.mark.parametrize("bot_count", [0, 3])
def test_leaderboard_without_human_candidates_shows_empty_state(tmp_path, bot_count):
    async def scenario():
        guild = FakeGuild([])
        cog = await _build_leaderboard_cog(tmp_path, guild, _leaderboard_settings(top_n=2))
        for user_id in range(100, 100 + bot_count):
            cog.bot.users[user_id] = FakeUser(user_id, bot=True)
            await cog.db.record_member_join(123, user_id + 1000, NOW.isoformat())
            await cog.db.attribute_member(123, user_id + 1000, user_id, "abc", NOW.isoformat())

        view = await cog._build_leaderboard_view(cog.leaderboard_settings)
        body = view.to_components()[0]["components"][2]["components"][0]["content"]
        assert body == invite_guard_cog.t('invite_guard.leaderboard.empty')

    asyncio.run(scenario())


async def _build_monthly_cog(tmp_path, *, human_count=12):
    guild = FakeGuild([])
    cog = await _build_leaderboard_cog(
        tmp_path, guild, _leaderboard_settings(monthly_enabled=True, channel_id=555, message_id=777),
    )
    cog.monthly_db = InviteMonthlyDatabaseManager(cog.db.db_path)
    cog._monthly_settlement_lock = asyncio.Lock()
    cog.shop_db = ShopDatabaseManager(cog.db.db_path)
    await cog.shop_db.initialize_database()
    for user_id in range(99, 100 + human_count):
        await cog.db.record_member_join(123, user_id + 1000, NOW.isoformat())
        await cog.db.attribute_member(123, user_id + 1000, user_id, 'a', NOW.isoformat())
        user = FakeUser(user_id, bot=user_id == 99)
        original_send = user.send

        async def send(*args, _send=original_send, **kwargs):
            await _send(*args, **kwargs)
            return SimpleNamespace(id=9000)

        user.send = send
        cog.bot.users[user_id] = user
    await cog.monthly_db.ensure_tracking(123, datetime(2026, 9, 12, tzinfo=timezone.utc), 'Europe/Berlin')
    return cog


def test_combined_monthly_top_ten_and_total_panel_with_previous_champion(tmp_path, monkeypatch):
    async def scenario():
        cog = await _build_monthly_cog(tmp_path)
        try:
            async with connect_database(cog.db.db_path) as db:
                await db.execute('''INSERT INTO invite_monthly_rewards
                    (guild_id, month, user_id, rank, total_count, points, paid_at, dm_status)
                    VALUES (123, '2026-08', 100, 1, 20, 200, '2026-09-01', 'sent')''')
                await db.commit()
            monkeypatch.setattr(discord.utils, 'utcnow', lambda: datetime(2026, 9, 12, 12, tzinfo=timezone.utc))
            view = await cog._build_leaderboard_view(cog.leaderboard_settings)
            items = view.to_components()[0]['components']
            assert [item['type'] for item in items] == [10, 14, 9, 14, 10, 14, 10]
            assert re.search(r'<t:\d+:R>', items[0]['content'])
            assert t('invite_guard.monthly.champion', month=8, user='<@100>') in items[0]['content']
            monthly = items[4]['content']
            assert monthly.startswith(t('invite_guard.monthly.title', month=9))
            assert re.findall(r'<@\d+>', monthly) == [f'<@{i}>' for i in range(100, 110)]
            total = items[2]['components'][0]['content']
            assert total.startswith(t('invite_guard.monthly.total_title'))
            assert re.findall(r'<@\d+>', total) == [f'<@{i}>' for i in range(100, 112)]
            assert items[6]['content'] == t('invite_guard.monthly.footer', timezone='Europe/Berlin')
        finally:
            await cog.shop_db.close()

    asyncio.run(scenario())


def test_monthly_settlement_pays_only_ten_humans_and_sends_dm_once(tmp_path):
    async def scenario():
        cog = await _build_monthly_cog(tmp_path)
        now = datetime(2026, 9, 30, 22, tzinfo=timezone.utc)
        try:
            await asyncio.gather(*(settle_months(cog, cog.leaderboard_settings, now) for _ in range(2)))
            rewards = await cog.monthly_db.get_rewards(123)
            assert [row['user_id'] for row in rewards] == list(range(100, 110))
            assert [row['points'] for row in rewards] == [200, 150, 100] + [60]*7
            assert all(row['paid_at'] and row['dm_status'] == 'sent' for row in rewards)
            assert await cog.shop_db.get_user_balance(99) == 0
            assert await cog.shop_db.get_user_balance(110) == 0
            for row in rewards:
                user = cog.bot.users[row['user_id']]
                assert await cog.shop_db.get_user_balance(user.id) == row['points']
                assert await cog.shop_db.get_transaction_count(user.id) == 1
                assert len(user.sent) == 1
                payload = user.sent[0]['kwargs']
                components = payload['view'].to_components()
                text = components[0]['components'][0]['content']
                assert t('invite_guard.monthly.notification_title', month=9) in text
                assert str(row['points']) in text
                if row['rank'] == 1:
                    assert t('invite_guard.monthly.rank_1') in text
                assert components[0]['components'][-1]['content'] == '-# ' + t(
                    'invite_guard.monthly.notification_footer', year=2026, month=9,
                )
                expected_image = f"invitation_no{row['rank']}.png" if row['rank'] <= 3 else 'invitation_no4-10.png'
                assert Path(payload['file'].fp.name).name == expected_image
                assert payload['file'].fp.closed
                assert components[1]['components'][0]['url'] == 'https://discord.com/channels/123/555/777'
                assert payload['allowed_mentions'].everyone is False
            await settle_months(cog, cog.leaderboard_settings, now)
            assert len(cog.bot.users[100].sent) == 1
        finally:
            await cog.shop_db.close()

    asyncio.run(scenario())


def test_monthly_payment_recovers_after_credit_before_mark_paid_failure(tmp_path):
    async def scenario():
        cog = await _build_monthly_cog(tmp_path, human_count=1)
        now = datetime(2026, 9, 30, 22, tzinfo=timezone.utc)
        original = cog.monthly_db.mark_paid

        async def crash(*args):
            raise RuntimeError('simulated interruption after credit')

        cog.monthly_db.mark_paid = crash
        try:
            await settle_months(cog, cog.leaderboard_settings, now)
            assert await cog.shop_db.get_user_balance(100) == 200
            assert cog.bot.users[100].sent == []
            cog.monthly_db.mark_paid = original
            await settle_months(cog, cog.leaderboard_settings, now)
            assert await cog.shop_db.get_user_balance(100) == 200
            assert await cog.shop_db.get_transaction_count(100) == 1
            assert len(cog.bot.users[100].sent) == 1
        finally:
            await cog.shop_db.close()

    asyncio.run(scenario())


def test_monthly_lookup_failure_defers_settlement_instead_of_changing_winners(tmp_path):
    async def scenario():
        cog = await _build_monthly_cog(tmp_path, human_count=2)
        now = datetime(2026, 9, 30, 22, tzinfo=timezone.utc)
        user = cog.bot.users.pop(100)

        async def unavailable(user_id):
            raise discord.HTTPException(SimpleNamespace(status=503, reason='unavailable'), 'unavailable')

        cog.bot.fetch_user = unavailable
        try:
            with pytest.raises(discord.HTTPException):
                await settle_months(cog, cog.leaderboard_settings, now)
            assert await cog.monthly_db.get_rewards(123) == []
            assert await cog.monthly_db.next_unsettled_month(123) == '2026-09'
            cog.bot.users[100] = user
            await settle_months(cog, cog.leaderboard_settings, now)
            assert (await cog.monthly_db.get_champion(123, '2026-09'))['user_id'] == 100
        finally:
            await cog.shop_db.close()

    asyncio.run(scenario())


def test_monthly_dm_forbidden_preserves_payment_and_other_winners(tmp_path):
    async def scenario():
        cog = await _build_monthly_cog(tmp_path, human_count=2)
        cog.bot.users[100].send_exception = discord.Forbidden(SimpleNamespace(status=403, reason='forbidden'), 'disabled')
        try:
            await settle_months(cog, cog.leaderboard_settings, datetime(2026, 9, 30, 22, tzinfo=timezone.utc))
            rewards = await cog.monthly_db.get_rewards(123)
            assert rewards[0]['dm_status'] == 'failed' and rewards[0]['paid_at']
            assert rewards[1]['dm_status'] == 'sent'
            assert await cog.shop_db.get_user_balance(100) == 200
            assert await cog.shop_db.get_user_balance(101) == 150
        finally:
            await cog.shop_db.close()

    asyncio.run(scenario())


def test_monthly_offline_catchup_processes_empty_months_without_stale_champion(tmp_path):
    async def scenario():
        cog = await _build_monthly_cog(tmp_path, human_count=1)
        try:
            await settle_months(cog, cog.leaderboard_settings, datetime(2027, 1, 1, tzinfo=timezone.utc))
            assert await cog.monthly_db.next_unsettled_month(123) == '2027-01'
            assert await cog.monthly_db.get_champion(123, '2026-12') is None
            assert await cog.shop_db.get_user_balance(100) == 200
            assert await cog.shop_db.get_transaction_count(100) == 1
        finally:
            await cog.shop_db.close()

    asyncio.run(scenario())


def test_invite_tasks_schedule_berlin_midnight_and_stop_on_unload(tmp_path):
    async def scenario():
        from zoneinfo import ZoneInfo
        cog = await _build_monthly_cog(tmp_path, human_count=0)
        cog.bot.wait_until_ready = asyncio.Event().wait
        loops = [cog.invite_monthly_task, cog.invite_cleanup_task, cog.invite_leaderboard_task]
        try:
            await cog.cog_load()
            assert all(loop.is_running() for loop in loops)
            scheduled = cog.invite_monthly_task.time[0]
            assert scheduled.hour == 0 and scheduled.minute == 0
            assert scheduled.tzinfo == ZoneInfo('Europe/Berlin')
            cog._enqueue_pending_join(SimpleNamespace(id=200), _leaderboard_settings(attribution_batch_window_seconds=60))
            settlement = cog._settle_task
            await cog.cog_unload()
            assert settlement.cancelled()
            assert all(not loop.is_running() for loop in loops)
        finally:
            await cog.cog_unload()
            await cog.shop_db.close()

    asyncio.run(scenario())
