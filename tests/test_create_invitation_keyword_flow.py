import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
from discord.http import handle_message_parameters

from bot.cogs.create_invitation import cog as invitation_cog
from bot.cogs import teamup_art
from bot.cogs.create_invitation.cog import (
    CreateInvitationCog,
    find_teamup_keyword_matches,
    is_single_person_waiting,
)
from bot.utils.i18n import t


class FakeMessage:
    def __init__(self, content):
        self.content = content
        self.author = SimpleNamespace(
            id=123,
            bot=False,
            voice=None,
            mention="<@123>",
        )
        self.guild = SimpleNamespace(id=789, unavailable=False, default_role=object())
        self.channel = SimpleNamespace(id=456, guild=self.guild)
        self.replies = []

    async def reply(self, content=None, **kwargs):
        self.replies.append({"content": content, **kwargs})


def test_single_person_waiting_requires_a_basic_teamup_match():
    cases = {
        "一等全世界": True,
        "1q4": True,
        "１Q五": True,
        "缺1": False,
        "等2": False,
        "21q4": False,
        "稍微一等": False,
        "1等": False,
        "一q": False,
    }

    for content, expected in cases.items():
        matches = find_teamup_keyword_matches(content)
        assert is_single_person_waiting(content, matches) is expected

    for incomplete in ("稍微一等", "1等", "一q"):
        assert find_teamup_keyword_matches(incomplete) == []


def _cog(monkeypatch):
    monkeypatch.setattr(invitation_cog, "log_keyword_detection", lambda *args: None)
    cog = object.__new__(CreateInvitationCog)
    cog.bot = SimpleNamespace(user=SimpleNamespace(id=999, avatar=None))
    cog.main_config = {"guild_id": 789}
    cog.conf = {"ignore_channel_ids": []}
    cog.ignore_user_ids = []
    cog.ignore_channel_message = "ignored"
    cog.default_create_room_channel_id = 321
    cog.failed_invite_responses = "publish failed"
    return cog


def _check_prompt(payload, *, solo, thumbnail):
    assert payload.get("content") is None
    assert "file" not in payload and "delete_after" not in payload
    with handle_message_parameters(
        view=payload["view"], allowed_mentions=payload["allowed_mentions"],
        previous_allowed_mentions=discord.AllowedMentions.all(),
    ) as params:
        data = params.payload
        assert data["flags"] & 32768
        assert data["allowed_mentions"] == {"parse": [], "users": [123]}
        panel, = data["components"]
        assert panel["type"] == 17
        assert panel["accent_color"] == (0x9786FA if solo else 0xF3AD50)
        body, row = panel["components"]
        if thumbnail:
            assert body["type"] == 9
            assert body["accessory"]["media"]["url"] == thumbnail
            body, = body["components"]
        assert body["type"] == 10
        title, description = (
            (t("invitation.single_person_waiting_title"), t("invitation.single_person_waiting_response", mention="<@123>"))
            if solo else (t("invitation.illegal_team_title"), t("invitation.illegal_team_response", mention="<@123>"))
        )
        assert body["content"] == f"### {title}\n{description}"
        button, = row["components"]
        assert button["label"] == t("invitation.default_create_room_button")
        assert button["style"] == discord.ButtonStyle.link.value
        assert button["url"] == "https://discord.com/channels/789/321"


def test_messages_outside_voice_use_contextual_room_prompt(monkeypatch):
    async def scenario():
        cog = _cog(monkeypatch)
        thumbnail = "https://media.discordapp.net/stickers/456.gif"
        sticker = SimpleNamespace(available=True, name="test", url=thumbnail)
        monkeypatch.setattr(teamup_art, "_archived_names", lambda: {"test"})
        for content in ("一等全世界", "1q4", "hks-q4", "HKS-q4", "缺1", "等2", "缺1 @everyone <@999>"):
            message = FakeMessage(content)
            message.author.guild = SimpleNamespace(stickers=[sticker])
            await cog.on_message(message)
            reply, = message.replies
            _check_prompt(reply, solo=content in ("一等全世界", "1q4"), thumbnail=thumbnail)

        for content in ("稍微一等", "1等", "一q", "abc-q4"):
            message = FakeMessage(content)
            await cog.on_message(message)
            assert message.replies == []

    asyncio.run(scenario())


def test_slash_outside_voice_uses_regular_card_without_art(monkeypatch):
    async def scenario():
        cog = _cog(monkeypatch)
        message = FakeMessage("缺1")
        interaction = SimpleNamespace(
            user=message.author, guild=message.guild, channel=message.channel,
            response=AsyncMock(), followup=AsyncMock(),
        )
        await CreateInvitationCog.invitation.callback(cog, interaction, title="缺1 @everyone <@222>")
        interaction.response.defer.assert_awaited_once()
        interaction.followup.send.assert_awaited_once()
        _check_prompt(interaction.followup.send.await_args.kwargs, solo=False, thumbnail=None)

    asyncio.run(scenario())


def test_publication_failure_never_attaches_a_room_prompt_or_exposes_exception(monkeypatch):
    async def scenario():
        cog = _cog(monkeypatch)
        cog.lifecycle = SimpleNamespace(publish=AsyncMock(side_effect=RuntimeError("internal detail")))
        message = FakeMessage("缺1")
        message.author.voice = SimpleNamespace(channel=SimpleNamespace(
            id=1, guild=message.guild, permissions_for=lambda _: SimpleNamespace(view_channel=True), overwrites={},
        ))
        await cog.on_message(message)
        reply, = message.replies
        assert reply["content"] == cog.failed_invite_responses
        assert "view" not in reply
        assert reply["allowed_mentions"].to_dict() == {"parse": []}

    asyncio.run(scenario())
