"""Ticket activity logs, linked DMs and administrator fan-out."""

import asyncio
import logging

import discord

from bot.utils import fmt_channel, fmt_user
from bot.utils.i18n import t

from .embeds import EmbedColors


def _jump_view(guild_id: int, thread_id: int, label: str) -> discord.ui.View:
    view = discord.ui.View()
    view.add_item(discord.ui.Button(
        label=label, style=discord.ButtonStyle.link,
        url=f"https://discord.com/channels/{guild_id}/{thread_id}",
    ))
    return view


async def send_dm(member, guild_id: int, thread_id: int, embed: discord.Embed):
    """Member DMs are best-effort once the ticket action has succeeded."""
    if member is None:
        return
    try:
        view = _jump_view(guild_id, thread_id, t('tickets.messages.ticket_jump_button'))
        await member.send(embed=embed, view=view)
    except discord.HTTPException:
        pass


def configured_admins(guild: discord.Guild, settings: dict):
    """An admin may be listed both personally and through multiple roles."""
    for user_id in settings.get('admin_users', []):
        if member := guild.get_member(user_id):
            yield member
    for role_id in settings.get('admin_roles', []):
        if role := guild.get_role(role_id):
            yield from role.members


async def _with_retry(send, delay, *args, **kwargs):
    try:
        await send(*args, **kwargs)
    except discord.HTTPException as exc:
        if exc.status != 429:
            raise
        await asyncio.sleep(delay)
        await send(*args, **kwargs)


async def notify_admins(cog, thread, type_name: str, creator, ticket_number: int, joined: set[int]):
    """Limit automatic membership, but notify every configured human admin."""
    admins = {
        member.id: member
        for settings in (cog.conf, cog.ticket_types.get(type_name, {}))
        for member in configured_admins(thread.guild, settings)
        if member.id != creator.id and not member.bot
    }
    limit = cog.conf.get('max_admins_per_ticket', 50)
    if len(admins) > limit:
        logging.warning("Limiting %s ticket admins in %s to %s", len(admins), fmt_channel(thread), limit)

    added = 0
    for admin in list(admins.values())[:limit]:
        try:
            if admin.id not in joined:
                await _with_retry(thread.add_user, 2, admin)
            await cog.db_manager.add_ticket_member(thread.id, admin.id, cog.bot.user.id)
            added += 1
            if added % 5 == 0:
                await asyncio.sleep(0.5)
        except Exception:
            logging.exception("Could not add admin %s to %s", fmt_user(admin), fmt_channel(thread))

    if not admins:
        return
    embed = discord.Embed(
        title=t('tickets.messages.admin_notification_title'),
        description=t('tickets.messages.admin_notification_description').format(
            type_name=type_name, ticket_number=ticket_number, creator=creator.mention,
        ),
        color=EmbedColors.CREATE,
    )
    sent = 0
    for admin in admins.values():
        try:
            view = _jump_view(thread.guild.id, thread.id, t('tickets.messages.admin_notification_jump_button'))
            await _with_retry(admin.send, 5, embed=embed, view=view)
            sent += 1
            if sent % 10 == 0:
                await asyncio.sleep(1)
        except discord.Forbidden:
            logging.info("Could not send DM to admin %s (DMs disabled)", fmt_user(admin))
        except Exception:
            logging.exception("Could not notify admin %s about %s", fmt_user(admin), fmt_channel(thread))
    logging.info("Ticket %s: added %s admins, notified %s of %s", fmt_channel(thread), added, sent, len(admins))


async def log_action(cog, action: str, thread_id: int, user: discord.Member, *,
                     extra_user=None, type_name=None, ticket_number=None, reason=None):
    """Write a ticket audit message without making the action depend on log delivery."""
    try:
        config = await cog.db_manager.get_config()
        info = cog.bot.get_channel(config['info_channel_id']) if config and config.get('info_channel_id') else None
        if not info:
            return

        if action == 'create':
            embed = discord.Embed(
                title=t('tickets.messages.log_ticket_create_title').format(number=ticket_number),
                description=t('tickets.messages.log_ticket_create_description').format(
                    type_name=type_name, creator=user.mention,
                ),
                color=EmbedColors.CREATE,
            )
        elif action == 'close':
            history = await cog.db_manager.get_ticket_history(thread_id)
            if not history:
                return
            missing = t('tickets.messages.unavailable_text')
            members = ", ".join(f"<@{m['user_id']}>" for m in history['members'][1:])
            acceptor = history['accepted_by']
            number = history.get('ticket_number')
            if not number:
                basic = await cog.db_manager.fetch_ticket(thread_id)
                number = basic.get('ticket_number') if basic else None
            embed = discord.Embed(
                title=t('tickets.messages.log_ticket_close_title').format(number=number or 'Unknown'),
                description=t('tickets.messages.log_ticket_close_description').format(
                    type_name=history['type_name'], creator=f"<@{history['creator_id']}>",
                    acceptor=f"<@{acceptor}>" if acceptor else missing, members=members or missing,
                    created_at=history['created_at'], closer=user.mention, reason=reason,
                ),
                color=EmbedColors.CLOSE,
            )
        elif action == 'accept':
            embed = discord.Embed(
                title=t('tickets.messages.log_ticket_accept_title').format(number=ticket_number),
                description=t('tickets.messages.log_ticket_accept_description').format(acceptor=user.mention),
                color=EmbedColors.ACCEPT,
            )
        elif action == 'add_user':
            ticket = await cog.db_manager.fetch_ticket(thread_id)
            embed = discord.Embed(
                title=t('tickets.messages.log_user_add_title').format(
                    number=ticket['ticket_number'] if ticket else 'Unknown',
                ),
                description=t('tickets.messages.log_user_add_description').format(
                    adder=user.mention, user=extra_user.mention,
                ),
                color=EmbedColors.ADD_USER,
            )
        else:
            return

        embed.set_footer(text=t('tickets.messages.log_footer_text'))
        thread = cog.bot.get_channel(thread_id)
        if thread:
            view = _jump_view(thread.guild.id, thread.id, t('tickets.messages.log_button_view_ticket'))
            await info.send(embed=embed, view=view)
        else:
            await info.send(embed=embed)
    except Exception:
        logging.exception("Could not log %s in %s by %s", action, fmt_channel(thread_id), fmt_user(user))
