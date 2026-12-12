"""Discord channel ownership, safe recovery, expiry and revocation."""

import logging
from datetime import datetime

import aiohttp
import discord

from bot.utils.i18n import t
from bot.utils.log_helpers import fmt_channel, fmt_user


class RoomUnavailable(Exception):
    """Expected checkout refusal with a localized user message."""


async def room_channel(cog, room_id):
    """Only Discord's Unknown Channel response establishes that the room is gone."""
    channel = cog.bot.get_channel(room_id)
    if channel is None:
        try:
            channel = await cog.bot.fetch_channel(room_id)
        except (discord.HTTPException, aiohttp.ClientError, OSError) as exc:
            if isinstance(exc, discord.NotFound) and exc.code == 10003:
                return None
            logging.warning("Cannot verify private room %s: %s", fmt_channel(room_id), exc)
            raise RoomUnavailable(t('privateroom.messages.error_room_not_found')) from exc
    if channel.guild.id != cog.main_config['guild_id'] or channel.type != discord.ChannelType.voice:
        logging.error("Unexpected private room channel %s", fmt_channel(channel))
        raise RoomUnavailable(t('privateroom.messages.error_room_not_found'))
    return channel


async def check_recovery(cog, room):
    if await room_channel(cog, room['room_id']) is not None:
        raise RoomUnavailable(t('privateroom.messages.error_already_owns'))
    if room['end_date'] <= datetime.now():
        raise RoomUnavailable(t('privateroom.messages.error_room_not_found'))


def room_permissions(guild, owner=None) -> dict:
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False, connect=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, connect=True, manage_channels=True, manage_permissions=True,
        ),
    }
    if owner is not None:
        overwrites[owner] = discord.PermissionOverwrite(
            view_channel=True, connect=True, speak=True, move_members=True, mute_members=True,
            deafen_members=True, use_voice_activation=True, manage_channels=True,
            create_instant_invite=True, manage_permissions=True,
        )
    return overwrites


async def create_room_channel(db, guild, user, *, restore: bool):
    category = guild.get_channel(await db.get_category_id())
    if not category:
        raise RoomUnavailable(t('privateroom.messages.error_no_category'))
    return await guild.create_voice_channel(
        name=t('privateroom.messages.room_name').format(user_name=user.display_name),
        category=category, overwrites=room_permissions(guild, user),
        reason=f"Private room {'restored' if restore else 'created'} for {fmt_user(user)}",
    )


async def revoke_room(cog, user) -> bool:
    async with cog.gradient.checkout_lock(user.id):
        room = await cog.db.get_active_room_by_user(user.id)
        if not room:
            return False
        channel = await room_channel(cog, room['room_id'])
        if channel:
            await channel.delete(reason=f"Admin revoked private room of {fmt_user(user)}")
        await cog.db.deactivate_room(room['room_id'])
        return True


async def expire_room(cog, candidate: dict) -> bool:
    """Revalidate the scan result before deleting anything on Discord."""
    room_id, user_id = candidate['room_id'], candidate['user_id']
    async with cog.gradient.checkout_lock(user_id):
        room = await cog.db.get_active_room_by_user(user_id, room_id=room_id)
        if not room or room['room_id'] != room_id or room['end_date'] != candidate['end_date']:
            return False
        if room['end_date'] > datetime.now():
            return False

        channel = await room_channel(cog, room_id)
        try:
            if channel is not None:
                await channel.delete(reason="Private room expired")
        except discord.NotFound as exc:
            if exc.code != 10003:  # Unknown Channel
                raise
            channel = None

        await cog.db.deactivate_room(room_id)
        logging.info("Expired private room %s for %s", fmt_channel(channel or room_id), fmt_user(user_id))

    if channel:
        try:
            await cog.send_expiration_notification(user_id, channel.name, room)
        except Exception:
            logging.exception("Could not notify %s about the expired room", fmt_user(user_id))
    return True
