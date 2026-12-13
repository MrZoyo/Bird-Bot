import asyncio
import discord
import pytest
from discord.http import handle_message_parameters
from types import SimpleNamespace

from bot.cogs.teamup_display.cog import TeamupDisplayCog
from bot.cogs.teamup_display.rendering import Entry, build_pages, text_length
from bot.utils.db_connect import connect_database
from bot.utils.i18n import t
from bot.utils.invitation_db import InvitationDatabaseManager
from bot.utils.teamup_display_manager import TeamupDisplayManager


async def publish(db, room, *, age_seconds=0, content='缺1', game_type=None):
    row = await db.prepare(user_id=1, channel_id=20, voice_channel_id=room,
                           content=content, game_type=game_type)
    await db.activate(row['id'], row['id'] + 100)
    async with connect_database(db.db_path) as conn:
        await conn.execute("UPDATE teamup_invitations SET created_at=datetime('now', ?) WHERE id=?",
                           (f'-{age_seconds} seconds', row['id']))
        await conn.commit()
    return row


def test_display_expiry_boundary_is_read_only_and_survives_restart(tmp_path):
    async def scenario():
        path = str(tmp_path / 'invites.db')
        db = InvitationDatabaseManager(path)
        await db.initialize()
        fresh = await publish(db, 10, age_seconds=240)
        boundary = await publish(db, 11, age_seconds=300)
        old = await publish(db, 12, age_seconds=8 * 86400)
        ended = await publish(db, 13)
        await db.end(ended['id'])
        pending = await db.prepare(user_id=1, channel_id=20, voice_channel_id=14, content='pending')
        before = [await db.get(r['id']) for r in [fresh, boundary, old, ended, pending]]

        board = TeamupDisplayManager(path)
        await board.init_tables()
        await board.cleanup_expired_invitations()
        assert [r['id'] for r in await board.get_active_invitations()] == [fresh['id']]
        assert [r['id'] for r in await board.get_active_invitations(6)] == [boundary['id'], fresh['id']]
        assert [await db.get(r['id']) for r in [fresh, boundary, old, ended, pending]] == before
        restarted = TeamupDisplayManager(path)
        assert [r['id'] for r in await restarted.get_active_invitations()] == [fresh['id']]
        assert await db.end(old['id'])  # Hidden invitations remain operable.
    asyncio.run(scenario())


def test_same_room_republish_restarts_display_window(tmp_path):
    async def scenario():
        path = str(tmp_path / 'invites.db')
        db = InvitationDatabaseManager(path)
        await db.initialize()
        await publish(db, 10, age_seconds=600)
        board = TeamupDisplayManager(path)
        assert await board.get_active_invitations() == []
        new = await publish(db, 10)
        assert [r['id'] for r in await board.get_active_invitations()] == [new['id']]
    asyncio.run(scenario())


def _verify_pages(pages):
    links = []
    for page in pages:
        with handle_message_parameters(view=page, allowed_mentions=discord.AllowedMentions.none()) as params:
            assert params.payload['flags'] & 32768
            assert params.payload['allowed_mentions'] == {'parse': []}
            def walk(blocks):
                for block in blocks:
                    yield block
                    yield from walk(block.get('components', []))
                    if 'accessory' in block:
                        yield from walk([block['accessory']])
            blocks = list(walk(params.payload['components']))
            assert len(blocks) == page.total_children_count <= 40
            assert sum(text_length(b['content']) for b in blocks if b['type'] == 10) <= 4000
            buttons = [b for b in blocks if b['type'] == 2]
            assert 0 < len(buttons) <= 10
            assert all(b['style'] == 5 for b in buttons)
            links.extend(b['url'] for b in buttons)
    return links


@pytest.mark.parametrize('size,expected', [(1,[1]), (10,[10]), (11,[10,1]), (21,[10,10,1]), (60,[10]*6)])
def test_complete_entries_and_direct_links_across_pages(size, expected):
    entries = [Entry('🎮 游戏', f'第{i}队', f'https://discord.com/channels/30/{i}') for i in range(size)]
    pages = build_pages(entries, color=10039500, thumbnail='https://example.com/image.gif', create_url=None)
    assert _verify_pages(pages) == [e.url for e in entries]
    assert [sum(isinstance(item, discord.ui.Button) for item in page.walk_children())
            for page in pages] == expected
    for i, page in enumerate(pages, 1):
        content = [item.content for item in page.walk_children() if isinstance(item, discord.ui.TextDisplay)]
        assert t('teamup_display.messages.recruiting', count=size) in content[0]
        if len(pages)>1:
            assert f'{i}/{len(pages)}' in content[0]
        assert content[1] == t('teamup_display.messages.game_heading', game='🎮 游戏', count=size)


def test_many_categories_and_long_unicode_split_early_without_dropping_teams():
    for games, body in [(10, '招募'), (1, '😀' * 255)]:
        entries = [Entry(f'游戏{i*games//10}', f'{i} {body}', f'https://discord.com/channels/30/{i}')
                   for i in range(10)]
        pages = build_pages(entries, color=10039500, thumbnail='https://example.com/avatar.png', create_url=None)
        assert len(pages) == 2
        assert _verify_pages(pages) == [e.url for e in entries]


@pytest.mark.parametrize('thumbnail', [None, 'https://example.com/bird.gif'])
def test_empty_board_places_creation_link_beside_prompt(thumbnail):
    page, = build_pages([], color=1, thumbnail=thumbnail, create_url='https://discord.com/channels/30/50')
    assert _verify_pages([page]) == ['https://discord.com/channels/30/50']
    header = next(i.content for i in page.walk_children() if isinstance(i, discord.ui.TextDisplay))
    assert t('teamup_display.messages.no_teamup_message') in header
    section = page.to_components()[0]['components'][2]
    assert section['type'] == 9 and section['components'][0]['content'] == t('teamup_display.messages.empty_body')
    assert section['accessory']['label'] == t('teamup_display.messages.create_room')


def test_empty_board_without_room_creator_keeps_text_without_a_broken_link():
    page, = build_pages([], color=1, thumbnail=None, create_url=None)
    assert not any(isinstance(i, discord.ui.Button) for i in page.walk_children())
    assert page.to_components()[0]['components'][2]['content'] == t('teamup_display.messages.empty_body')


def test_real_board_render_hides_old_rows_and_bounds_busy_board(tmp_path):
    async def scenario():
        path = str(tmp_path / 'invites.db')
        manager = TeamupDisplayManager(path)
        await manager.init_tables()
        db = InvitationDatabaseManager(path)
        old = await publish(db, 999, age_seconds=900, content='OLD_SENTINEL')
        for room in range(60):
            await publish(db, 1000 + room, content='😀' * 50)
        cog = object.__new__(TeamupDisplayCog)
        cog.bot = SimpleNamespace(
            user=SimpleNamespace(avatar=None), get_user=lambda _: None,
            get_guild=lambda _: SimpleNamespace(id=123456789012345678),
            get_channel=lambda cid: SimpleNamespace(id=cid, members=[1], overwrites={},
                permissions_for=lambda _: SimpleNamespace(view_channel=True), guild=SimpleNamespace(
                unavailable=False, default_role=object(),
                id=123456789012345678, get_member=lambda _: SimpleNamespace(display_name='小鸟'))),
        )
        cog.db_manager = manager
        cog.invitation_expire_minutes = 5
        cog.max_content_length = 50
        cog.embed_color = 10039500
        cog.main_config = {'guild_id': 123456789012345678}
        cog.format_time_ago = lambda _: 'now'
        pages = await cog.create_display_pages()
        assert len(pages) == 6
        assert _verify_pages(pages) == [f'https://discord.com/channels/123456789012345678/{i}'
                                         for i in range(1059, 999, -1)]
        entry = t('teamup_display.messages.entry', content='😀' * 50, count=1, name='小鸟', time='now')
        for page in pages:
            texts = [i.content for i in page.walk_children() if isinstance(i, discord.ui.TextDisplay)]
            assert texts.count(entry) == 10
        assert (await db.get(old['id']))['status'] == 'active'
    asyncio.run(scenario())
