"""Exercise board message reconciliation with a real, restartable SQLite store."""

import asyncio
from itertools import count
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from bot.cogs.teamup_display.cog import TeamupDisplayCog
from bot.utils.teamup_display_manager import TeamupDisplayManager


class Message:
    def __init__(self, channel, message_id):
        self.channel = channel
        self.id = message_id
        self.author = channel.bot_user
        self.payload = {}

    async def edit(self, **kwargs):
        self.payload = kwargs
        return self

    async def delete(self):
        self.channel.check_access(self.id)
        del self.channel.messages[self.id]


class Channel:
    guild = SimpleNamespace(id=30)
    id = 20
    name = 'Teamup'
    bot_user = SimpleNamespace(id=42, name='Bird', avatar=None)

    def __init__(self):
        self.messages = {101: Message(self, 101)}
        self.ids = count(102)
        self.blocked = set()
        self.sent = []

    def check_access(self, message_id):
        if message_id in self.blocked:
            raise discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing permissions')

    async def fetch_message(self, message_id):
        self.check_access(message_id)
        if message_id not in self.messages:
            raise discord.NotFound(SimpleNamespace(status=404, reason='Not Found'),
                                   {'code': 10008, 'message': 'Unknown Message'})
        return self.messages[message_id]

    async def send(self, **kwargs):
        message = Message(self, next(self.ids))
        self.messages[message.id] = message
        message.payload = kwargs
        self.sent.append(message.id)
        return message


def pages(*labels):
    result = []
    for label in labels:
        view = discord.ui.LayoutView(timeout=None)
        view.add_item(discord.ui.TextDisplay(label))
        result.append(view)
    return result


async def setup(tmp_path, channel, *labels):
    manager = TeamupDisplayManager(str(tmp_path / 'board.db'))
    await manager.init_tables()
    if not await manager.get_display_board(channel.id):
        assert await manager.save_display_board(channel.id, 101)
    cog = object.__new__(TeamupDisplayCog)
    cog.bot = SimpleNamespace(user=channel.bot_user, get_channel=lambda cid: channel if cid == channel.id else None)
    cog.main_config = {"guild_id": 30}
    cog.db_manager = manager
    cog._refresh_lock = asyncio.Lock()
    cog.create_display_pages = AsyncMock(return_value=pages(*labels))
    return cog


async def assert_pages(cog, channel, *expected):
    ids = sorted(channel.messages)
    assert ids[0] == 101
    assert await cog.db_manager.get_all_display_boards() == [(channel.id, 101)]
    assert await cog.db_manager.get_extra_pages(channel.id) == ids[1:]
    for mid, label in zip(ids, expected, strict=True):
        data = channel.messages[mid].payload
        assert data['view'].to_components()[0]['content'] == label
        assert data['allowed_mentions'].to_dict() == {'parse': []}


def test_board_expands_once_reuses_pages_after_restart_and_shrinks(tmp_path):
    async def scenario():
        channel = Channel()
        cog = await setup(tmp_path, channel, 'A', 'B', 'C')
        assert all(await asyncio.gather(cog.refresh_all_boards(), cog.refresh_all_boards()))
        assert channel.sent == [102, 103]
        await assert_pages(cog, channel, 'A', 'B', 'C')
        first = channel.messages[101].payload
        assert first['content'] is None and first['embed'] is None and first['attachments'] == []

        restarted = await setup(tmp_path, channel, 'D', 'E', 'F')
        assert await restarted.refresh_all_boards()
        assert channel.sent == [102, 103]
        await assert_pages(restarted, channel, 'D', 'E', 'F')
        restarted.create_display_pages.return_value = pages('empty')
        assert await restarted.refresh_all_boards()
        await assert_pages(restarted, channel, 'empty')
        assert channel.sent == [102, 103]
    asyncio.run(scenario())


def test_deleted_middle_page_keeps_display_order_and_replaces_only_the_gap(tmp_path):
    async def scenario():
        channel = Channel()
        cog = await setup(tmp_path, channel, 'A', 'B', 'C')
        assert await cog.refresh_all_boards()
        del channel.messages[102]
        cog.create_display_pages.return_value = pages('D', 'E', 'F')
        assert await cog.refresh_all_boards()
        assert channel.sent == [102, 103, 104]
        await assert_pages(cog, channel, 'D', 'E', 'F')
    asyncio.run(scenario())


def test_temporary_forbidden_preserves_registration_and_extra_pages_for_retry(tmp_path):
    async def scenario():
        channel = Channel()
        cog = await setup(tmp_path, channel, 'A', 'B')
        assert await cog.refresh_all_boards()
        for mid in (101, 102):
            channel.blocked.add(mid)
            assert not await cog.refresh_all_boards()
            await assert_pages(cog, channel, 'A', 'B')
            channel.blocked.clear()
        cog.create_display_pages.return_value = pages('C', 'D')
        assert await cog.refresh_all_boards()
        await assert_pages(cog, channel, 'C', 'D')
        assert channel.sent == [102]

        channel.blocked.add(102)
        cog.create_display_pages.return_value = pages('E')
        assert not await cog.refresh_all_boards()
        assert await cog.db_manager.get_extra_pages(channel.id) == [102]
        channel.blocked.clear()
        assert await cog.refresh_all_boards()
        await assert_pages(cog, channel, 'E')
    asyncio.run(scenario())


def test_primary_deletion_only_reclaims_tracked_overflow(tmp_path):
    async def scenario():
        channel = Channel()
        channel.messages[99] = Message(channel, 99)
        cog = await setup(tmp_path, channel, 'A', 'B', 'C')
        assert await cog.refresh_all_boards()
        del channel.messages[101]
        assert await cog.refresh_all_boards()
        assert list(channel.messages) == [99]
        assert await cog.db_manager.get_all_display_boards() == []
        assert await cog.db_manager.get_extra_pages(channel.id) == []
    asyncio.run(scenario())
