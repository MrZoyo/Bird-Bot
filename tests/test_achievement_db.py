import asyncio
from types import SimpleNamespace

from bot.cogs.achievement import AchievementCog
from bot.utils.achievement_db import AchievementDatabaseManager
from bot.utils.shop_db import ShopDatabaseManager


def test_achievement_counts_leaderboards_and_shop_interop(tmp_path):
    async def scenario():
        db_path = str(tmp_path / "achievement.db")
        achievements = AchievementDatabaseManager(db_path)
        shop = ShopDatabaseManager(db_path)
        await achievements.initialize_database()
        await shop.initialize_database()
        try:
            assert await achievements.update_achievement_count(10, "message", 3) is True
            assert await achievements.update_achievement_count(20, "message", 5) is True
            assert (await achievements.get_user_achievements(10))["message_count"] == 3
            assert await achievements.get_leaderboard("message") == [(20, 5), (10, 3)]
            assert await achievements.get_user_rank(10, "message") == (2, 2)

            assert await achievements.update_monthly_achievement_count(
                user_id=10,
                achievement_type="reaction",
                amount=7,
                year=2026,
                month=4,
            ) is True
            monthly = await achievements.get_monthly_achievements(10, 2026, 4)
            assert monthly["reaction_count"] == 7
            assert await achievements.get_monthly_leaderboard(2026, 4, "reaction") == [(10, 7)]

            checkin = await shop.record_checkin(10)
            assert checkin["already_checked_in"] is False

            user_data = await achievements.get_user_achievements(10)
            assert user_data["checkin_sum"] == 1
            assert user_data["checkin_combo"] == 1
            assert await achievements.get_checkin_leaderboard("checkin_sum") == [(10, 1)]
        finally:
            await achievements.close()
            await shop.close()

    asyncio.run(scenario())


def test_guild_events_and_voice_sessions_survive_ready(tmp_path):
    async def scenario():
        cog = object.__new__(AchievementCog)
        cog._voice_lock = asyncio.Lock()
        cog.db = AchievementDatabaseManager(str(tmp_path / "events.db"))
        cog.main_config = {"guild_id": 1}
        guild = SimpleNamespace(id=1, unavailable=False, stage_channels=[], get_member=lambda uid: None)
        cog.bot = SimpleNamespace(is_ready=lambda: True, get_guild=lambda uid: guild if uid == guild.id else None)
        user = SimpleNamespace(id=10, bot=False, guild=guild)
        channel = SimpleNamespace(id=100, voice_states={10: object(), 20: object()}, members=[])
        guild.voice_channels = [channel]
        await cog.db.initialize_database()
        try:
            for origin in (None, SimpleNamespace(id=2), guild):
                message = SimpleNamespace(guild=origin, author=user)
                await cog.on_message(message)
                await cog.on_raw_reaction_add(SimpleNamespace(guild_id=origin.id if origin else None, member=user))
            await cog.on_raw_reaction_add(SimpleNamespace(guild_id=1, member=SimpleNamespace(bot=True)))
            guild.get_member = {user.id: user}.get
            for uid in (user.id, 99):
                await cog.on_raw_reaction_add(SimpleNamespace(guild_id=1, member=None, user_id=uid))
            assert await cog.db.get_leaderboard("message") == [(10, 1)]
            assert await cog.db.get_leaderboard("reaction") == [(10, 2)]

            joined, left = SimpleNamespace(channel=channel), SimpleNamespace(channel=None)
            foreign = SimpleNamespace(id=30, bot=False, guild=SimpleNamespace(id=2))
            await cog.on_voice_state_update(foreign, left, joined)
            assert not await cog.db.get_active_voice_sessions(30)
            await cog.on_voice_state_update(user, left, joined)
            start = await cog.db.get_active_voice_sessions(10)
            await cog.on_voice_state_update(user, joined, joined)
            await cog.on_ready()
            assert start and await cog.db.get_active_voice_sessions(10) == start
            assert (await cog.db.get_active_voice_sessions(20))[0][0] == 100
            moved = SimpleNamespace(channel=SimpleNamespace(id=102))
            await asyncio.gather(cog.on_voice_state_update(user, joined, moved),
                                 cog.on_voice_state_update(user, moved, left))
            assert not await cog.db.get_active_voice_sessions(10)
            guild.unavailable = True
            guild.voice_channels.clear()
            await cog.on_ready()
            assert await cog.db.get_active_voice_sessions(20)
            guild.unavailable = False
            guild.voice_channels.append(SimpleNamespace(id=101, voice_states={30: object()}))
            await cog.on_guild_available(guild)
            assert not await cog.db.get_active_voice_sessions(20)
            assert (await cog.db.get_active_voice_sessions(30))[0][0] == 101
        finally:
            await cog.db.close()

    asyncio.run(scenario())
