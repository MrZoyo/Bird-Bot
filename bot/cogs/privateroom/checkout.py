"""Validate and confirm room orders under the member's shared checkout lock."""

import logging
from datetime import datetime, timedelta

from bot.utils.i18n import t
from bot.utils.log_helpers import fmt_channel, fmt_user
from bot.utils.shop_db import InsufficientBalance

from .lifecycle import RoomUnavailable, check_recovery, create_room_channel, room_channel


async def renewal_terms(cog, room):
    """Apply the same renewal window to the initial prompt and the final checkout."""
    if not room:
        raise RoomUnavailable(t('privateroom.messages.error_no_room_for_renewal'))
    channel = await room_channel(cog, room['room_id'])
    if channel is None:
        raise RoomUnavailable(t('privateroom.messages.error_room_not_found'))
    now = datetime.now()
    remaining = (room['end_date'] - now).days
    threshold = cog.conf.get('renewal_days_threshold', 7)
    if remaining > threshold:
        raise RoomUnavailable(t('privateroom.messages.error_renewal_too_early').format(
            days_remaining=remaining, threshold=threshold,
        ))
    return channel, now


async def renew_room(cog, user_id, cost, quote, interaction_id):
    """Validate the confirmation under the same lock as expiry and color sales."""
    async with cog.gradient.checkout_lock(user_id):
        room = await cog.db.get_active_room_by_user(user_id, room_id=quote['room_id'] if quote else None)
        if room and quote and (quote['room_id'], quote['end_date']) != (room['room_id'], room['end_date']):
            raise RoomUnavailable(t('privateroom.messages.error_renewal_failed'))
        channel, now = await renewal_terms(cog, room)
        days = cog.conf.get('renewal_extend_days', 31)
        try:
            persisted = await cog.db.renew_room(
                cog.shop_db, room_id=room['room_id'], user_id=user_id, previous_end=room['end_date'],
                new_end=cog._calculate_renewal_end_date(room['end_date'], now), now=now,
                cost=cost, days=days, interaction_id=interaction_id,
            )
        except InsufficientBalance as exc:
            raise RoomUnavailable(t('privateroom.messages.error_insufficient_balance')) from exc
        return channel, persisted, days


async def provision_room(cog, interaction, cost, *, restore, quote):
    """Keep Discord I/O outside the transaction. Only undo a channel created by this request."""
    user = interaction.user
    async with cog.gradient.checkout_lock(user.id):
        current = await cog.db.get_active_room_by_user(user.id)
        limit = cog.conf.get('max_rooms', 40)
        if restore:
            if not current or current != quote or cost:
                raise RoomUnavailable(t('privateroom.messages.error_room_not_found'))
            await check_recovery(cog, current)
            start, end = current['start_date'], current['end_date']
        else:
            if current:
                raise RoomUnavailable(t('privateroom.messages.error_already_owns'))
            if await cog.db.get_active_rooms_count() >= limit:
                raise RoomUnavailable(t('privateroom.messages.error_room_limit_reached'))
            if cost and await cog.shop_db.get_user_balance(user.id) < cost:
                raise RoomUnavailable(t('privateroom.messages.error_insufficient_balance'))
            start = datetime.now()
            end = (start + timedelta(days=cog.conf['room_duration_days'])).replace(
                hour=cog.conf['check_time_hour'], minute=0, second=0, microsecond=0,
            )

        channel = await create_room_channel(cog.db, interaction.guild, user, restore=restore)
        try:
            await cog.db.checkout_room(
                cog.shop_db, room_id=channel.id, user_id=user.id, start=start, end=end,
                cost=cost, days=cog.conf['room_duration_days'], max_rooms=limit,
                previous_id=current['room_id'] if restore else None, interaction_id=interaction.id,
            )
        except Exception:
            try:
                await channel.delete(reason="Private room checkout rolled back")
            except Exception:
                logging.exception("Manual cleanup required for unpaid room %s of %s", fmt_channel(channel), fmt_user(user))
            raise
        return channel, start, end
