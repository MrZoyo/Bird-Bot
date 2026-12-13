import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot.cogs.privateroom.cog import PrivateRoomCog
from bot.cogs.privateroom.views import PrivateRoomShopView
from bot.utils.i18n import t


@pytest.mark.parametrize(('configured', 'booster', 'hours', 'bonus', 'cost'), [
    (None, True, 0, 30, 480),
    (30, True, 120, 30, 0),
    (0, True, 0, 0, 600),
    (20, True, 20, 20, 440),
    (None, False, 46.5, 0, 414),
])
def test_booster_bonus_matches_shop_text_and_discount(configured, booster, hours, bonus, cost):
    async def scenario():
        cog = object.__new__(PrivateRoomCog)
        cog.bot = SimpleNamespace(user=SimpleNamespace(avatar=None))
        cog.conf = dict(points_cost=600, voice_hours_threshold=150, room_duration_days=31, max_rooms=40)
        if configured is not None:
            cog.conf['booster_discount_hours'] = configured
        cog.db = SimpleNamespace(get_user_monthly_voice_seconds=AsyncMock(return_value=hours * 3600))
        cog.main_config = {"guild_id": 1}
        cog.role_config = {"signature": {"helper_role_id": 73}}
        guild = SimpleNamespace(id=1, get_role=lambda uid: SimpleNamespace(id=uid), fetch_member=AsyncMock())
        member = SimpleNamespace(id=123, roles=[SimpleNamespace(id=73)] if booster else [])
        result = await cog.calculate_discount(SimpleNamespace(user=member, guild=guild))
        guild.fetch_member.assert_not_awaited()
        assert result[3] == cost
        assert result[5] == bonus
        display_bonus = configured if configured is not None else 30
        expected = t('privateroom.messages.shop_description').format(
            points_cost=600, duration=31, hours_threshold=150, booster_hours=display_bonus,
            available_rooms=40, max_rooms=40,
        )
        panel = PrivateRoomShopView(cog).to_components()
        assert expected in panel[0]['components'][0]['content']

    asyncio.run(scenario())
