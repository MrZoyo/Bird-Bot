import asyncio
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from bot.cogs.giveaway import cog as giveaway_cog
from bot.cogs.giveaway import modals as giveaway_modals
from bot.cogs.giveaway import views as giveaway_views
from bot.cogs.giveaway.cog import GiveawayCog
from bot.cogs.giveaway.modals import GiveawayDraftState, GiveawayDraftView
from bot.cogs.giveaway.views import GiveawayPanelView, GiveawayParticipationView
from bot.utils.giveaway_db import GiveawayDatabaseManager


GIVEAWAY_TEXT = {
    "giveaway.draft_inactive": "inactive",
    "giveaway.eligibility_unavailable": "unavailable",
    "giveaway.giveaway_join_button_label": "Join",
    "giveaway.giveaway_exit_button_label": "Exit",
    "giveaway.giveaway_already_joined_message": "already joined",
    "giveaway.giveaway_joined_message": "joined",
    "giveaway.giveaway_leave_message": "left",
    "giveaway.giveaway_not_access_message": "not eligible",
    "giveaway.giveaway_default_provider": "Default Provider",
    "giveaway.giveaway_embed_title_open": "Giveaway: {prizes}",
    "giveaway.giveaway_embed_end_label": "[ENDED] ",
    "giveaway.giveaway_embed_cancel_label": "[CANCEL] ",
    "giveaway.giveaway_embed_earlyend_label": "[EARLY] ",
    "giveaway.giveaway_embed_provider_title": "Provider",
    "giveaway.giveaway_embed_timeend_title": "Ends",
    "giveaway.giveaway_embed_winner_number_title": "Winners",
    "giveaway.giveaway_embed_participants_title": "Participants",
    "giveaway.giveaway_embed_participants_text": "in progress",
    "giveaway.giveaway_embed_description_title": "Description",
    "giveaway.giveaway_embed_footer": "ID {giveaway_id}",
    "giveaway.giveaway_embed_winner_title": "Winner list",
    "giveaway.giveaway_requirement_title": "Requirements",
    "giveaway.giveaway_requirement_text": "r={reaction_req}; m={message_req}; t={timespent_req}",
    "giveaway.giveaway_no_requirement_text": "none",
    "giveaway.giveaway_duration_label": "Duration",
    "giveaway.giveaway_winners_label": "Winners",
    "giveaway.giveaway_provider_label": "Provider",
    "giveaway.giveaway_description_default": "No description",
    "giveaway.giveaway_draft_edit_button": "Edit",
    "giveaway.giveaway_draft_limits_button": "Limits",
    "giveaway.giveaway_draft_image_button": "Image",
    "giveaway.giveaway_draft_publish_button": "Publish",
    "giveaway.giveaway_draft_owner_only_message": "owner only",
    "giveaway.giveaway_draft_no_image": "no image",
    "giveaway.giveaway_draft_title": "Draft",
    "giveaway.giveaway_draft_prizes_title": "Prize",
    "giveaway.giveaway_draft_missing_value": "missing",
    "giveaway.giveaway_draft_image_title": "Image",
    "giveaway.giveaway_already_published_message": "already published",
    "giveaway.giveaway_draft_missing_basic_message": "missing basic",
    "giveaway.giveaway_channel_missing_message": "missing channel",
    "giveaway.giveaway_published_title": "Published",
    "giveaway.giveaway_published_message": "published {giveaway_id}",
    "giveaway.giveaway_end_message": "ended",
}


class FakeResponse:
    def __init__(self, events):
        self.events = events
        self.messages = []
        self._done = False

    def is_done(self):
        return self._done

    async def send_message(self, content=None, *, embed=None, view=None, ephemeral=False, **kwargs):
        self._done = True
        self.events.append(("response", content or (embed.title if embed else None)))
        self.messages.append({
            "content": content,
            "embed": embed,
            "view": view,
            "ephemeral": ephemeral,
            **kwargs,
        })

    async def defer(self, *, ephemeral=False, **kwargs):
        self._done = True
        self.events.append(("defer", ephemeral, kwargs))

    async def edit_message(self, *, content=None, view=None, **kwargs):
        self._done = True
        self.events.append(("edit_message", content, type(view).__name__ if view else None))
        self.messages.append({
            "content": content,
            "view": view,
            **kwargs,
        })


class FakeInteraction:
    def __init__(self, user, events):
        self.user = user
        self.response = FakeResponse(events)
        self.followup = FakeFollowup(events)
        self.edits = []

    async def edit_original_response(self, **kwargs):
        self.edits.append(kwargs)


@dataclass
class FakeUser:
    id: int
    display_name: str
    name: str
    mention: str


class FakeFollowup:
    def __init__(self, events):
        self.events = events
        self.messages = []

    async def send(self, content=None, *, ephemeral=False, **kwargs):
        if "view" in kwargs:
            assert isinstance(kwargs["view"], discord.ui.View)
        self.events.append(("followup", content, ephemeral))
        self.messages.append({
            "content": content,
            "ephemeral": ephemeral,
            **kwargs,
        })


class FakeMessage:
    def __init__(self, message_id, events):
        self.id = message_id
        self.events = events
        self.embeds = [discord.Embed(title="Giveaway", color=discord.Color.blue())]
        self.embeds[0].add_field(name="Participants", value="0", inline=True)
        self.edits = []

    async def edit(self, *, embed=None, view=None, **kwargs):
        self.events.append(("message_edit", embed.title if embed else None, type(view).__name__))
        self.edits.append({
            "embed": embed,
            "view": view,
            **kwargs,
        })


class FakeChannel:
    def __init__(self, channel_id, message, events):
        self.id = channel_id
        self.message = message
        self.events = events

    async def fetch_message(self, message_id):
        self.events.append(("fetch_message", self.id, message_id))
        return self.message


class FakePublishChannel:
    def __init__(self, channel_id, events):
        self.id = channel_id
        self.events = events
        self.send_kwargs = None

    async def send(self, **kwargs):
        self.events.append(("channel_send", kwargs))
        self.send_kwargs = kwargs
        return SimpleNamespace(id=901, attachments=[])


class FakeBot:
    def __init__(self, *, channel=None, cog=None):
        self.user = SimpleNamespace(avatar=SimpleNamespace(url="https://example.com/bot.png"))
        self.channel = channel
        self.cog = cog

    def get_channel(self, channel_id):
        if self.channel and channel_id == self.channel.id:
            return self.channel
        return None

    def get_cog(self, name):
        if name == "GiveawayCog":
            return self.cog
        return None


def _install_view_config(monkeypatch):
    monkeypatch.setattr(giveaway_views, "t", lambda key: GIVEAWAY_TEXT[key])


def _fake_t(key, **kwargs):
    value = GIVEAWAY_TEXT[key]
    return value.format_map(kwargs) if kwargs else value


def _walk_components(components):
    for component in components:
        yield component
        yield from _walk_components(component.get("components") or [])
        if component.get("accessory"):
            yield from _walk_components([component["accessory"]])


def test_giveaway_panel_uses_embed_image_and_disabled_button(monkeypatch):
    _install_view_config(monkeypatch)
    bot = FakeBot()
    record = {
        "giveaway_id": "ga-1",
        "starttime": "2026-06-29T12:00:00",
        "duration": 60,
        "winner_number": 2,
        "prizes": "Prize",
        "description": "Desc",
        "reaction_req": 1,
        "message_req": 2,
        "timespent_req": 180,
        "provider": "Provider",
        "image_url": "https://example.com/prize.png",
    }

    view = GiveawayPanelView(
        bot,
        "ga-1",
        10,
        record=record,
        participant_count=3,
        status="cancelled",
        disabled=True,
    )
    components = view.to_components()
    button = next(component for component in _walk_components(components) if component["type"] == 2)
    embed = view.format_embed()

    assert components[0]["type"] == 1
    assert embed.title == "[CANCEL] Giveaway: Prize"
    assert embed.description is None
    assert embed.color == discord.Color.orange()
    assert [field.name for field in embed.fields[:4]] == [
        "Provider",
        "Ends",
        "Winners",
        "Participants",
    ]
    assert embed.fields[0].inline is False
    assert embed.fields[0].value == "Provider"
    assert embed.fields[1].inline is True
    assert embed.fields[2].value == "2"
    assert embed.fields[3].value == "3"
    assert embed.fields[4].name == "Requirements"
    assert embed.fields[5].name == "Description"
    assert embed.image.url == "https://example.com/prize.png"
    assert embed.thumbnail.url == "https://example.com/bot.png"
    assert button["custom_id"] == "participate_ga-1"
    assert button["disabled"] is True


def test_giveaway_panel_keeps_image_for_ended_state_from_attachment_filename(monkeypatch):
    _install_view_config(monkeypatch)
    bot = FakeBot()
    record = {
        "giveaway_id": "ga-1",
        "starttime": "2026-06-29T12:00:00",
        "duration": 60,
        "winner_number": 1,
        "prizes": "Prize",
        "description": "",
        "reaction_req": 0,
        "message_req": 0,
        "timespent_req": 0,
        "provider": "Provider",
        "image_url": None,
        "image_filename": "prize.png",
    }

    view = GiveawayPanelView(
        bot,
        "ga-1",
        10,
        record=record,
        participant_count=2,
        status="ended",
        winners=[f"<@{10**18 + i}>" for i in range(99)],
        disabled=True,
    )
    embed = view.format_embed()

    assert embed.image.url == "attachment://prize.png"
    assert embed.title == "[ENDED] Giveaway: Prize"
    fields = [f.value for f in embed.fields if f.name == "Winner list"]
    assert all(len(value) <= 1024 for value in fields)
    assert ", ".join(fields).split(", ") == view.winners


def test_giveaway_draft_uses_embed_panel(monkeypatch):
    _install_view_config(monkeypatch)
    monkeypatch.setattr(giveaway_modals, "t", _fake_t)
    state = GiveawayDraftState(
        creator_id=123,
        giveaway_channel_id=10,
        default_provider="Default Provider",
        duration_text="30m",
        duration_minutes=30,
        winner_number=1,
        prizes="Prize",
        description="Desc",
        image_filename="prize.png",
    )

    view = GiveawayDraftView(FakeBot(), None, state)
    components = view.to_components()
    embed = view.format_embed()

    assert components[0]["type"] == 1
    assert embed.title == "Draft"
    assert [field.name for field in embed.fields[:4]] == [
        "Prize",
        "Duration",
        "Provider",
        "Winners",
    ]
    assert embed.fields[0].inline is False
    assert embed.fields[0].value == "Prize"
    assert embed.fields[1].value == "30m"
    assert embed.fields[-1].name == "Image"
    assert embed.fields[-1].value == "prize.png"


def test_giveaway_draft_publish_sends_v2_panel_and_persists(tmp_path, monkeypatch):
    async def scenario():
        _install_view_config(monkeypatch)
        monkeypatch.setattr(giveaway_modals, "t", _fake_t)
        events = []
        channel = FakePublishChannel(10, events)
        cog = SimpleNamespace(giveaways={})
        bot = FakeBot(channel=channel, cog=cog)
        db = GiveawayDatabaseManager(str(tmp_path / 'draft.db'))
        await db.initialize_database()
        state = GiveawayDraftState(
            creator_id=123,
            giveaway_channel_id=10,
            default_provider="Default Provider",
            duration_text="30m",
            duration_minutes=30,
            winner_number=1,
            prizes="Prize",
            description="Desc",
        )
        view = GiveawayDraftView(bot, db, state)
        interaction = FakeInteraction(FakeUser(123, "User", "user", "<@123>"), events)

        await asyncio.gather(view.publish(interaction), view.publish(_interaction(123)))
        assert sum(event[0] == "channel_send" for event in events) == 1

        assert events[0] == ("defer", False, {})
        embed = channel.send_kwargs["embed"]
        assert embed.title == "Giveaway: Prize"
        assert (embed.fields[3].name, embed.fields[3].value) == ("Participants", "in progress")
        assert channel.send_kwargs["view"].to_components()[0]["type"] == 1
        (giveaway_id,) = await db.fetch_all_giveaway_ids()
        record = await db.fetch_giveaway(giveaway_id)
        assert record["winner_number"] == 1 and record["prizes"] == "Prize"
        assert record["provider"] == "Default Provider" and record["ui_version"] == 2
        assert cog.giveaways[str(giveaway_id)].message_id == 901
        assert await db.load_giveaway_views() == [(str(giveaway_id), "10", "901")]
        assert interaction.edits[0]["content"] is None
        assert interaction.edits[0]["embed"].title == "Published"
        assert interaction.edits[0]["view"].to_components() == []

    asyncio.run(scenario())


async def _build_command_cog(tmp_path, monkeypatch):
    _install_view_config(monkeypatch)
    monkeypatch.setattr(giveaway_cog, "t", _fake_t)

    async def permitted(*args, **kwargs):
        return True

    monkeypatch.setattr(giveaway_cog, "check_channel_validity", permitted)
    cog = object.__new__(GiveawayCog)
    cog._giveaway_locks = {}
    cog.giveaways = {}
    cog.giveaway_channel_id = 10
    cog.giveaway_embed_cancel_label = "[CANCEL] "
    cog.giveaway_embed_earlyend_label = "[EARLY] "
    cog.giveaway_embed_end_label = "[END] "
    cog.giveaway_embed_winner_title = "Winners"
    message = FakeMessage(900, [])
    cog.bot = FakeBot(channel=FakeChannel(10, message, []), cog=cog)
    cog.bot.is_closed = lambda: False
    cog.db = GiveawayDatabaseManager(str(tmp_path / 'giveaway.db'))
    await cog.db.initialize_database()
    await cog.db.insert_giveaway(
        1, 900, datetime.now().isoformat(), 60, 1, "Prize", "Desc", 99, None, 0, 0, 0,
    )
    return cog, message


def _interaction(user_id):
    return FakeInteraction(FakeUser(user_id, "User", "user", f"<@{user_id}>"), [])


def test_giveaway_concurrent_join_and_exit_from_both_panels(tmp_path, monkeypatch):
    async def scenario():
        cog, message = await _build_command_cog(tmp_path, monkeypatch)
        legacy = GiveawayParticipationView(cog.bot, "0001", 10)
        panel = GiveawayPanelView(cog.bot, 1, 10)
        users = [_interaction(i) for i in range(1, 11)]
        await asyncio.gather(*(
            (legacy if i % 2 else panel).participate(user) for i, user in enumerate(users)
        ))
        assert all(u.followup.messages[0]["content"] == "joined" for u in users)
        assert all(u.followup.messages[0]["ephemeral"] for u in users)
        assert sorted(map(int, await cog.db.fetch_participant_ids(1))) == list(range(1, 11))
        assert message.edits[-1]["embed"].fields[0].value == "10"

        duplicate = _interaction(1)
        await panel.participate(duplicate)
        assert duplicate.followup.messages[0]["content"] == "already joined"
        leave = _interaction(1)
        await duplicate.followup.messages[0]["view"].children[0].callback(leave)
        assert leave.followup.messages[0]["content"] == "left"
        assert not await cog.db.is_participant(1, 1)
        assert message.edits[-1]["embed"].fields[0].value == "9"

        await cog.db.update_giveaway_duration(1, 0)
        late_join, late_exit = _interaction(1), _interaction(2)
        await asyncio.gather(legacy.participate(late_join), panel.exit(late_exit))
        assert all(u.followup.messages[0]["content"] == "ended" for u in (late_join, late_exit))
        assert sorted(map(int, await cog.db.fetch_participant_ids(1))) == list(range(2, 11))

    asyncio.run(scenario())


def test_participant_list_navigation(tmp_path, monkeypatch):
    async def scenario():
        cog, _ = await _build_command_cog(tmp_path, monkeypatch)
        cog.fetch_participant_ids = AsyncMock(return_value=[str(i) for i in range(1, 52)])
        request = _interaction(99)
        request.response.send_message = AsyncMock(return_value=Mock(spec=discord.InteractionCallbackResponse))
        await GiveawayCog.ga_participant.callback(cog, request, "1")
        first = request.response.send_message.await_args.kwargs
        view = first["view"]
        assert view.previous_button.disabled and not view.next_button.disabled
        assert first["embed"].description.splitlines()[-1] == "50. <@50>"

        for button, last in ((view.next_button, True), (view.next_button, True), (view.previous_button, False)):
            click = _interaction(99)
            await button.callback(click)
            edit, = click.edits
            assert edit["view"] is view
            assert view.next_button.disabled == last and view.previous_button.disabled != last
            assert edit["embed"].description == ("51. <@51>\n" if last else first["embed"].description)

    asyncio.run(scenario())


def test_cancel_giveaway_marks_ended_before_disabling_message(tmp_path, monkeypatch):
    async def scenario():
        cog, message = await _build_command_cog(tmp_path, monkeypatch)
        interaction = _interaction(1)
        normal_edit = message.edit

        async def edit(**kwargs):
            assert (await cog.db.fetch_giveaway(1))["is_end"]
            await normal_edit(**kwargs)

        message.edit = edit
        await GiveawayCog.cancel_giveaway.callback(cog, interaction, "1")
        assert message.edits[0]["embed"].title == "[CANCEL] Giveaway"
        assert all(child.disabled for child in message.edits[0]["view"].children)
        assert interaction.followup.messages[0]["content"] == "Giveaway 1 has been cancelled."
        assert interaction.followup.messages[0]["ephemeral"] is False

    asyncio.run(scenario())


def test_end_giveaway_commits_once_before_notifications_and_panel_edits(tmp_path, monkeypatch):
    async def scenario():
        cog, message = await _build_command_cog(tmp_path, monkeypatch)
        await cog.db.insert_giveaway(
            2, 901, datetime.now().isoformat(), 0, 1, "Prize", "Desc", 99, None, 0, 0, 0,
        )
        for giveaway_id in (1, 2):
            await cog.db.add_participant(giveaway_id, 101)
            await cog.db.add_participant(giveaway_id, 202)
        draws = []
        notifications = []

        def draw(population, k):
            draws.append(population)
            return [population[len(draws) - 1]]

        async def notify(winners, prize, giveaway_id):
            saved = await cog.db.fetch_winner_ids(giveaway_id)
            notifications.append((giveaway_id, winners, saved))
            if giveaway_id == 1:
                raise RuntimeError("notification failed")

        normal_edit = message.edit
        attempts = []

        async def transient_failure(**kwargs):
            attempts.append(kwargs["embed"].fields[-1].value)
            if len(attempts) == 1:
                raise discord.HTTPException(SimpleNamespace(status=503, reason="unavailable"), "retry")
            await normal_edit(**kwargs)

        monkeypatch.setattr(giveaway_cog.random, "sample", draw)
        cog.notify_winners = notify
        await GiveawayCog.end_giveaway.callback(cog, _interaction(1), "1")
        assert message.edits[0]["embed"].title == "[EARLY] Giveaway"
        assert message.edits[0]["embed"].fields[-1].value == "<@101>"
        assert all(child.disabled for child in message.edits[0]["view"].children)

        message.edit = transient_failure
        await GiveawayCog.check_giveaways.coro(cog)
        await GiveawayCog.check_giveaways.coro(cog)
        for giveaway_id in (1, 2):
            await GiveawayCog.end_giveaway.callback(cog, _interaction(1), str(giveaway_id))
            assert (await cog.db.fetch_giveaway(giveaway_id))["is_end"]
        assert attempts == ["<@202>", "<@202>"]
        assert len(draws) == 2
        assert notifications == [(1, ["101"], [101]), (2, ["202"], [202])]
        assert await cog.db.fetch_winner_ids(1) == [101]
        assert await cog.db.fetch_winner_ids(2) == [202]

    asyncio.run(scenario())
