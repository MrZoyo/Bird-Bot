"""Private room receipts and reminders. Delivery never changes a paid term."""

import logging
from contextlib import contextmanager

import discord

from bot.utils.i18n import t
from bot.utils.log_helpers import fmt_channel, fmt_user


def _link(label: str, url: str) -> discord.ui.View:
    view = discord.ui.View()
    view.add_item(discord.ui.Button(style=discord.ButtonStyle.link, label=label, url=url))
    return view


def _thumbnail(embed, owner, bot_user):
    avatar = owner.avatar or bot_user.avatar
    if avatar:
        embed.set_thumbnail(url=avatar.url)


@contextmanager
def _receipt(destination, user, channel):
    # After commit each destination is independent, including when a DM is disabled.
    try:
        yield
    except Exception:
        logging.exception("Could not deliver %s for %s in %s", destination, fmt_user(user), fmt_channel(channel))


async def purchase_receipts(bot_user, interaction, channel, start, end, *, restore: bool):
    user = interaction.user
    expires = end.strftime("%Y-%m-%d %H:%M")
    with _receipt("checkout response", user, channel):
        message = (t('privateroom.messages.room_restored_success') if restore
                   else t('privateroom.messages.purchase_success_title'))
        await interaction.followup.send(message, ephemeral=True)

    with _receipt("room information", user, channel):
        embed = discord.Embed(
            title=t('privateroom.messages.room_info_title').format(owner=user.display_name),
            color=discord.Color.green(),
        )
        for field in (
            t('privateroom.messages.room_info_owner').format(owner=user.mention),
            t('privateroom.messages.room_info_created').format(start_date=start.strftime("%Y-%m-%d %H:%M")),
            t('privateroom.messages.room_info_warning'),
            t('privateroom.messages.room_info_expires').format(end_date=expires),
        ):
            embed.add_field(name="", value=field, inline=False)
        embed.set_footer(text=t('privateroom.messages.room_info_footer'))
        _thumbnail(embed, user, bot_user)
        await channel.send(embed=embed)

    with _receipt("checkout DM", user, channel):
        if restore:
            title = t('privateroom.messages.room_restore_success_title')
            description = t('privateroom.messages.room_restore_success_description')
        else:
            title = t('privateroom.messages.purchase_success_title')
            description = t('privateroom.messages.purchase_success_description')
        embed = discord.Embed(title=title, description=description.format(end_date=expires), color=discord.Color.green())
        await user.send(embed=embed, view=_link(t('privateroom.messages.purchase_success_button'), channel.jump_url))


async def renewal_receipts(bot_user, interaction, channel, end, days):
    user = interaction.user
    term = dict(extend_days=days, new_end_date=end.strftime("%Y-%m-%d %H:%M"))
    with _receipt("renewal response", user, channel):
        await interaction.followup.send(t('privateroom.messages.renewal_success_title'), ephemeral=True)

    with _receipt("renewal notice", user, channel):
        embed = discord.Embed(
            title=t('privateroom.messages.renewal_room_success_title'),
            description=t('privateroom.messages.renewal_room_success_description').format(owner=user.mention, **term),
            color=discord.Color.green(),
        )
        _thumbnail(embed, user, bot_user)
        embed.set_footer(text=t('privateroom.messages.renewal_room_success_footer'))
        await channel.send(embed=embed)

    with _receipt("renewal DM", user, channel):
        embed = discord.Embed(
            title=t('privateroom.messages.renewal_dm_success_title'),
            description=t('privateroom.messages.renewal_dm_success_description').format(**term),
            color=discord.Color.green(),
        )
        await user.send(embed=embed, view=_link(t('privateroom.messages.renewal_dm_success_button'), channel.jump_url))


async def send_expiration(user, room_name, guild_id, shop_messages):
    embed = discord.Embed(
        title=t('privateroom.messages.room_expired_title'),
        description=t('privateroom.messages.room_expired_description').format(room_name=room_name),
        color=discord.Color.red(),
    )
    embed.set_footer(text=t('privateroom.messages.room_expired_footer'))
    view = discord.ui.View()
    if shop_messages:
        channel_id, message_id = shop_messages[0]
        view = _link(t('privateroom.messages.room_expired_button'),
                     f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}")
    await user.send(embed=embed, view=view)


async def _remind(cog, channel, room) -> bool:
    user = await cog.bot.fetch_user(room['user_id'])
    if user is None:
        return False

    info = dict(room_name=channel.name, days_remaining=room['days_remaining'])
    embed = discord.Embed(
        title=t('privateroom.messages.renewal_reminder_title'),
        description=t('privateroom.messages.renewal_reminder_description').format(**info),
        color=discord.Color.orange(),
    )
    embed.add_field(name="", inline=False, value=t('privateroom.messages.renewal_reminder_room_info').format(
        **info, end_date=room['end_date'].strftime("%Y-%m-%d %H:%M"),
    ))
    embed.set_footer(text=t('privateroom.messages.renewal_reminder_footer'))

    payload = {'embed': embed}
    shops = await cog.db.get_shop_messages()
    if shops and cog.bot.get_channel(shops[0][0]):
        guild = cog.bot.get_guild(cog.main_config['guild_id'])
        if guild:
            payload['view'] = _link(t('privateroom.messages.renewal_reminder_button_label'),
                                    f"https://discord.com/channels/{guild.id}/{shops[0][0]}")
    else:
        embed.add_field(name="", value=t('privateroom.messages.renewal_reminder_no_shop'), inline=False)

    try:
        await user.send(**payload)
    except discord.Forbidden:
        logging.warning("DMs disabled for %s, sending reminder in %s", fmt_user(user), fmt_channel(channel))
        await channel.send(content=user.mention, **payload)
    return True


async def send_due_reminders(cog):
    threshold = cog.conf.get('renewal_days_threshold', 7)
    for room in await cog.db.get_rooms_eligible_for_renewal(threshold):
        channel = cog.bot.get_channel(room['room_id'])
        if channel is None:
            logging.warning("Private room %s unavailable for renewal reminder", fmt_channel(room['room_id']))
            continue

        # Attempt once per term. A late reminder must not consume the next term's notification.
        try:
            sent = await _remind(cog, channel, room)
        except Exception:
            logging.exception("Failed to remind %s about %s", fmt_user(room['user_id']), fmt_channel(channel))
            sent = False
        await cog.db.update_renewal_reminder_flag(room['room_id'], True, expected_end=room['end_date'])
        logging.info("Renewal reminder for %s to %s delivered=%s",
                     fmt_channel(channel), fmt_user(room['user_id']), sent)
