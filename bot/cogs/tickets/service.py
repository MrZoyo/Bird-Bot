"""Shared private-thread actions for commands and persistent controls."""

import logging
from datetime import datetime
from typing import TYPE_CHECKING

import discord

from bot.utils import fmt_channel, fmt_user
from bot.utils.i18n import t

from . import notifications
from .embeds import EmbedColors
from .views import TicketThreadView

if TYPE_CHECKING:
    from .cog import TicketsCog


class TicketService:
    def __init__(self, cog: "TicketsCog"):
        self.cog = cog

    async def create(self, interaction: discord.Interaction, type_name: str):
        """The confirmation modal has deferred. Reply before notifying administrators."""
        creator = interaction.user
        try:
            config = await self.cog.db_manager.get_config()
            if not config or not config.get('ticket_channel_id'):
                await interaction.followup.send(t('tickets.messages.old_system_no_new_channel'), ephemeral=True)
                return
            channel = interaction.guild.get_channel(config['ticket_channel_id'])
            if not channel:
                await interaction.followup.send(t('tickets.messages.ticket_thread_not_found'), ephemeral=True)
                return

            type_data = self.cog.ticket_types.get(type_name)
            if type_data is None:
                await interaction.followup.send(t('tickets.messages.ticket_type_missing'), ephemeral=True)
                return

            number = await self.cog.db_manager.get_ticket_number()
            thread = await channel.create_thread(
                name=f"ticket-{number}", type=discord.ChannelType.private_thread,
                invitable=False, auto_archive_duration=4320,
            )
            await thread.add_user(creator)

            if not await self.cog.db_manager.create_ticket(thread.id, 0, creator.id, type_name, channel.id, number):
                await thread.delete()
                await interaction.followup.send(t('tickets.messages.ticket_create_db_error'), ephemeral=True)
                return

        except Exception:
            logging.exception("Could not create ticket for %s of type %s", fmt_user(creator), type_name)
            await interaction.followup.send(t('tickets.messages.ticket_thread_create_error'), ephemeral=True)
            return

        try:
            embed = discord.Embed(
                title=t('tickets.messages.ticket_created_title').format(number=number, type_name=type_name),
                description=type_data['guide'],
                color=EmbedColors.CREATE,
            )
            embed.add_field(name=t('tickets.messages.ticket_created_creator'), value=creator.mention)
            embed.add_field(
                name=t('tickets.messages.ticket_created_time'),
                value=f"<t:{int(datetime.now().timestamp())}:F>",
            )
            instructions = discord.Embed(
                title=t('tickets.messages.ticket_instructions_title'),
                description=t('tickets.messages.ticket_instructions'),
                color=EmbedColors.DEFAULT,
            )
            message = await thread.send(
                embeds=[embed, instructions], view=TicketThreadView(self.cog, thread.id, type_name),
            )
            await self.cog.db_manager.update_ticket_message_id(thread.id, message.id)
        except Exception:
            logging.exception("Could not post controls for created ticket %s", fmt_channel(thread))

        try:
            await interaction.followup.send(
                t('tickets.messages.ticket_create_success').format(thread=thread.mention), ephemeral=True,
            )
        except Exception:
            logging.exception("Could not confirm created ticket %s", fmt_channel(thread))

        try:
            await notifications.notify_admins(self.cog, thread, type_name, creator, number)
        except Exception:
            logging.exception("Could not notify admins for %s", fmt_channel(thread))
        await notifications.log_action(
            self.cog, 'create', thread.id, creator, type_name=type_name, ticket_number=number,
        )
        dm = discord.Embed(
            title=t('tickets.messages.ticket_created_dm_title'),
            description=t('tickets.messages.ticket_created_dm_content').format(number=number, type_name=type_name),
            color=EmbedColors.CREATE,
        )
        await notifications.send_dm(creator, thread.guild.id, thread.id, dm)

    async def _admin_command_ticket(self, interaction: discord.Interaction, *, closing=False) -> dict | None:
        """Both slash actions require a ticket admin, including /tickets_close."""
        thread = interaction.channel
        if not isinstance(thread, discord.Thread):
            error = t('tickets.messages.command_thread_only')
        elif thread.archived:
            error = t('tickets.messages.ticket_already_closed')
        elif not (ticket := await self.cog.db_manager.fetch_ticket(thread.id)):
            error = t('tickets.messages.ticket_thread_not_found')
        elif ticket['is_closed'] and not closing:
            error = t('tickets.messages.ticket_closed_no_modify')
        elif not await self.cog.is_admin_for_type(interaction.user, ticket['type_name']):
            error = t('tickets.messages.ticket_admin_only')
        else:
            return ticket
        await interaction.response.send_message(error, ephemeral=True)
        return None

    async def accept(self, interaction: discord.Interaction, *, panel: TicketThreadView | None = None):
        actor = interaction.user
        if panel is None:
            ticket = await self._admin_command_ticket(interaction)
            if not ticket:
                return
            thread_id = interaction.channel.id
        else:
            if not await self.cog.is_admin_for_type(actor, panel.type_name):
                await interaction.response.send_message(t('tickets.messages.ticket_admin_only'), ephemeral=True)
                return
            thread_id = panel.thread_id

        if not await self.cog.db_manager.accept_ticket(thread_id, actor.id):
            await interaction.response.send_message(t('tickets.messages.ticket_already_accepted'), ephemeral=True)
            return

        embed = discord.Embed(
            title=t('tickets.messages.ticket_accepted_title'),
            description=t('tickets.messages.ticket_accepted_content').format(user=actor.mention),
            color=EmbedColors.ACCEPT,
        )
        if panel is None:
            await interaction.response.send_message(embed=embed)
        else:
            view = TicketThreadView(self.cog, thread_id, panel.type_name, is_accepted=True)
            await interaction.response.edit_message(view=view)
            await interaction.followup.send(embed=embed)
            ticket = await self.cog.db_manager.fetch_ticket(thread_id)

        await notifications.log_action(
            self.cog, 'accept', thread_id, actor, ticket_number=ticket['ticket_number'] if ticket else 'Unknown',
        )
        if ticket:
            dm = discord.Embed(
                title=t('tickets.messages.ticket_accepted_dm_title'),
                description=t('tickets.messages.ticket_accepted_dm_content').format(user=actor.mention),
                color=EmbedColors.ACCEPT,
            )
            creator = interaction.guild.get_member(ticket['creator_id'])
            await notifications.send_dm(creator, interaction.guild.id, thread_id, dm)

    async def add_member(self, interaction: discord.Interaction, member: discord.Member, *,
                         panel_thread: discord.Thread | None = None):
        """Both entry points allow ticket participants to add a collaborator."""
        thread = panel_thread or interaction.channel
        if panel_thread is None and not isinstance(thread, discord.Thread):
            await interaction.response.send_message(t('tickets.messages.command_thread_only'), ephemeral=True)
            return

        actor = interaction.user
        exists, closed = await self.cog.db_manager.check_ticket_status(thread.id)
        if not exists:
            await interaction.response.send_message(t('tickets.messages.ticket_thread_not_found'), ephemeral=True)
            return
        if closed:
            await interaction.response.send_message(t('tickets.messages.ticket_closed_no_modify'), ephemeral=True)
            return
        if not await self.cog.db_manager.add_ticket_member(thread.id, member.id, actor.id):
            await interaction.response.send_message(t('tickets.messages.add_user_already_added'), ephemeral=True)
            return

        try:
            await thread.add_user(member)
        except discord.HTTPException as exc:
            # A definite rejection leaves no Discord membership. An ambiguous
            # network failure, log failure or undelivered DM cannot prove that.
            if 400 <= exc.status < 500:
                await self.cog.db_manager.discard_member_add(thread.id, member.id, actor.id)
            raise
        embed = discord.Embed(
            title=t('tickets.messages.add_user_success_title'),
            description=t('tickets.messages.add_user_success_content').format(user=member.mention, adder=actor.mention),
            color=EmbedColors.ADD_USER,
        )
        await interaction.response.send_message(embed=embed)
        await notifications.log_action(self.cog, 'add_user', thread.id, actor, extra_user=member)

        # Only the panel flow has historically sent a direct invitation.
        if panel_thread is not None:
            dm = discord.Embed(
                title=t('tickets.messages.add_user_dm_title'),
                description=t('tickets.messages.add_user_dm_content').format(thread=thread.mention),
                color=EmbedColors.ADD_USER,
            )
            await notifications.send_dm(member, thread.guild.id, thread.id, dm)

    async def close(self, interaction: discord.Interaction, reason: str, *,
                    panel_thread: discord.Thread | None = None):
        """The panel permits self-service closure. Slash closure requires admin rights."""
        thread = panel_thread or interaction.channel
        if panel_thread is None:
            ticket = await self._admin_command_ticket(interaction, closing=True)
            if not ticket:
                return
        else:
            if thread.archived:
                await interaction.response.send_message(t('tickets.messages.ticket_already_closed'), ephemeral=True)
                return
            ticket = await self.cog.db_manager.fetch_ticket(thread.id)
            if not ticket:
                await interaction.response.send_message(t('tickets.messages.ticket_thread_not_found'), ephemeral=True)
                return

        actor = interaction.user
        first = not ticket['is_closed']
        if first and not await self.cog.db_manager.close_ticket(thread.id, actor.id, reason):
            await interaction.response.send_message(t('tickets.messages.ticket_close_stats_error'), ephemeral=True)
            return

        # A retry on a closed thread repairs the controls and archive only.
        embed = None
        try:
            if first:
                embed = discord.Embed(
                    title=t('tickets.messages.close_dm_title'),
                    description=t('tickets.messages.close_dm_content').format(closer=actor.mention, reason=reason),
                    color=EmbedColors.CLOSE,
                )
                await interaction.response.send_message(embed=embed)
            else:
                await interaction.response.send_message(t('tickets.messages.ticket_already_closed'), ephemeral=True)
        except Exception:
            logging.exception("Could not confirm closed ticket %s", fmt_channel(thread))

        try:
            if ticket.get('message_id'):
                message = await thread.fetch_message(ticket['message_id'])
                view = TicketThreadView(self.cog, thread.id, ticket.get('type_name', ''), ticket['is_accepted'])
                for button in view.children:
                    button.disabled = True
                await message.edit(view=view)
        except discord.NotFound:
            pass  # The control message has already disappeared.
        except Exception:
            logging.exception("Could not disable ticket controls in %s", fmt_channel(thread))

        if first:
            await notifications.log_action(self.cog, 'close', thread.id, actor, reason=reason)
        try:
            await thread.edit(locked=True, archived=True)
        except Exception:
            logging.exception("Could not archive %s, retry /tickets_close", fmt_channel(thread))

        if embed is not None:
            creator = interaction.guild.get_member(ticket['creator_id'])
            await notifications.send_dm(creator, interaction.guild.id, thread.id, embed)
