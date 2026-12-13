import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from bot.cogs.shop import modals as shop_modals
from bot.cogs.shop import views as shop_views
from bot.cogs.shop.modals import CheckinMakeupModal
from bot.cogs.shop.views import CheckinEmbedView
from bot.utils.shop_db import ShopDatabaseManager


SHOP_CONFIG = {
    "checkin_daily_reward": 20,
    "makeup_checkin_limit_per_month": 2,
    "makeup_checkin_cost": 50,
    "checkin_embed_color": "FFD700",
}

SHOP_TEXT = {
    "shop.checkin_panel_inactive": "inactive",
    "shop.checkin_button_daily_text": "Daily",
    "shop.checkin_button_makeup_text": "Makeup",
    "shop.checkin_button_query_text": "Query",
    "shop.checkin_embed_title": "Checkin panel {date}",
    "shop.checkin_embed_description": "Panel intro",
    "shop.checkin_embed_count_field": "Count",
    "shop.checkin_embed_first_field": "First",
    "shop.checkin_embed_no_checkin": "none",
    "shop.checkin_embed_footer": "Panel footer",
    "shop.checkin_daily_not_in_voice_private": "not in voice",
    "shop.checkin_daily_success_private": "daily reward {reward}",
    "shop.checkin_daily_already_private": "already checked",
    "shop.checkin_private_embed_title": "Checkin {user_name}",
    "shop.checkin_embed_balance": "balance={balance}",
    "shop.checkin_embed_streak": "streak={streak}",
    "shop.checkin_embed_max_streak": "max={max_streak}",
    "shop.checkin_footer": "reward={reward}",
    "shop.makeup_checkin_no_quota_description": "no quota {limit}",
    "shop.makeup_checkin_no_missed_days_description": "no missed days",
    "shop.makeup_checkin_insufficient_balance_description": "need {cost}, balance {balance}",
    "shop.makeup_modal_title": "Makeup confirm",
    "shop.makeup_modal_info_label": "Makeup info",
    "shop.makeup_modal_info_format": "remaining={remaining}; total={total}; cost={cost}; balance={balance}",
    "shop.makeup_modal_confirm_label": "Confirm",
    "shop.makeup_modal_confirm_placeholder": "type yes",
    "shop.makeup_modal_invalid_confirm": "invalid confirm",
    "shop.makeup_modal_success_private": "makeup {date} cost {cost}",
    "shop.makeup_already_checked_in": "already checked {date}",
    "shop.checkin_save_failed": "retry",
}


class FakeResponse:
    def __init__(self, events):
        self.events = events
        self.messages = []
        self.modals = []

    async def send_message(self, content=None, *, embed=None, ephemeral=False, **kwargs):
        self.events.append(("response", content))
        self.messages.append({
            "content": content,
            "embed": embed,
            "ephemeral": ephemeral,
            **kwargs,
        })

    async def send_modal(self, modal):
        self.events.append(("modal", type(modal).__name__))
        self.modals.append(modal)

    async def defer(self, *, ephemeral=False, **kwargs):
        self.events.append(("defer", ephemeral))


class FakeFollowup:
    def __init__(self, events):
        self.events = events
        self.messages = []

    async def send(self, content=None, *, embed=None, ephemeral=False, **kwargs):
        self.events.append(("followup", content))
        self.messages.append({
            "content": content,
            "embed": embed,
            "ephemeral": ephemeral,
            **kwargs,
        })


class FakeInteraction:
    def __init__(self, user, events):
        self.user = user
        self.channel_id = 42
        self.message = SimpleNamespace(id=12)
        self.response = FakeResponse(events)
        self.followup = FakeFollowup(events)


@dataclass
class FakeUser:
    id: int = 123
    display_name: str = "Zoyo"
    name: str = "zoyo_raw"
    avatar: object | None = None
    voice: object | None = field(default_factory=lambda: SimpleNamespace(channel=SimpleNamespace(id=77)))


@asynccontextmanager
async def _shop(tmp_path, user):
    db = ShopDatabaseManager(str(tmp_path / "shop.db"), SHOP_CONFIG)
    try:
        await db.initialize_database()
        assert await db.create_checkin_embed_record(42, 12, date.today().isoformat())
        await db.update_user_balance(user.id, 100)
        yield db
    finally:
        await db.close()


async def _reject_payments(db):
    await db._execute_write("""
        CREATE TEMP TRIGGER fail_ledger BEFORE INSERT ON shop_transactions
        BEGIN SELECT RAISE(ABORT, 'ledger unavailable'); END
    """)


class FakeShopCog:
    def __init__(self, events):
        self.events = events

    async def update_checkin_embeds_after_checkin(self, user_id):
        self.events.append(("refresh_embeds", user_id))


def _install_translations(monkeypatch):
    monkeypatch.setattr(shop_views, "t", lambda key, **kwargs: SHOP_TEXT[key])
    monkeypatch.setattr(shop_modals, "t", lambda key, **kwargs: SHOP_TEXT[key])


def _build_checkin_view(events, db):
    return CheckinEmbedView(
        cog=FakeShopCog(events),
        bot=SimpleNamespace(user=SimpleNamespace(avatar=None)),
        db=db,
        conf=SHOP_CONFIG,
    )


async def _click(view, custom_id, interaction):
    if not await view.interaction_check(interaction):
        return
    button = next(
        child for child in view.walk_children()
        if getattr(child, "custom_id", None) == custom_id
    )
    await button.callback(interaction)


def test_daily_checkin_requires_voice_channel(tmp_path, monkeypatch):
    async def scenario():
        _install_translations(monkeypatch)
        events = []
        interaction = FakeInteraction(FakeUser(voice=None), events)
        async with _shop(tmp_path, interaction.user) as db:
            await _click(_build_checkin_view(events, db), "checkin_daily", interaction)

        assert interaction.response.messages == [
            {"content": "not in voice", "embed": None, "ephemeral": True},
        ]
        assert events == [("response", "not in voice")]

    asyncio.run(scenario())


def test_daily_checkin_rewards_once_and_responds_before_refreshing_panel(tmp_path, monkeypatch):
    async def scenario():
        _install_translations(monkeypatch)
        user = FakeUser()
        events = []
        async with _shop(tmp_path, user) as db:
            view = _build_checkin_view(events, db)
            old = FakeInteraction(user, events)
            old.message.id = 11
            await _click(view, "checkin_daily", old)
            assert events.pop() == ("response", "inactive")
            assert await db.get_user_balance(user.id) == 100
            await _reject_payments(db)
            failed = FakeInteraction(user, events)
            await _click(view, "checkin_daily", failed)
            assert events == [("response", "retry")]
            assert await db.get_checkin_history_by_month(user.id) == []
            assert (await db.get_checkin_status(user.id))["last_checkin"] is None
            assert await db.get_user_balance(user.id) == 100

            await db._execute_write("DROP TRIGGER fail_ledger")
            events.clear()
            interaction = FakeInteraction(user, events)
            await _click(view, "checkin_daily", interaction)
            await _click(view, "checkin_daily", FakeInteraction(user, events))
            assert events == [
                ("response", "daily reward 20"),
                ("refresh_embeds", user.id),
                ("response", "already checked"),
            ]
            response = interaction.response.messages[0]
            assert response["ephemeral"] is True
            assert response["embed"].title == "Checkin Zoyo"
            assert [field.value for field in response["embed"].fields] == ["balance=120", "streak=1", "max=1"]
            assert await db.get_user_balance(user.id) == 120
            (entry,) = await db.get_transaction_history(user.id)
            assert entry[2:6] == ("checkin", 20, 120, user.id)

    asyncio.run(scenario())


async def _open_makeup(view, user):
    interaction = FakeInteraction(user, [])
    await _click(view, "checkin_makeup", interaction)
    (modal,) = interaction.response.modals
    assert isinstance(modal, CheckinMakeupModal)
    return modal


async def _submit_makeup(modal, user):
    modal.confirm_field._value = "yes"
    interaction = FakeInteraction(user, [])
    await modal.on_submit(interaction)
    (reply,) = interaction.followup.messages
    assert reply["ephemeral"] is True
    return reply["content"]


async def _makeup_view(db, user):
    earlier = (date.today() - timedelta(days=4)).isoformat()
    await db._execute_write(
        "INSERT INTO shop_checkin_records(user_id, checkin_date, checkin_timestamp) VALUES(?,?,?)",
        (user.id, earlier, earlier),
    )
    return _build_checkin_view([], db)


def test_makeup_can_retry_after_ledger_failure_and_replay_only_charges_once(tmp_path, monkeypatch):
    async def scenario():
        _install_translations(monkeypatch)
        user = FakeUser()
        async with _shop(tmp_path, user) as db:
            view = await _makeup_view(db, user)
            missed = (date.today() - timedelta(days=1)).isoformat()
            await _reject_payments(db)
            assert await _submit_makeup(await _open_makeup(view, user), user) == "retry"
            assert await db.find_latest_missed_checkin(user.id) == missed
            assert (await db.get_checkin_status(user.id))["last_checkin"] is None
            await db._execute_write("DROP TRIGGER fail_ledger")

            first, second = await _open_makeup(view, user), await _open_makeup(view, user)
            assert first.missed_date == second.missed_date == missed
            assert await db.get_user_balance(user.id) == 100
            assert await db.get_makeup_count_this_month(user.id) == 0
            assert await _submit_makeup(first, user) == f"makeup {missed} cost 50"
            assert await _submit_makeup(second, user) == f"already checked {missed}"
            assert await db.get_user_balance(user.id) == 50
            assert await db.get_makeup_count_this_month(user.id) == 1
            assert await db.get_today_checkin_count(missed) == 1
            assert (await db.get_checkin_status(user.id))["streak"] == 1
            (entry,) = await db.get_transaction_history(user.id)
            assert entry[2:6] == ("makeup_checkin", -50, 50, user.id)

    asyncio.run(scenario())


@pytest.mark.parametrize(("spent", "reply"), [(80, "need 50, balance 20"), (0, "no quota 2")])
def test_makeup_rechecks_balance_and_quota_after_form_open(tmp_path, monkeypatch, spent, reply):
    async def scenario():
        _install_translations(monkeypatch)
        user = FakeUser()
        async with _shop(tmp_path, user) as db:
            view = await _makeup_view(db, user)
            modal = await _open_makeup(view, user)
            if spent:
                await db.update_user_balance(user.id, -spent)
            else:
                for days in (3, 2):
                    day = (date.today() - timedelta(days=days)).isoformat()
                    assert await db.add_makeup_record(user.id, day)
            used = await db.get_makeup_count_this_month(user.id)
            status = await db.get_checkin_status(user.id)
            assert await _submit_makeup(modal, user) == reply
            assert await db.get_user_balance(user.id) == 100 - spent
            assert await db.get_makeup_count_this_month(user.id) == used
            assert await db.get_checkin_status(user.id) == status
            assert await db.find_latest_missed_checkin(user.id) == modal.missed_date
            assert await db.get_transaction_count(user.id) == 0

    asyncio.run(scenario())
