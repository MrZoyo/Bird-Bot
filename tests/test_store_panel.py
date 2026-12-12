import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import discord
import pytest
from ruamel.yaml import YAML

from bot.cogs.privateroom.cog import PrivateRoomCog
from bot.cogs.privateroom.store import BANNER, application_emojis, gradient_settings
from bot.cogs.privateroom.views import PrivateRoomShopView
from bot.utils.i18n import t


COLORS = ('glacier', 'sunset', 'nebula')
ROOM_IDS = ['purchase_privateroom', 'advance_renewal_privateroom', 'restore_privateroom']


def _cog(*, rooms=True, gradient=True):
    conf = {'shop_enabled': rooms}
    if rooms:
        conf.update(points_cost=360, room_duration_days=28, voice_hours_threshold=90, booster_discount_hours=21,
                    max_rooms=40)
    return SimpleNamespace(
        bot=SimpleNamespace(user=SimpleNamespace(avatar=None)),
        conf=conf,
        gradient_config=dict(enabled=gradient, price=600, sponsor_price=500, sponsor_role_id=42, duration_days=31),
        gradient_emojis={key: discord.PartialEmoji(name=key, id=100 + i) for i, key in enumerate(COLORS)},
        gradient=SimpleNamespace(select=AsyncMock()),
        daily_reward=17,
        handle_purchase_request=AsyncMock(),
        handle_advance_renewal_request=AsyncMock(),
        handle_restore_request=AsyncMock(),
    )


def test_combined_store_uses_two_persistent_rows_and_routes_all_six_buttons():
    async def scenario():
        cog = _cog()
        cog.bot.user.avatar = SimpleNamespace(url='https://example.com/avatar.png')
        view = PrivateRoomShopView(cog, available_rooms=8, show_banner=True)
        assert view.is_persistent()
        (panel,) = view.to_components()
        assert panel['type'] == 17
        parts = panel['components']
        assert [p['type'] for p in parts] == [9, 14, 10, 12, 1, 14, 10, 14, 10, 1]
        assert parts[0]['accessory']['media']['url'] == cog.bot.user.avatar.url
        header = parts[0]['components'][0]['content']
        assert header.splitlines() == [
            '## ' + t('privateroom.store.title'), t('privateroom.store.checkin', reward=17),
        ]
        assert parts[2]['content'].splitlines() == [
            '### ' + t('privateroom.store.gradient'),
            t('privateroom.store.terms', price=600, days=31),
            t('privateroom.store.sponsor', discount=100),
            t('privateroom.store.choices'),
        ]
        assert parts[3]['items'][0]['media']['url'] == 'attachment://gradient-roles.png'
        colors = parts[4]['components']
        assert [b['label'] for b in colors] == [t(f'privateroom.gradient.{key}') for key in COLORS]
        assert [int(b['emoji']['id']) for b in colors] == [100, 101, 102]
        assert t('privateroom.store.room') in parts[6]['content']
        assert t('privateroom.store.terms', price=360, days=28) in parts[6]['content']
        assert t('privateroom.store.availability', available=8, total=40) in parts[6]['content']
        assert t('privateroom.store.discount', hours=90) in parts[6]['content']
        assert t('privateroom.store.bonus', hours=21) in parts[6]['content']
        assert parts[8]['content'] == '-# ' + t('privateroom.store.expiration')
        assert [b['emoji']['name'] for b in parts[9]['components']] == ['🛍️', '⏰', '🔄']
        assert [b['style'] for b in parts[9]['components']] == [1, 2, 3]

        buttons = [item for item in view.walk_children() if isinstance(item, discord.ui.Button)]
        assert [b.custom_id for b in buttons] == [f'shop:gradient:{key}' for key in COLORS] + ROOM_IDS
        interaction = object()
        for button in buttons:
            await button.callback(interaction)
        assert cog.gradient.select.await_args_list == [call(interaction, key) for key in COLORS]
        cog.handle_purchase_request.assert_awaited_once_with(interaction)
        cog.handle_advance_renewal_request.assert_awaited_once_with(interaction)
        cog.handle_restore_request.assert_awaited_once_with(interaction)

    asyncio.run(scenario())


@pytest.mark.parametrize(('rooms', 'gradient', 'expected_ids'), [
    (True, False, ROOM_IDS),
    (False, True, [f'shop:gradient:{key}' for key in COLORS]),
    (False, False, []),
])
def test_store_only_renders_enabled_products(rooms, gradient, expected_ids):
    view = PrivateRoomShopView(_cog(rooms=rooms, gradient=gradient), show_banner=True)
    assert [b.custom_id for b in view.walk_children() if isinstance(b, discord.ui.Button)] == expected_ids
    assert any(isinstance(c, discord.ui.MediaGallery) for c in view.walk_children()) == gradient
    if not expected_ids:
        assert t('privateroom.store.closed') in view.to_components()[0]['content']


def test_gradient_store_without_banner_or_emojis_has_clickable_text_labels():
    cog = _cog(rooms=False)
    del cog.gradient_emojis
    cog.gradient_config['sponsor_role_id'] = 0
    cog.daily_reward = None
    view = PrivateRoomShopView(cog)
    parts = view.to_components()[0]['components']
    assert [p['type'] for p in parts] == [10, 14, 10, 1]
    assert parts[0]['content'] == '## ' + t('privateroom.store.title')
    assert len(parts[2]['content'].splitlines()) == 3
    assert all(b['label'] and not b.get('emoji') for b in parts[-1]['components'])


def test_sponsor_savings_follow_configured_prices():
    cog = _cog()
    cog.gradient_config.update(price=750, sponsor_price=525)
    text = PrivateRoomShopView(cog).to_components()[0]['components'][2]['content']
    assert t('privateroom.store.sponsor', discount=225) in text.splitlines()
    cog.gradient_config['sponsor_price'] = 750
    text = PrivateRoomShopView(cog).to_components()[0]['components'][2]['content']
    assert len(text.splitlines()) == 3


def test_full_room_store_keeps_renewal_and_omits_zero_bonus():
    cog = _cog()
    cog.conf['booster_discount_hours'] = 0
    parts = PrivateRoomShopView(cog, available_rooms=0).to_components()[0]['components']
    assert t('privateroom.store.full') in parts[-4]['content']
    assert t('privateroom.store.bonus', hours=0) not in parts[-4]['content']
    assert [b['custom_id'] for b in parts[-1]['components']] == ROOM_IDS


def test_gradient_configuration_defaults_and_invalid_role_guard():
    assert not gradient_settings({}, {})['enabled']
    conf = YAML(typ='rt').load("""
    gradient:
      enabled: true
      role_ids: {glacier: 111, sunset: 222, nebula: 333}
    """)
    role = {'signature': {'helper_role_id': 555}}
    resolved = gradient_settings(conf, role)
    assert resolved['enabled'] and resolved['sponsor_role_id'] == 555
    assert (resolved['price'], resolved['sponsor_price'], resolved['duration_days']) == (600, 500, 31)
    conf['gradient']['sponsor_role_id'] = 444
    assert gradient_settings(conf, role)['sponsor_role_id'] == 444
    conf['gradient']['sponsor_role_id'] = 111
    assert not gradient_settings(conf, role)['enabled']
    conf['gradient']['sponsor_role_id'] = 0
    conf['gradient']['role_ids']['nebula'] = 222
    assert not gradient_settings(conf, role)['enabled']


def test_app_emojis_reused_and_failure_does_not_duplicate_uploads():
    async def scenario():
        existing = discord.PartialEmoji(name='shop_glacier', id=12)
        bot = SimpleNamespace(
            fetch_application_emojis=AsyncMock(return_value=[existing]),
            create_application_emoji=AsyncMock(side_effect=[discord.PartialEmoji(name='shop_sunset', id=13),
                                                           discord.DiscordException()]),
        )
        result = await application_emojis(bot)
        assert result == {'glacier': existing, 'sunset': discord.PartialEmoji(name='shop_sunset', id=13)}
        assert [c.kwargs['name'] for c in bot.create_application_emoji.await_args_list] == ['shop_sunset', 'shop_nebula']
        bot.fetch_application_emojis.side_effect = discord.DiscordException()
        assert await application_emojis(bot) == {}
        assert bot.create_application_emoji.await_count == 2
    asyncio.run(scenario())


def test_banner_sent_and_refreshed_in_place_then_removed_on_disable():
    async def scenario():
        cog = object.__new__(PrivateRoomCog)
        vars(cog).update(vars(_cog()))
        channel = SimpleNamespace(send=AsyncMock())
        edited = []

        async def edit(**kwargs):
            attachments = kwargs['attachments']
            if attachments:
                assert attachments[0].fp.read() == BANNER.read_bytes()
            edited.append(kwargs)

        message = SimpleNamespace(edit=edit)
        await cog._publish_store(channel, 9)
        assert channel.send.await_args.kwargs['file'].filename == BANNER.name
        await cog._publish_store(channel, 8, message)
        assert edited[0]['view'].available_rooms == 8
        assert edited[0]['attachments'][0].filename == BANNER.name
        cog.gradient_config = {'enabled': False}
        await cog._publish_store(channel, 7, message)
        assert edited[1]['attachments'] == []
        assert len([b for b in edited[1]['view'].walk_children() if isinstance(b, discord.ui.Button)]) == 3
    asyncio.run(scenario())


def test_disabled_room_callbacks_and_gradient_only_skip_category_and_counts():
    async def scenario():
        cog = object.__new__(PrivateRoomCog)
        cog.conf = {'shop_enabled': False}
        assert await cog._available_rooms() is None
        for callback in (cog.handle_purchase_request, cog.handle_restore_request, cog.handle_advance_renewal_request):
            interaction = SimpleNamespace(response=AsyncMock(), followup=AsyncMock())
            await callback(interaction)
            interaction.followup.send.assert_awaited_once_with(t('privateroom.store.room_disabled'), ephemeral=True)
    asyncio.run(scenario())
