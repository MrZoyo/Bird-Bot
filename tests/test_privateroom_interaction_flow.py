import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from bot.cogs.privateroom import checkout, cog as privateroom_cog, lifecycle, notifications
from bot.cogs.privateroom.cog import PrivateRoomCog
from bot.cogs.privateroom.modals import PurchaseModal
from bot.utils import privateroom_db


class FrozenDatetime(datetime):
    fixed_now = datetime(2026, 4, 23, 11, 44, 5)

    @classmethod
    def now(cls):
        return cls.fixed_now


class FakeFollowup:
    def __init__(self):
        self.messages = []

    async def send(self, content=None, *, embed=None, view=None, ephemeral=False, **kwargs):
        self.messages.append({
            "content": content,
            "embed": embed,
            "view": view,
            "ephemeral": ephemeral,
            **kwargs,
        })


class FakeResponse:
    def __init__(self):
        self.deferred = []

    async def defer(self, *, ephemeral=False, **kwargs):
        self.deferred.append({
            "ephemeral": ephemeral,
            **kwargs,
        })


class FakeInteraction:
    def __init__(self, user):
        self.user = user
        self.response = FakeResponse()
        self.followup = FakeFollowup()


@dataclass(eq=False)
class FakeUser:
    id: int = 123
    display_name: str = "Zoyo"
    name: str = "zoyo_raw"
    mention: str = "<@123>"
    avatar: object | None = None
    dms: list = field(default_factory=list)

    async def send(self, *, embed=None, view=None, **kwargs):
        self.dms.append({
            "embed": embed,
            "view": view,
            **kwargs,
        })


@dataclass
class FakeChannel:
    id: int = 555
    name: str = "private-room"
    jump_url: str = "https://discord.test/channels/1/555"
    mention: str = "<#555>"
    messages: list = field(default_factory=list)

    async def send(self, content=None, *, embed=None, view=None, **kwargs):
        message = SimpleNamespace(id=9001)
        self.messages.append({
            "content": content,
            "embed": embed,
            "view": view,
            **kwargs,
        })
        return message


class FakeBot:
    def __init__(self, channel):
        self.channel = channel
        self.user = SimpleNamespace(avatar=None)

    def get_channel(self, channel_id):
        if channel_id == self.channel.id:
            return self.channel
        return None


class FakeSetupPrivateRoomDB:
    def __init__(self):
        self.saved_shop_messages = []

    async def get_category_id(self):
        return 42

    async def get_active_rooms_count(self):
        return 7

    async def save_shop_message(self, channel_id, message_id):
        self.saved_shop_messages.append((channel_id, message_id))


def _install_translations(monkeypatch):
    translations = {
        "privateroom.messages.error_insufficient_balance": "insufficient balance",
        "privateroom.messages.error_no_room_for_renewal": "no active room",
        "privateroom.messages.error_room_not_found": "room not found",
        "privateroom.messages.error_renewal_too_early": "too early {days_remaining}/{threshold}",
        "privateroom.messages.error_renewal_failed": "renewal failed",
        "privateroom.messages.renewal_success_title": "renewal ok",
        "privateroom.messages.renewal_room_success_title": "room renewal ok",
        "privateroom.messages.renewal_room_success_description": (
            "owner={owner}; days={extend_days}; until={new_end_date}"
        ),
        "privateroom.messages.renewal_room_success_footer": "renewal footer",
        "privateroom.messages.renewal_dm_success_title": "dm renewal ok",
        "privateroom.messages.renewal_dm_success_description": "days={extend_days}; until={new_end_date}",
        "privateroom.messages.renewal_dm_success_button": "open room",
        "privateroom.messages.setup_success": "setup in {channel}",
        "privateroom.messages.setup_fail": "setup failed: {error}",
        "privateroom.messages.error_no_category": "no category",
        "privateroom.messages.shop_cleaned_old": "cleaned {count}",
        "privateroom.messages.shop_button_label": "Buy room",
        "privateroom.messages.shop_renewal_button_label": "Renew room",
        "privateroom.messages.shop_restore_button_label": "Restore room",
        "privateroom.messages.shop_title": "Room shop",
        "privateroom.messages.shop_description": (
            "cost={points_cost}; duration={duration}; hours={hours_threshold}; "
            "booster={booster_hours}; available={available_rooms}/{max_rooms}"
        ),
        "privateroom.messages.shop_footer": "Room footer",
    }
    monkeypatch.setattr(privateroom_cog, "t", lambda key: translations[key])
    for module in (checkout, lifecycle, notifications):
        monkeypatch.setattr(module, "t", privateroom_cog.t)
    monkeypatch.setattr("bot.cogs.privateroom.views.t", lambda key, **kwargs: translations[key])


@asynccontextmanager
async def room_store(tmp_path, monkeypatch, balance=1000, *, existing=True):
    if existing:
        _install_translations(monkeypatch)
    monkeypatch.setattr(checkout, "datetime", FrozenDatetime)
    monkeypatch.setattr(lifecycle, "datetime", FrozenDatetime)
    monkeypatch.setattr(privateroom_db, "datetime", FrozenDatetime)
    settings = {
        "main": {"guild_id": 1, "db_path": str(tmp_path / "store.db"), "features": {"shop": False}},
        "privateroom": {"room_duration_days": 31, "check_time_hour": 8, "check_time_minute": 15,
                        "shop_enabled": not existing},
        "role": {},
    }
    monkeypatch.setattr(privateroom_cog.config, "get_config", lambda name="main", **kw: settings[name])
    channel = FakeChannel()
    channel.guild = SimpleNamespace(id=1)
    channel.type = discord.ChannelType.voice
    channel.delete = AsyncMock()
    cog = PrivateRoomCog(FakeBot(channel))
    cog.send_expiration_notification = AsyncMock()
    user = FakeUser()
    interaction = FakeInteraction(user)
    interaction.id = 42
    try:
        await cog.db.initialize_database()
        await cog.shop_db.initialize_database()
        await cog.shop_db.update_user_balance(user.id, balance)
        if existing:
            await cog.db.create_room(channel.id, user.id, datetime(2026, 2, 1), datetime(2026, 3, 2, 8))
        else:
            await cog.db.set_category_id(321)
            interaction.guild = SimpleNamespace(
                id=1, default_role=object(), me=object(), get_channel=lambda _: object(),
                create_voice_channel=AsyncMock(return_value=channel),
            )
        yield cog, channel, interaction
    finally:
        await cog.shop_db.close()


def test_purchase_and_recovery_keep_one_paid_term(tmp_path, monkeypatch):
    async def scenario():
        async with room_store(tmp_path, monkeypatch, balance=600, existing=False) as (cog, channel, interaction):
            user_id = interaction.user.id
            with monkeypatch.context() as quote:
                quote.setattr(cog.db, "get_user_monthly_voice_seconds", AsyncMock(side_effect=TimeoutError))
                await cog.handle_purchase_request(interaction)
                reply = interaction.followup.messages.pop()
                assert reply["content"] == privateroom_cog.t("privateroom.messages.error_quote_failed")
                assert reply["ephemeral"] and reply["view"] is None

            with monkeypatch.context() as quote:
                quote.setattr(cog.db, "get_user_monthly_voice_seconds", AsyncMock(return_value=0))
                cog.conf.update(points_cost=300, voice_hours_threshold=100, booster_discount_hours=50)
                cog.role_config = {}
                await cog.handle_purchase_request(interaction)
                assert interaction.followup.messages.pop()["view"] is None
                cog.role_config = {"signature": {"helper_role_id": 73}}
                interaction.guild.get_role = lambda uid: None
                interaction.user.roles = []
                await cog.handle_purchase_request(interaction)
                assert interaction.followup.messages.pop()["view"] is None
                del interaction.user.roles
                interaction.guild.fetch_member = AsyncMock(side_effect=TimeoutError)
                await cog.handle_purchase_request(interaction)
                assert interaction.followup.messages.pop()["view"] is None
                interaction.guild.fetch_member = AsyncMock(return_value=SimpleNamespace(roles=[SimpleNamespace(id=73)]))
                await cog.handle_purchase_request(interaction)
                assert interaction.followup.messages.pop()["view"].cost == 150

            async def submit(cost, previous=None):
                modal = PurchaseModal(cog, cost, 600, is_restore=previous is not None, old_room=previous)
                modal.confirmation._value = "yes"
                await modal.on_submit(interaction)

            # A second checkout spends 50 points while Discord creates the channel.
            async def create(**kwargs):
                await cog.shop_db.makeup_checkin(user_id, "2026-04-22", cost=50)
                return channel

            interaction.guild.create_voice_channel.side_effect = create
            await submit(600)
            assert await cog.shop_db.get_user_balance(user_id) == 550
            assert await cog.db.get_active_rooms_count() == 0
            channel.delete.assert_awaited_once()

            interaction.guild.create_voice_channel.side_effect = None
            await submit(550)
            original = await cog.db.get_active_room_by_user(user_id)
            assert original["room_id"] == channel.id
            assert await cog.shop_db.get_user_balance(user_id) == 0

            cog.bot.get_channel = lambda _: None
            cog.bot.fetch_channel = AsyncMock(side_effect=discord.NotFound(
                SimpleNamespace(status=404, reason="gone"), {"code": 10003, "message": "Unknown Channel"},
            ))
            replacement = FakeChannel(id=888)
            interaction.guild.create_voice_channel.return_value = replacement
            await submit(0, original)
            restored = await cog.db.get_active_room_by_user(user_id)
            assert restored == {**original, "room_id": replacement.id}
            assert await cog.shop_db.get_transaction_count(user_id) == 2  # One makeup and one purchase.

            await cog.db.deactivate_room(replacement.id)
            await submit(0, restored)
            assert await cog.db.get_active_rooms_count() == 0
            assert interaction.guild.create_voice_channel.await_count == 3

    asyncio.run(scenario())


def test_paid_renewal_survives_an_earlier_expiry_scan(tmp_path, monkeypatch):
    async def scenario():
        async with room_store(tmp_path, monkeypatch) as (cog, channel, interaction):
            user = interaction.user
            [candidate] = await cog.db.get_expired_rooms()
            # Simulate a database-side adjustment. Both receipts must use the persisted term.
            await cog.shop_db._execute_write("""
                CREATE TRIGGER adjust_term AFTER UPDATE OF end_date ON privateroom_rooms
                WHEN NEW.end_date='2026-05-24T08:00:00'
                BEGIN UPDATE privateroom_rooms SET end_date='2026-05-25T08:00:00' WHERE room_id=NEW.room_id; END
            """)
            assert await cog.process_advance_renewal(interaction, cost=520, quote=candidate)
            assert await cog.shop_db.get_user_balance(user.id) == 480
            assert await cog.shop_db.get_transaction_count(user.id) == 1
            assert interaction.followup.messages[-1]["content"] == "renewal ok"
            assert channel.messages[0]["embed"].description.endswith("until=2026-05-25 08:00")
            assert user.dms[0]["embed"].description == "days=31; until=2026-05-25 08:00"

            cog.db.get_expired_rooms = AsyncMock(return_value=[candidate])
            monkeypatch.setattr(privateroom_cog, "datetime", FrozenDatetime)
            sleep = AsyncMock()
            monkeypatch.setattr(discord.utils, "sleep_until", sleep)
            await cog.check_expired_rooms()
            sleep.assert_awaited_once_with(datetime(2026, 4, 24, 8, 15).astimezone())
            cog.db.get_expired_rooms.assert_awaited_once()
            assert (await cog.db.get_active_room_by_user(user.id))["end_date"] == datetime(2026, 5, 25, 8)
            channel.delete.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["invalid_term", "ledger", "insufficient_balance"])
def test_failed_renewal_preserves_the_original_room_and_balance(tmp_path, monkeypatch, failure):
    async def scenario():
        balance = 500 if failure == "insufficient_balance" else 1000
        async with room_store(tmp_path, monkeypatch, balance) as (cog, channel, interaction):
            user = interaction.user
            original = await cog.db.get_active_room_by_user(user.id)
            if failure == "invalid_term":
                await cog.shop_db._execute_write("""
                    CREATE TRIGGER invalid_term AFTER UPDATE OF end_date ON privateroom_rooms
                    BEGIN UPDATE privateroom_rooms SET end_date=OLD.end_date WHERE room_id=NEW.room_id; END
                """)
            elif failure == "ledger":
                await cog.shop_db._execute_write("""
                    CREATE TRIGGER fail_ledger BEFORE INSERT ON shop_transactions
                    BEGIN SELECT RAISE(ABORT, 'ledger unavailable'); END
                """)
            assert not await cog.process_advance_renewal(interaction, cost=520)
            assert await cog.db.get_active_room_by_user(user.id) == original
            assert await cog.shop_db.get_user_balance(user.id) == balance
            assert await cog.shop_db.get_transaction_count(user.id) == 0
            expected = "insufficient balance" if failure == "insufficient_balance" else "renewal failed"
            assert interaction.followup.messages[-1]["content"] == expected
            assert channel.messages == user.dms == []

    asyncio.run(scenario())


def test_expiry_retries_a_failed_channel_deletion(tmp_path, monkeypatch):
    async def scenario():
        async with room_store(tmp_path, monkeypatch) as (cog, channel, interaction):
            # A migrated user may have another active room with a later expiry.
            await cog.db.create_room(111, interaction.user.id, datetime(2026, 4, 1), datetime(2026, 5, 1))
            cog.bot.get_channel = lambda _: None
            cog.bot.fetch_channel = AsyncMock(return_value=channel)
            channel.delete.side_effect = [discord.HTTPException(SimpleNamespace(status=503, reason="busy"), "retry"), None]
            await cog.scan_expired_rooms()
            assert await cog.db.get_active_rooms_count() == 2
            await cog.scan_expired_rooms()
            assert await cog.db.get_active_rooms_count() == 1
            assert (await cog.db.get_active_room_by_user(interaction.user.id))["room_id"] == 111
            cog.send_expiration_notification.assert_awaited_once()

    asyncio.run(scenario())


def test_setup_shop_sends_components_v2_panel_without_embed(monkeypatch):
    async def scenario():
        _install_translations(monkeypatch)

        async def allow_channel(_interaction):
            return True

        monkeypatch.setattr(privateroom_cog, "check_channel_validity", allow_channel)
        monkeypatch.setattr(privateroom_cog.discord, "TextChannel", FakeChannel)

        channel = FakeChannel(id=777, mention="<#777>")
        cog = object.__new__(PrivateRoomCog)
        cog.bot = FakeBot(channel)
        cog.conf = {
            "points_cost": 100,
            "room_duration_days": 30,
            "voice_hours_threshold": 10,
            "booster_discount_hours": 2,
            "max_rooms": 40,
        }
        cog.db = FakeSetupPrivateRoomDB()

        async def verify_shop_messages():
            return 0

        cog.verify_shop_messages = verify_shop_messages
        interaction = FakeInteraction(FakeUser())

        await PrivateRoomCog.setup_shop.callback(cog, interaction, channel)

        assert interaction.response.deferred == [{"ephemeral": True}]
        assert channel.messages[0]["embed"] is None
        (panel,) = channel.messages[0]["view"].to_components()
        assert panel["type"] == 17
        header, separator, footer, controls = panel["components"]
        assert header["content"].startswith("### Room shop")
        assert "available=33/40" in header["content"]
        assert separator["type"] == 14 and separator["divider"]
        assert footer["content"] == "-# Room footer"
        assert [button["label"] for button in controls["components"]] == [
            "Buy room", "Renew room", "Restore room",
        ]
        assert cog.db.saved_shop_messages == [(777, 9001)]
        assert interaction.followup.messages[-1]["content"] == "setup in <#777>"

    asyncio.run(scenario())
