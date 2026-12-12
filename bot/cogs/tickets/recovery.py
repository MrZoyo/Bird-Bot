"""Rebuild ticket controls from database snapshots without changing ticket state."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import discord

from bot.utils import fmt_channel
from bot.utils.components_v2 import clear_legacy_message_payload

from .views import TicketCreateView, TicketThreadView

if TYPE_CHECKING:
    from .cog import TicketsCog


@dataclass
class RefreshProgress:
    total: int
    registered: int = 0
    updated: int = 0
    skipped: int = 0
    errors: int = 0

    @property
    def processed(self) -> int:
        return self.updated + self.skipped + self.errors


class TicketRecovery:
    """Own the READY retry state and serialize it with administrator repairs."""

    def __init__(self, cog: "TicketsCog"):
        self.cog = cog
        self._lock = asyncio.Lock()
        self._stopping = False
        self._complete = False
        self._main: tuple[int, int] | None = None
        self._restored: set[tuple[int, int]] = set()

    async def close(self):
        # A running batch stops after the current Discord operation. Wait for
        # it before detaching views, including ones registered by send/edit.
        self._stopping = True
        async with self._lock:
            for view in self.cog.bot.persistent_views:
                if isinstance(view, (TicketCreateView, TicketThreadView)) and view.cog is self.cog:
                    view.stop()

    async def restore_open(self):
        async with self._lock:
            if self._stopping or self._complete:
                return
            main_ready = await self._restore_main()
            try:
                active = await self.cog.db_manager.get_active_tickets()
                pending = [
                    ticket for ticket in active
                    if (ticket["thread_id"], ticket.get("message_id")) not in self._restored
                ]
                progress = await self._refresh(pending, startup=True)
                self._complete = main_ready and not progress.errors and not self._stopping
                if self._complete:
                    self._restored.clear()
                logging.info(
                    "TicketsCog: Ticket view recovery: open=%s, pending=%s, registered=%s, "
                    "updated=%s, skipped=%s, failed=%s, complete=%s",
                    len(active), progress.total, progress.registered, progress.updated,
                    progress.skipped, progress.errors, self._complete,
                )
                if not self._complete and not self._stopping:
                    logging.warning("TicketsCog: Recovery incomplete, retry on next READY or use /tickets_refresh_buttons")
            except Exception:
                if not self._stopping:
                    logging.exception("TicketsCog: Could not restore open tickets, will retry on next READY")

    async def _restore_main(self) -> bool:
        """A missing entry panel must not block buttons on existing tickets."""
        if not self.cog.ticket_types:
            return True
        try:
            config = await self.cog.db_manager.get_config() or {}
            channel_id, message_id = config.get("ticket_channel_id"), config.get("main_message_id")
            if not channel_id or not message_id:
                logging.warning("TicketsCog: Missing channel or main message ID in config")
                return False
            if self._main != (channel_id, message_id):
                channel = self.cog.bot.get_channel(channel_id)
                if channel is None:
                    channel = await self.cog.bot.fetch_channel(channel_id)
                await self._edit_main(channel, message_id, startup=True)
            return True
        except Exception:
            logging.exception("TicketsCog: Cannot restore main panel")
            return False

    async def refresh_main(self, channel, message_id: int):
        async with self._lock:
            if self._stopping:
                raise RuntimeError("Ticket recovery stopped")
            await self._edit_main(channel, message_id, startup=False)

    async def _edit_main(self, channel, message_id: int, *, startup: bool):
        message = await channel.fetch_message(message_id)
        view = TicketCreateView(self.cog, self.cog.ticket_types)
        if startup:
            self.cog.bot.add_view(view, message_id=message_id)
        await message.edit(**clear_legacy_message_payload(), view=view)
        self._main = (channel.id, message_id)

    async def refresh_all(self, report: Callable[[RefreshProgress], Awaitable[None]]) -> RefreshProgress:
        """Manual repair includes closed tickets and always overrides READY's progress."""
        async with self._lock:
            tickets = await self.cog.db_manager.get_all_tickets()
            return await self._refresh(tickets, startup=False, report=report)

    async def _refresh(
        self, tickets: list[dict], *, startup: bool,
        report: Callable[[RefreshProgress], Awaitable[None]] | None = None,
    ) -> RefreshProgress:
        batch, delay = (3, 1.5) if startup else (4, 1.2)
        progress = RefreshProgress(len(tickets))
        if report and progress.total > 5:
            await report(progress)
        for index, ticket in enumerate(tickets, start=1):
            if self._stopping:
                raise RuntimeError("Ticket recovery stopped")
            try:
                if await self._refresh_thread(ticket, progress, startup=startup):
                    progress.updated += 1
                    if not self._complete:
                        self._restored.add((ticket["thread_id"], ticket["message_id"]))
                else:
                    progress.skipped += 1
            except (discord.HTTPException, OSError, ValueError) as exc:
                progress.errors += 1
                logging.warning("TicketsCog: Cannot refresh controls in %s: %r", fmt_channel(ticket["thread_id"]), exc)
            except Exception:
                progress.errors += 1
                logging.exception("TicketsCog: Error refreshing controls in %s", fmt_channel(ticket["thread_id"]))

            if index % batch == 0 and index < progress.total:
                if report and progress.total > 10 and (index // batch) % 3 == 1:
                    await report(progress)
                await asyncio.sleep(delay)
        return progress

    async def _refresh_thread(self, ticket: dict, progress: RefreshProgress, *, startup: bool) -> bool:
        """Skip archived threads. A failed lookup never proves deletion."""
        thread_id = ticket["thread_id"]
        message_id = ticket.get("message_id")
        view = TicketThreadView(self.cog, thread_id, ticket["type_name"], ticket.get("accepted_by") is not None)
        if ticket.get("is_closed"):
            for button in view.children:
                button.disabled = True

        # Register before REST. Archived tickets can reopen without a new READY.
        # The thread ID in custom_id also routes clicks if the message ID was lost.
        if startup:
            self.cog.bot.add_view(view, message_id=message_id or None)
            progress.registered += 1
        thread = self.cog.bot.get_channel(thread_id)
        if thread is None:
            # Explicit historical repairs keep their cache-only scope.
            if not startup:
                return False
            thread = await self.cog.bot.fetch_channel(thread_id)
        if thread.archived:
            return False
        if not message_id:
            raise ValueError("Missing ticket control message ID")
        message = await thread.fetch_message(message_id)
        await message.edit(view=view)
        return True
