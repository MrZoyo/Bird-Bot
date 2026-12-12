import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from bot.cogs.achievement import AchievementCog, views as achievement_views
from bot.cogs.achievement.views import (
    AchievementRefreshView,
    ConfirmationView,
    RankView,
    resolve_achievement_avatar_url,
)


ACHIEVEMENT_TEXT = {
    "achievements.achievements_page_title": "Achievements: {user_name}",
    "achievements.achievements_page_description": (
        "{user_mention} completed {completed_achievements}/{total_achievements}"
    ),
    "achievements.achievements_finish_emoji": "✅",
    "achievements.rank.all_button_label": "All",
    "achievements.achievements_ranking_title": "Rankings",
    "achievements.rank.embed_title_single": "Rank: {type_name}",
    "achievements.rank.embed_title_date_format": "{title} ({year}-{month})",
    "achievements.rank.no_data_message": "No data",
    "achievements.rank.rank_prefix": "#{rank}",
    "achievements.rank.pagination_field_name": "{start}-{end}",
}


class FakeResponse:
    def __init__(self, events):
        self.events = events
        self.deferred = []
        self.edits = []

    async def defer(self, *, ephemeral=False, **kwargs):
        self.events.append(("defer", ephemeral))
        self.deferred.append({"ephemeral": ephemeral, **kwargs})

    async def edit_message(self, *, content=None, view=None, **kwargs):
        self.events.append(("response_edit", content, type(view).__name__ if view else None))
        self.edits.append({
            "content": content,
            "view": view,
            **kwargs,
        })


class FakeInteraction:
    def __init__(self, *, user=None, data=None, events):
        self.user = user or SimpleNamespace(id=1)
        self.data = data or {}
        self.response = FakeResponse(events)
        self.events = events
        self.original_edits = []

    async def edit_original_response(self, *, content=None, embed=None, view=None, **kwargs):
        self.events.append(("edit_original", content or (embed.title if embed else None)))
        self.original_edits.append({
            "content": content,
            "embed": embed,
            "view": view,
            **kwargs,
        })


class FakeMessage:
    def __init__(self, events):
        self.events = events
        self.edits = []

    async def edit(self, *, content=None, view=None, **kwargs):
        self.events.append(("message_edit", content, view))
        self.edits.append({"content": content, "view": view, **kwargs})


class FakeAchievementCog:
    def __init__(self, *, hidden_types=None):
        self.hidden_types = hidden_types or set()

    def is_achievement_type_visible(self, achievement_type):
        return achievement_type not in self.hidden_types

    def get_visible_achievement_rankings(self):
        return [
            ranking
            for ranking in [
                {"type": "message", "name": "Messages"},
                {"type": "time_spent", "name": "Voice Time"},
                {"type": "checkin_sum", "name": "Checkins"},
                {"type": "checkin_combo", "name": "Checkin Streak"},
            ]
            if self.is_achievement_type_visible(ranking["type"])
        ]

    def get_visible_achievement_type_names(self):
        return {
            achievement_type: label
            for achievement_type, label in {
                "message": "Messages",
                "time_spent": "Voice Time",
                "checkin_sum": "Checkins",
                "checkin_combo": "Checkin Streak",
            }.items()
            if self.is_achievement_type_visible(achievement_type)
        }


class FakeBot:
    def __init__(self, achievement_cog):
        self.achievement_cog = achievement_cog
        self.users = {
            101: SimpleNamespace(id=101, mention="<@101>"),
            102: SimpleNamespace(id=102, mention="<@102>"),
        }

    def get_cog(self, name):
        if name == "AchievementCog":
            return self.achievement_cog
        return None

    def get_user(self, user_id):
        return self.users.get(user_id)


class FakeAchievementDB:
    def __init__(self, events, *, apply_success=True):
        self.events = events
        self.apply_success = apply_success
        self.applied = []
        self.logged = []

    async def apply_manual_changes(self, member_id, changes, operation):
        self.events.append(("db_apply", member_id, changes, operation))
        self.applied.append((member_id, changes, operation))
        return self.apply_success

    async def log_manual_operation(self, operator_id, member_id, operation, changes):
        self.events.append(("db_log", operator_id, member_id, operation, changes))
        self.logged.append((operator_id, member_id, operation, changes))


def _install_achievement_config(monkeypatch):
    def translate(key, **kwargs):
        text = ACHIEVEMENT_TEXT[key]
        return text.format(**kwargs) if kwargs else text

    monkeypatch.setattr(achievement_views, "t", translate)
    monkeypatch.setattr(
        achievement_views,
        "rank_type_button_labels",
        lambda: {
            "message": "Messages",
            "time_spent": "Time",
        },
    )
    monkeypatch.setattr(
        achievement_views.config,
        "get_config",
        lambda name=None: {
            "achievements_ranking_emoji": ["1.", "2.", "3."],
        },
    )


def test_confirmation_button_applies_changes_logs_then_edits_original(monkeypatch):
    async def scenario():
        _install_achievement_config(monkeypatch)
        events = []
        db = FakeAchievementDB(events)
        bot = FakeBot(FakeAchievementCog())
        view = ConfirmationView(
            bot,
            member_id=555,
            reactions=2,
            messages=3,
            time_spent=120,
            operation="increase",
            db_manager=db,
        )
        interaction = FakeInteraction(user=SimpleNamespace(id=999), events=events)

        await view.children[0].callback(interaction)

        event_names = [event[0] for event in events]
        assert event_names == [
            "response_edit",
            "db_apply",
            "db_log",
            "edit_original",
        ]
        expected_changes = {
            "message_count": 3,
            "reaction_count": 2,
            "time_spent": 120,
        }
        assert db.applied == [(555, expected_changes, "increase")]
        assert db.logged == [(999, 555, "increase", expected_changes)]
        assert interaction.original_edits[0]["content"] == "**Operation increase complete!**"

    asyncio.run(scenario())


def test_achievement_page_uses_components_v2_native_separators(monkeypatch):
    async def scenario():
        _install_achievement_config(monkeypatch)

        class PageAchievementCog:
            def get_visible_achievements(self):
                return [
                    {
                        "name": "Reaction starter",
                        "description": "Add reactions",
                        "threshold": 10,
                        "type": "reaction",
                    },
                    {
                        "name": "Reaction expert",
                        "description": "Add more reactions",
                        "threshold": 100,
                        "type": "reaction",
                    },
                    {
                        "name": "Message starter",
                        "description": "Send messages",
                        "threshold": 20,
                        "type": "message",
                    },
                ]

            def get_achievement_count_value(self, user_achievements, achievement_type):
                return user_achievements[achievement_type]

        class PageBot:
            user = SimpleNamespace(
                avatar=SimpleNamespace(url="https://example.com/bot-avatar.png"),
            )

            def get_cog(self, name):
                return PageAchievementCog() if name == "AchievementCog" else None

            async def fetch_user(self, user_id):
                return SimpleNamespace(
                    id=user_id,
                    name="Tester",
                    mention=f"<@{user_id}>",
                    avatar=SimpleNamespace(url="https://example.com/user-avatar.png"),
                    default_avatar=SimpleNamespace(
                        url="https://example.com/user-default-avatar.png"
                    ),
                    display_avatar=SimpleNamespace(url="https://example.com/avatar.png"),
                )

        class PageDB:
            async def get_user_achievements(self, user_id):
                return {"reaction": 10, "message": 5}

        view = AchievementRefreshView(PageBot(), 123, PageDB())
        await view.format_page()

        payload = view.to_components()
        assert len(payload) == 1
        container = payload[0]
        assert container["type"] == 17
        assert container["accent_color"] == discord.Color.blue().value

        components = container["components"]
        assert [component["type"] for component in components] == [9, 14, 10, 14, 10]
        assert all(
            component["divider"] is True
            for component in components
            if component["type"] == 14
        )
        assert "Achievements: Tester" in components[0]["components"][0]["content"]
        assert components[0]["accessory"]["media"]["url"] == (
            "https://example.com/user-avatar.png"
        )
        assert "✅ **Reaction starter**" in components[2]["content"]
        assert "Message starter" in components[4]["content"]

    asyncio.run(scenario())


def test_achievement_avatar_fallback_order():
    user = SimpleNamespace(
        avatar=SimpleNamespace(url="user-avatar"),
        default_avatar=SimpleNamespace(url="user-default-avatar"),
    )
    bot_user = SimpleNamespace(
        avatar=SimpleNamespace(url="bot-avatar"),
    )

    assert resolve_achievement_avatar_url(user, bot_user) == "user-avatar"

    user.avatar = None
    assert resolve_achievement_avatar_url(user, bot_user) == "bot-avatar"

    bot_user.avatar = None
    assert resolve_achievement_avatar_url(user, bot_user) == "user-default-avatar"


def test_confirmation_timeout_edits_message_when_present(monkeypatch):
    async def scenario():
        _install_achievement_config(monkeypatch)
        events = []
        view = ConfirmationView(
            FakeBot(FakeAchievementCog()),
            member_id=555,
            reactions=1,
            messages=0,
            time_spent=0,
            operation="increase",
            db_manager=FakeAchievementDB(events),
        )
        view.message = FakeMessage(events)

        await view.on_timeout()

        assert events == [
            ("message_edit", "**Timeout: No longer accepting interactions.**", view),
        ]
        assert all(child.disabled for child in view.children)

    asyncio.run(scenario())


def test_rank_is_the_only_ranking_command_and_keeps_monthly_all_button(monkeypatch):
    async def scenario():
        _install_achievement_config(monkeypatch)
        cog = AchievementCog.__new__(AchievementCog)
        commands = {cmd.name: cmd for cmd in cog.get_app_commands()}
        assert "achievement_ranking" not in commands
        assert [(p.name, p.required) for p in commands["rank"].parameters] == [("date", False)]

        cog.hidden_achievement_types = set()
        cog.achievement_config = {"achievements_ranking": [{"type": "time_spent", "name": "Voice Time"}]}
        cog.bot = FakeBot(cog)
        cog.bot.user = SimpleNamespace(avatar=None)
        fetch = AsyncMock(return_value={"time_spent": [(101, 900)]})
        cog.db = SimpleNamespace(get_all_monthly_leaderboards=fetch)
        interaction = FakeInteraction(events=[])
        interaction.followup = SimpleNamespace(send=AsyncMock())
        await commands["rank"].callback(cog, interaction, date="2026-04")
        fetch.assert_awaited_once_with("2026", "04", ["time_spent"], 40)

        view = interaction.followup.send.await_args.kwargs["view"]
        click = FakeInteraction(events=[])
        await view.all_button.callback(click)
        embed = click.original_edits[0]["embed"]
        assert embed.title == "Rankings (2026-04)"
        assert "<@101> - 15" in embed.fields[0].value

    asyncio.run(scenario())


def test_rank_type_button_keeps_underscored_time_spent_type(monkeypatch):
    async def scenario():
        _install_achievement_config(monkeypatch)
        events = []
        bot = FakeBot(FakeAchievementCog())
        view = RankView(
            bot,
            all_rankings={
                "message": [(101, 12)],
                "time_spent": [(101, 900), (102, 120)],
            },
        )
        interaction = FakeInteraction(
            data={"custom_id": "type_time_spent"},
            events=events,
        )

        await view.type_button_callback(interaction)

        assert events == [
            ("defer", False),
            ("edit_original", "Rank: Voice Time"),
        ]
        embed = interaction.original_edits[0]["embed"]
        assert embed.title == "Rank: Voice Time"
        assert embed.fields[0].name == "1-2"
        assert "<@101> - 15" in embed.fields[0].value
        assert "<@102> - 2" in embed.fields[0].value

    asyncio.run(scenario())


def test_rank_view_hides_shop_types_when_shop_feature_is_disabled(monkeypatch):
    _install_achievement_config(monkeypatch)
    bot = FakeBot(FakeAchievementCog(
        hidden_types={"checkin_sum", "checkin_combo"},
    ))

    view = RankView(bot, all_rankings={})

    assert [button.custom_id for button in view.type_buttons] == [
        "type_message",
        "type_time_spent",
    ]
    assert [str(button.emoji) for button in view.type_buttons] == ["🟡", "🔵"]
