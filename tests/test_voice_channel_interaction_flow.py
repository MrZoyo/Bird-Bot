import asyncio
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from bot.cogs.voice_channel import VoiceStateCog, views as voice_views
from bot.cogs.voice_channel.views import RoomControlPanelView


VOICE_TEXT = {
    "voicechannel.control_panel.title": "Room Control",
    "voicechannel.control_panel.footer": "Use buttons",
    "voicechannel.control_panel.description_template": (
        "owner={owner_mention}; soundboard={soundboard_status}"
    ),
    "voicechannel.control_panel.buttons.unlock_label": "Unlock",
    "voicechannel.control_panel.buttons.lock_label": "Lock",
    "voicechannel.control_panel.buttons.full_label": "Full",
    "voicechannel.control_panel.buttons.soundboard_label": "Soundboard",
    "voicechannel.control_panel.messages.unlock_success": "unlocked",
    "voicechannel.control_panel.messages.lock_success": "locked",
    "voicechannel.control_panel.messages.soundboard_enabled": "soundboard enabled",
    "voicechannel.control_panel.messages.soundboard_disabled": "soundboard disabled",
    "voicechannel.control_panel.messages.not_in_voice": "not in voice",
    "voicechannel.control_panel.messages.not_room_owner": "not owner",
    "voicechannel.control_panel.messages.permission_error": "permission error",
    "voicechannel.control_panel.messages.channel_not_found": "voice not found",
    "voicechannel.control_panel.messages.http_error": "http error",
    "voicechannel.control_panel.messages.unknown_error": "unknown error",
}


class FakeResponse:
    def __init__(self, events):
        self.events = events

    async def defer(self, *, ephemeral=False, **kwargs):
        self.events.append(("defer", ephemeral))


class FakeFollowup:
    def __init__(self, events):
        self.events = events
        self.messages = []

    async def send(self, content=None, *, ephemeral=False, **kwargs):
        self.events.append(("followup", content))
        self.messages.append({
            "content": content,
            "ephemeral": ephemeral,
            **kwargs,
        })


class FakePanelMessage:
    def __init__(self, events):
        self.events = events
        self.edits = []

    async def edit(self, *, embed=None, view=None, **kwargs):
        self.events.append(("panel_edit", embed.title if embed else None))
        self.edits.append({
            "embed": embed,
            "view": view,
            **kwargs,
        })


class FakeInteraction:
    def __init__(self, *, user, message, events):
        self.user = user
        self.message = message
        self.response = FakeResponse(events)
        self.followup = FakeFollowup(events)


@dataclass
class FakeUser:
    id: int = 123
    display_name: str = "Zoyo"
    name: str = "zoyo_raw"
    mention: str = "<@123>"
    voice: object | None = None


class FakeOverwrite:
    def __init__(self):
        self.values = {}

    def update(self, **kwargs):
        self.values.update(kwargs)


class FakeVoiceChannel:
    def __init__(self, channel_id, events):
        self.id = channel_id
        self.name = "Alpha Room"
        self.events = events
        self.guild = SimpleNamespace(default_role=SimpleNamespace(id=1, name="@everyone"))
        self.permission_calls = []
        self._overwrite = FakeOverwrite()

    def overwrites_for(self, target):
        self.events.append(("overwrites_for", target.id))
        return self._overwrite

    async def set_permissions(self, target, **kwargs):
        self.events.append(("set_permissions", target.id, kwargs))
        self.permission_calls.append({
            "target": target,
            **kwargs,
        })


class FakeVoiceDB:
    def __init__(self, events):
        self.events = events
        self.room_type_updates = []
        self.soundboard_updates = []

    async def set_room_type(self, channel_id, room_type):
        self.events.append(("db_set_room_type", channel_id, room_type))
        self.room_type_updates.append((channel_id, room_type))

    async def set_soundboard(self, channel_id, enabled):
        self.events.append(("db_set_soundboard", channel_id, enabled))
        self.soundboard_updates.append((channel_id, enabled))


def _install_translations(monkeypatch):
    monkeypatch.setattr(voice_views, "t", lambda key: VOICE_TEXT[key])
    monkeypatch.setattr(
        voice_views.config,
        "get_config",
        lambda name=None: {
            "control_panel": {
                "colors": {
                    "public": 0x00AA00,
                    "private": 0xAA0000,
                },
            },
        },
    )


def _voice_state(channel_id):
    return SimpleNamespace(channel=SimpleNamespace(id=channel_id))


def _build_view(monkeypatch, events, *, soundboard_enabled=True, room_type="public"):
    _install_translations(monkeypatch)
    voice_channel = FakeVoiceChannel(222, events)
    creator = FakeUser(123, "Creator", "creator", "<@123>", voice=_voice_state(222))
    db = FakeVoiceDB(events)
    bot = SimpleNamespace(
        user=SimpleNamespace(avatar=None),
        get_channel=lambda channel_id: voice_channel if channel_id == voice_channel.id else None,
    )
    view = RoomControlPanelView(
        bot,
        voice_channel,
        creator,
        db,
        soundboard_enabled=soundboard_enabled,
        room_type=room_type,
    )
    return view, bot, voice_channel, creator, db


@pytest.mark.parametrize("initial, action, expected, connect, color, feedback", [
    ("public", "lock_callback", "private", False, 0xAA0000, "locked"),
    ("private", "unlock_callback", "public", True, 0x00AA00, "unlocked"),
])
def test_room_access_updates_permissions_db_and_panel(monkeypatch, initial, action, expected, connect, color, feedback):
    async def scenario():
        events = []
        view, _, voice_channel, creator, db = _build_view(
            monkeypatch, events, room_type=initial, soundboard_enabled=False,
        )
        voice_channel._overwrite.update(use_soundboard=False, view_channel=True)
        panel_message = FakePanelMessage(events)
        interaction = FakeInteraction(user=creator, message=panel_message, events=events)

        await getattr(view, action)(interaction)

        assert [event[0] for event in events] == [
            "defer", "overwrites_for", "set_permissions", "db_set_room_type", "panel_edit", "followup",
        ]
        assert voice_channel.permission_calls[0]["overwrite"].values == {
            "use_soundboard": False, "view_channel": True, "connect": connect,
        }
        assert db.room_type_updates == [(222, expected)]
        assert view.room_type == expected
        assert panel_message.edits[0]["embed"].color.value == color
        assert interaction.followup.messages == [{"content": feedback, "ephemeral": True}]

    asyncio.run(scenario())


def test_lock_button_rejects_user_outside_managed_voice_channel(monkeypatch):
    async def scenario():
        events = []
        view, _, voice_channel, _, db = _build_view(monkeypatch, events)
        user = FakeUser(456, "Other", "other", "<@456>", voice=_voice_state(999))
        interaction = FakeInteraction(
            user=user,
            message=FakePanelMessage(events),
            events=events,
        )

        await view.lock_callback(interaction)

        assert events == [
            ("defer", True),
            ("followup", "not in voice"),
        ]
        assert voice_channel.permission_calls == []
        assert db.room_type_updates == []

    asyncio.run(scenario())


def test_soundboard_button_toggles_permissions_db_and_embed_for_owner(monkeypatch):
    async def scenario():
        events = []
        view, _, voice_channel, creator, db = _build_view(
            monkeypatch,
            events,
            soundboard_enabled=True,
        )
        panel_message = FakePanelMessage(events)
        interaction = FakeInteraction(
            user=creator,
            message=panel_message,
            events=events,
        )

        await view.soundboard_callback(interaction)

        event_names = [event[0] for event in events]
        assert event_names == [
            "defer",
            "overwrites_for",
            "set_permissions",
            "db_set_soundboard",
            "panel_edit",
            "followup",
        ]
        assert voice_channel._overwrite.values == {"use_soundboard": False}
        assert voice_channel.permission_calls[0]["overwrite"] is voice_channel._overwrite
        assert db.soundboard_updates == [(222, False)]
        assert view.soundboard_enabled is False
        assert "soundboard=关闭" in panel_message.edits[0]["embed"].description
        assert interaction.followup.messages[0]["content"] == "soundboard disabled"

    asyncio.run(scenario())


def test_soundboard_button_rejects_non_owner_before_channel_lookup(monkeypatch):
    async def scenario():
        events = []
        view, _, voice_channel, _, db = _build_view(monkeypatch, events)
        user = FakeUser(456, "Other", "other", "<@456>", voice=_voice_state(222))
        interaction = FakeInteraction(
            user=user,
            message=FakePanelMessage(events),
            events=events,
        )

        await view.soundboard_callback(interaction)

        assert events == [
            ("defer", True),
            ("followup", "not owner"),
        ]
        assert voice_channel.permission_calls == []
        assert db.soundboard_updates == []

    asyncio.run(scenario())


def test_cleanup_rechecks_occupancy_and_verifies_missing_channels():
    async def scenario():
        room = SimpleNamespace(
            id=1, category=None, voice_states={}, guild=SimpleNamespace(unavailable=False), delete=AsyncMock(),
        )

        async def exists(channel_id):
            room.voice_states[42] = object()
            return True

        cog = object.__new__(VoiceStateCog)
        cog.db = SimpleNamespace(
            exists=exists, fetch_all_channel_ids=AsyncMock(return_value=[1, 2, 3, 4]),
            delete_temp_channel=AsyncMock(),
        )
        cog.bot = SimpleNamespace(
            get_channel=lambda channel_id: room if channel_id == 1 else None,
            fetch_channel=AsyncMock(side_effect=[
                discord.HTTPException(SimpleNamespace(status=503, reason="busy"), "busy"),
                object(),
                discord.NotFound(SimpleNamespace(status=404, reason="gone"), "gone"),
            ]),
        )
        cog.restore_control_panels = AsyncMock()
        await cog.on_ready()
        room.delete.assert_not_awaited()
        cog.db.delete_temp_channel.assert_not_awaited()
        await cog.cleanup_task()
        cog.db.delete_temp_channel.assert_awaited_once_with(4)

        room.voice_states.clear()
        cog.db.exists = AsyncMock(return_value=True)
        await cog.cleanup_channel(room.id)
        room.delete.assert_awaited_once()
        cog.db.delete_temp_channel.assert_awaited_with(room.id)

    asyncio.run(scenario())
