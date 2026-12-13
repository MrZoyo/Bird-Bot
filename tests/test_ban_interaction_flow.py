import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace

import discord
import pytest

from bot.cogs.ban import cog as ban_cog, spam
from bot.cogs.ban.cog import BanCog


BAN_TEXT = {
    "ban.no_permission": "no permission",
    "ban.invalid_duration": "invalid duration",
    "ban.duration_too_short": "duration too short",
    "ban.invalid_delete_days": "invalid delete days",
    "ban.user_already_tempbanned": "already tempbanned {user}",
    "ban.tempban_success": "tempbanned {user} for {duration}",
    "ban.ban_failed_permissions": "ban forbidden",
    "ban.ban_failed_error": "ban http error",
    "ban.spam_defense_reason": "automatic spam defense in {channel}",
}


class FakeResponse:
    def __init__(self, events):
        self.events = events

    async def send_message(self, content=None, *, ephemeral=False, **kwargs):
        self.events.append(("response", content))


class FakeInteraction:
    def __init__(self, *, user, guild, events):
        self.user = user
        self.guild = guild
        self.response = FakeResponse(events)


@dataclass
class FakeUser:
    id: int
    display_name: str
    name: str
    mention: str
    roles: list = field(default_factory=list)
    guild_permissions: object = field(default_factory=lambda: SimpleNamespace(administrator=False))
    bot: bool = False


class FakeChannel:
    def __init__(self, channel_id, *, senders=None, name="general"):
        self.id = channel_id
        self.name = name
        self.mention = f"<#{channel_id}>"
        self.senders = set(senders or [])

    def permissions_for(self, member):
        return SimpleNamespace(send_messages=member.id in self.senders)


class FakeGuild:
    def __init__(
        self,
        guild_id,
        events,
        *,
        ban_exception=None,
        owner_id=1,
        channels=None,
    ):
        self.id = guild_id
        self.name = "Test Guild"
        self.events = events
        self.ban_exception = ban_exception
        self.owner_id = owner_id
        self.channels = {channel.id: channel for channel in channels or []}

    def get_channel(self, channel_id):
        return self.channels.get(channel_id)

    async def ban(self, user, *, reason, **delete_window):
        self.events.append(("guild_ban", user.id, reason, delete_window))
        if self.ban_exception:
            raise self.ban_exception

    async def unban(self, user, *, reason):
        self.events.append(("guild_unban", user.id))


class FakeBanDB:
    def __init__(self, events, *, existing_tempban=None, add_exception=None):
        self.events = events
        self.existing_tempban = existing_tempban
        self.add_exception = add_exception

    async def get_user_tempban(self, user_id, guild_id):
        self.events.append(("db_get_tempban", user_id, guild_id))
        return self.existing_tempban

    async def add_tempban(self, user_id, guild_id, banned_by, reason, unban_at, delete_message_days):
        self.events.append(("db_add_tempban", user_id, guild_id, banned_by, reason, delete_message_days))
        if self.add_exception:
            raise self.add_exception
        return 77


@pytest.fixture(autouse=True)
def _install_translations(monkeypatch):
    monkeypatch.setattr(ban_cog, "t", lambda key, **kwargs: BAN_TEXT[key])
    monkeypatch.setattr(spam, "t", ban_cog.t)


def _install_spam_config(monkeypatch, *, admin_channel_id=None):
    monkeypatch.setattr(
        ban_cog.config,
        "get_config",
        lambda name="main": {"guild_id": 1, "admin_channel_id": admin_channel_id},
    )


def _build_cog(events, db, *, allowed=True, spam_defense=None):
    cog = object.__new__(BanCog)
    cog.db = db
    bot_user = FakeUser(999, "Bot", "bot", "<@999>", bot=True)
    cog.bot = SimpleNamespace(user=bot_user, get_channel=lambda channel_id: None)
    cog.actions = ban_cog.Moderation(cog.bot, db, {
        "admin_users": [10] if allowed else [],
        "spam_defense": spam_defense or {},
    })
    cog.spam = spam.SpamDefense(cog.actions)

    async def send_tempban_dm(user, guild, reason, duration, unban_time):
        events.append(("dm", user.id, reason, duration))

    def schedule(guild, user, unban_time, tempban_id):
        events.append(("schedule", guild.id, user.id, tempban_id))

    async def send_ban_notification(user, reason, duration=None, unban_time=None):
        events.append(("notify", user.id, reason, duration))

    cog.actions.send_tempban_dm = send_tempban_dm
    cog.actions.unbans.schedule = schedule
    cog.actions.send_ban_notification = send_ban_notification
    return cog


@dataclass
class FakeMessage:
    author: FakeUser
    guild: FakeGuild | None
    channel: FakeChannel
    content: str
    mention_everyone: bool = True
    webhook_id: int | None = None


async def _run_tempban(
    *, allowed=True, existing_tempban=None, ban_exception=None,
    duration="1h", reason="rule", delete_message_days=1,
):
    events = []
    db = FakeBanDB(events, existing_tempban=existing_tempban)
    cog = _build_cog(events, db, allowed=allowed)
    moderator = FakeUser(10, "Mod", "mod", "<@10>")
    target = FakeUser(20, "Target", "target", "<@20>")
    guild = FakeGuild(1, events, ban_exception=ban_exception)
    interaction = FakeInteraction(user=moderator, guild=guild, events=events)
    await BanCog.tempban_command.callback(
        cog, interaction, target, duration, reason, delete_message_days,
    )
    return events


def test_tempban_rejects_without_permission():
    assert asyncio.run(_run_tempban(allowed=False)) == [
        ("response", "no permission"),
    ]


def test_tempban_rejects_invalid_duration_before_db_lookup():
    assert asyncio.run(_run_tempban(duration="forever")) == [
        ("response", "invalid duration"),
    ]


def test_tempban_rejects_existing_active_tempban():
    assert asyncio.run(_run_tempban(existing_tempban=(77, 20, 1))) == [
        ("db_get_tempban", 20, 1),
        ("response", "already tempbanned <@20>"),
    ]


def test_tempban_success_dms_before_ban_then_records_and_notifies():
    events = asyncio.run(_run_tempban(duration="2h", reason="spam", delete_message_days=3))
    assert events == [
        ("db_get_tempban", 20, 1),
        ("dm", 20, "spam", "2h"),
        ("guild_ban", 20, "Temporary ban: spam (Duration: 2h)", {"delete_message_days": 3}),
        ("db_add_tempban", 20, 1, 10, "spam", 3),
        ("schedule", 1, 20, 77),
        ("response", "tempbanned <@20> for 2h"),
        ("notify", 20, "spam", "2h"),
    ]


def test_tempban_reports_forbidden_after_dm():
    forbidden = discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "no")
    events = asyncio.run(_run_tempban(ban_exception=forbidden))
    assert [event[0] for event in events] == [
        "db_get_tempban", "dm", "guild_ban", "response",
    ]
    assert events[-1] == ("response", "ban forbidden")


@pytest.mark.parametrize(
    ("delete_settings", "seconds", "recorded_days"),
    [
        ({"delete_message_seconds": 3600}, 3600, 0),
        ({"delete_message_days": 2}, 2 * 86400, 2),
    ],
    ids=["seconds", "legacy-days"],
)
def test_spam_defense_tempbans_then_records_schedules_and_notifies(
    monkeypatch, delete_settings, seconds, recorded_days,
):
    _install_spam_config(monkeypatch, admin_channel_id=100)
    events = []
    cog = _build_cog(
        events,
        FakeBanDB(events),
        spam_defense={"enabled": True, "tempban_duration": "1m", **delete_settings},
    )
    guild = FakeGuild(1, events, owner_id=10, channels=[FakeChannel(100)])
    user = FakeUser(20, "Spammer", "spammer", "<@20>")
    message = FakeMessage(user, guild, FakeChannel(200), "spam @everyone")

    asyncio.run(BanCog.on_message(cog, message))

    reason = "automatic spam defense in <#200>"
    assert events == [
        ("db_get_tempban", 20, 1),
        ("dm", 20, reason, "1m"),
        (
            "guild_ban",
            20,
            f"Automatic @everyone spam defense: {reason} (Duration: 1m)",
            {"delete_message_seconds": seconds},
        ),
        ("db_add_tempban", 20, 1, 999, reason, recorded_days),
        ("schedule", 1, 20, 77),
        ("notify", 20, reason, "1m"),
    ]


def test_spam_defense_rejects_invalid_delete_message_seconds(monkeypatch):
    _install_spam_config(monkeypatch)
    events = []
    cog = _build_cog(
        events,
        FakeBanDB(events),
        spam_defense={"enabled": True, "tempban_duration": "1m", "delete_message_seconds": 604801},
    )
    user = FakeUser(20, "Spammer", "spammer", "<@20>")
    message = FakeMessage(user, FakeGuild(1, events), FakeChannel(200), "spam @everyone")

    asyncio.run(BanCog.on_message(cog, message))

    assert events == []


def test_spam_defense_ignores_non_pinging_everyone_text(monkeypatch):
    async def scenario():
        _install_spam_config(monkeypatch)
        events = []
        db = FakeBanDB(events)
        cog = _build_cog(
            events,
            db,
            spam_defense={"enabled": True, "tempban_duration": "1m"},
        )
        guild = FakeGuild(1, events)
        user = FakeUser(20, "User", "user", "<@20>")
        channel = FakeChannel(200)

        await BanCog.on_message(
            cog,
            FakeMessage(user, guild, channel, "plain @everyone text", mention_everyone=False),
        )
        await BanCog.on_message(
            cog,
            FakeMessage(user, guild, channel, "actual @here ping", mention_everyone=True),
        )

        assert events == []

    asyncio.run(scenario())


def test_spam_defense_exempts_all_admin_paths(monkeypatch):
    async def scenario():
        _install_spam_config(monkeypatch, admin_channel_id=100)
        events = []
        db = FakeBanDB(events)
        cog = _build_cog(
            events,
            db,
            spam_defense={"enabled": True, "tempban_duration": "1m"},
        )
        cog.actions.settings["admin_roles"] = [500]
        cog.actions.settings["admin_users"] = [30]
        admin_channel = FakeChannel(100, senders={40})
        source_channel = FakeChannel(200)
        guild = FakeGuild(1, events, owner_id=10, channels=[admin_channel])
        users = [
            FakeUser(10, "Owner", "owner", "<@10>"),
            FakeUser(
                20,
                "Discord Admin",
                "discord-admin",
                "<@20>",
                guild_permissions=SimpleNamespace(administrator=True),
            ),
            FakeUser(30, "Configured User", "configured-user", "<@30>"),
            FakeUser(
                31,
                "Configured Role",
                "configured-role",
                "<@31>",
                roles=[SimpleNamespace(id=500)],
            ),
            FakeUser(40, "Channel Admin", "channel-admin", "<@40>"),
        ]

        for user in users:
            await BanCog.on_message(
                cog,
                FakeMessage(user, guild, source_channel, "allowed @everyone"),
            )

        guild.channels.clear()
        await BanCog.on_message(cog, FakeMessage(users[-1], guild, source_channel, "allowed @everyone"))
        assert events == []

    asyncio.run(scenario())


def test_spam_defense_forbidden_does_not_record_or_notify(monkeypatch):
    async def scenario():
        _install_spam_config(monkeypatch)
        events = []
        forbidden = discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "no")
        db = FakeBanDB(events)
        cog = _build_cog(
            events,
            db,
            spam_defense={"enabled": True, "tempban_duration": "1m"},
        )
        guild = FakeGuild(1, events, ban_exception=forbidden)
        user = FakeUser(20, "Spammer", "spammer", "<@20>")

        await BanCog.on_message(
            cog,
            FakeMessage(user, guild, FakeChannel(200), "spam @everyone"),
        )

        assert [event[0] for event in events] == [
            "db_get_tempban",
            "dm",
            "guild_ban",
        ]
        assert events[-1][-1] == {"delete_message_seconds": 3600}

    asyncio.run(scenario())


def test_spam_defense_rolls_back_ban_when_db_write_fails(monkeypatch):
    async def scenario():
        _install_spam_config(monkeypatch)
        events = []
        db = FakeBanDB(events, add_exception=RuntimeError("db unavailable"))
        cog = _build_cog(
            events,
            db,
            spam_defense={"enabled": True, "tempban_duration": "1m"},
        )
        guild = FakeGuild(1, events)
        user = FakeUser(20, "Spammer", "spammer", "<@20>")

        await BanCog.on_message(
            cog,
            FakeMessage(user, guild, FakeChannel(200), "spam @everyone"),
        )

        assert [event[0] for event in events] == [
            "db_get_tempban",
            "dm",
            "guild_ban",
            "db_add_tempban",
            "guild_unban",
        ]
        assert events[-1] == ("guild_unban", 20)

    asyncio.run(scenario())
