import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

import discord
import pytest

from bot.cogs.tickets import cog as tickets_cog
from bot.cogs.tickets import views as tickets_views
from bot.cogs.tickets.cog import TicketsCog


class RecoveryMessage:
    def __init__(self, message_id):
        self.id = message_id
        self.edits = []
        self.fail_edits = 0

    async def edit(self, **payload):
        if self.fail_edits:
            self.fail_edits -= 1
            raise discord.HTTPException(SimpleNamespace(status=503, reason="unavailable"), "retry")
        self.edits.append(payload)


class RecoveryChannel:
    def __init__(self, channel_id, message_id, *, archived=False):
        self.id = channel_id
        self.name = f"ticket-{channel_id}"
        self.archived = archived
        self.message = RecoveryMessage(message_id)
        self.fetches = []

    async def fetch_message(self, message_id):
        self.fetches.append(message_id)
        if message_id != self.message.id:
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "missing")
        return self.message


@pytest.fixture
def recovery(tmp_path, monkeypatch):
    """Boot the cog over SQLite. Discord's startup cache can be incomplete."""
    conf = {"main": {"db_path": str(tmp_path / "tickets.db"), "guild_id": 1}, "tickets": {}}
    monkeypatch.setattr(tickets_cog, "Config", lambda: SimpleNamespace(get_config=conf.get))
    text = {"tickets.messages.refresh_buttons_complete": "updated={updated}; skipped={skipped}; errors={errors}"}
    monkeypatch.setattr(tickets_cog, "t", lambda key, **kwargs: text.get(key, key))
    monkeypatch.setattr(tickets_views, "t", lambda key, **kwargs: key.rsplit(".", 1)[-1])

    async def build(*thread_ids, uncached=(), archived=()):
        panel = RecoveryChannel(10, 30)
        threads = {i: RecoveryChannel(i, i + 1000, archived=i in archived) for i in thread_ids}
        cache = {i: thread for i, thread in threads.items() if i not in uncached}
        panel.threads = list(cache.values())

        async def archived_threads(*, private=False, limit=None):
            if private:
                for thread_id in archived:
                    yield threads[thread_id]

        panel.archived_threads = archived_threads
        cache[panel.id] = panel
        guild = SimpleNamespace(id=1, text_channels=[panel])
        bot = SimpleNamespace(
            user=SimpleNamespace(id=999, avatar=None),
            is_ready=lambda: False,
            get_guild=lambda _: guild,
            get_channel=cache.get,
            fetch_channel=AsyncMock(side_effect=threads.__getitem__),
            add_view=Mock(),
        )
        cog = TicketsCog(bot)
        db = cog.db_manager
        await db.initialize_database()
        assert await db.set_config(10, 20, 30)
        assert await db.upsert_ticket_type("support", {"description": "Support", "button_color": "b"})
        for i, thread in threads.items():
            assert await db.create_ticket(i, thread.message.id, 123, "support", 10, i)
        await cog.cog_load()
        return SimpleNamespace(cog=cog, db=db, panel=panel, threads=threads, bot=bot)

    return build


def test_startup_restores_open_controls_and_preserves_archived_tickets(recovery):
    async def scenario():
        h = await recovery(100, 101, 102, 103, uncached=(101, 102), archived=(102,))
        assert await h.db.accept_ticket(101, 456)
        assert await h.db.close_ticket(103, 456, "done")
        with patch.object(asyncio, "sleep", new_callable=AsyncMock) as sleep:
            await h.cog.on_ready()
            await h.cog.on_ready()

        assert {r["thread_id"] for r in await h.db.get_active_tickets()} == {100, 101, 102}
        assert sorted(c.args[0] for c in h.bot.fetch_channel.await_args_list) == [101, 102]
        sleep.assert_not_awaited()  # Three open tickets fit a single batch.
        for i in (100, 101):
            [edit] = h.threads[i].message.edits
            buttons = {b.custom_id: b.disabled for b in edit["view"].children}
            assert buttons == {f"accept_ticket_{i}": i == 101, f"add_user_{i}": False, f"close_ticket_{i}": False}
        assert h.threads[102].fetches == h.threads[103].fetches == []
        # The original buttons must work when someone reopens an archived thread.
        assert {c.kwargs["message_id"] for c in h.bot.add_view.call_args_list} == {30, 1100, 1101, 1102}

    asyncio.run(scenario())


def test_thread_deletion_closes_the_matching_open_ticket_and_preserves_history(recovery):
    async def scenario():
        h = await recovery(100, 101, uncached=(100, 101))
        assert await h.db.close_ticket(101, 456, "resolved")

        async def delete(thread_id, parent=10, guild=1):
            event = discord.RawThreadDeleteEvent({
                "id": thread_id, "guild_id": guild, "parent_id": parent,
                "type": discord.ChannelType.private_thread.value,
            })
            await h.cog.on_raw_thread_delete(event)

        await delete(100, guild=2)
        await delete(100, parent=20)
        assert await h.db.check_ticket_status(100) == (True, False)
        await delete(100)
        await delete(101)

        assert await h.db.get_active_tickets() == []
        automatic = await h.db.get_ticket_history(100)
        manual = await h.db.get_ticket_history(101)
        assert (automatic["closed_by"], automatic["close_reason"]) == (999, "thread_deleted")
        assert (manual["closed_by"], manual["close_reason"]) == (456, "resolved")

    asyncio.run(scenario())


def test_overlapping_ready_events_restore_each_panel_once(recovery):
    async def scenario():
        h = await recovery(100)
        started, resume = asyncio.Event(), asyncio.Event()
        edit = h.panel.message.edit

        async def hold_panel(**payload):
            started.set()
            await resume.wait()
            await edit(**payload)

        h.panel.message.edit = hold_panel
        first = asyncio.create_task(h.cog.on_ready())
        await asyncio.wait_for(started.wait(), timeout=2)
        second = asyncio.create_task(h.cog.on_ready())
        resume.set()
        await asyncio.wait_for(asyncio.gather(first, second), timeout=2)

        assert len(h.panel.message.edits) == len(h.threads[100].message.edits) == 1
        assert h.bot.add_view.call_count == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("failed", ["main", "ticket"])
def test_ready_retries_only_the_failed_edit(recovery, failed):
    async def scenario():
        h = await recovery(100, 101)
        target = h.panel if failed == "main" else h.threads[101]
        target.message.fail_edits = 1
        await h.cog.on_ready()
        assert target.message.edits == []
        await h.cog.on_ready()

        for channel in (h.panel, *h.threads.values()):
            assert len(channel.message.edits) == 1
            assert len(channel.fetches) == (2 if channel is target else 1)

    asyncio.run(scenario())


def test_ready_recovers_after_a_database_outage(recovery):
    async def scenario():
        h = await recovery(100)
        with patch.object(h.db, "get_active_tickets", side_effect=RuntimeError("database temporarily unavailable")):
            await h.cog.on_ready()
        await h.cog.on_ready()
        assert h.threads[100].fetches == [1100]
        assert h.panel.fetches == [30]

    asyncio.run(scenario())


@pytest.mark.parametrize("status", [403, 404, 503])
def test_unresolved_ticket_stays_open_until_lookup_recovers(recovery, status):
    async def scenario():
        h = await recovery(100, 101, uncached=(101,))
        error = {403: discord.Forbidden, 404: discord.NotFound, 503: discord.HTTPException}[status]
        h.bot.fetch_channel.side_effect = [
            error(SimpleNamespace(status=status, reason="lookup failed"), "retry"), h.threads[101],
        ]
        await h.cog.on_ready()
        assert await h.db.check_ticket_status(101) == (True, False)
        assert 1101 in {c.kwargs["message_id"] for c in h.bot.add_view.call_args_list}
        assert h.threads[101].fetches == []
        await h.cog.on_ready()
        assert h.bot.fetch_channel.await_args_list == [call(101), call(101)]
        assert h.threads[100].fetches == [1100]
        assert len(h.threads[101].message.edits) == 1

    asyncio.run(scenario())


def test_manual_refresh_repairs_closed_controls_and_reports_unavailable_messages(recovery):
    async def scenario():
        h = await recovery(100, 101, 102, 103, 104, archived=(102,))
        assert await h.db.close_ticket(101, 456, "done")
        h.threads[103].message.id = 9999  # The original control message has disappeared.
        assert await h.db.update_ticket_message_id(104, 0)  # Creation stopped before the message ID was saved.
        h.cog.is_admin_for_type = AsyncMock(return_value=True)
        interaction = SimpleNamespace(
            user=SimpleNamespace(id=456),
            response=SimpleNamespace(defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        with patch.object(asyncio, "sleep", new_callable=AsyncMock):
            await TicketsCog.refresh_buttons_command.callback(h.cog, interaction)

        assert all(not b.disabled for b in h.threads[100].message.edits[0]["view"].children)
        assert all(b.disabled for b in h.threads[101].message.edits[0]["view"].children)
        assert h.threads[102].fetches == []
        interaction.followup.send.assert_awaited_once_with("updated=2; skipped=1; errors=2", ephemeral=True)

    asyncio.run(scenario())
