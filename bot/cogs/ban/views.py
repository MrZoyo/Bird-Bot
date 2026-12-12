"""Discord embeds and buttons for moderation notices and administrative lists."""

from datetime import datetime
from typing import Optional

import discord

from bot.utils.i18n import t

from .scheduler import unban_time as parse_unban_time


class RejoinServerView(discord.ui.View):
    def __init__(self, invite_link: str, button_label: str):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(
            label=button_label,
            url=invite_link,
            style=discord.ButtonStyle.link
        ))


def build_ban_notification_embed(
    bot_user: discord.ClientUser,
    user: discord.User,
    reason: str,
    duration: Optional[str] = None,
    unban_time: Optional[datetime] = None,
) -> discord.Embed:
    if duration:
        title = t('ban.tempban_notification_title')
        description = t('ban.tempban_notification_description')
    else:
        title = t('ban.ban_notification_title')
        description = t('ban.ban_notification_description')

    embed = discord.Embed(
        title=title,
        description=description.format(user=user.mention),
        color=discord.Color.red(),
        timestamp=discord.utils.utcnow(),
    )
    _set_bot_thumbnail(embed, bot_user)
    _set_user_footer(embed, user)

    embed.add_field(
        name=t('ban.reason_field'),
        value=reason or t('ban.no_reason'),
        inline=False,
    )

    if duration:
        embed.add_field(
            name=t('ban.duration_field'),
            value=duration,
            inline=True,
        )
        if unban_time:
            embed.add_field(
                name=t('ban.unban_time_field'),
                value=_discord_timestamp(unban_time),
                inline=True,
            )
    else:
        embed.add_field(
            name=t('ban.duration_field'),
            value=t('ban.permanent'),
            inline=True,
        )

    return embed


def build_mute_notification_embed(
    bot_user: discord.ClientUser,
    user: discord.User,
    reason: str,
    duration: str,
    unmute_time: datetime,
) -> discord.Embed:
    embed = discord.Embed(
        title=t('ban.mute_notification_title'),
        description=t('ban.mute_notification_description').format(user=user.mention),
        color=discord.Color.yellow(),
        timestamp=discord.utils.utcnow(),
    )
    _set_bot_thumbnail(embed, bot_user)
    _set_user_footer(embed, user)

    embed.add_field(
        name=t('ban.mute_reason_field'),
        value=reason or t('ban.no_reason'),
        inline=False,
    )
    embed.add_field(
        name=t('ban.mute_duration_field'),
        value=duration,
        inline=True,
    )
    embed.add_field(
        name=t('ban.mute_end_time_field'),
        value=_discord_timestamp(unmute_time),
        inline=True,
    )

    return embed


def build_tempban_dm_embed(
    user: discord.User,
    guild: discord.Guild,
    reason: str,
    duration: str,
    unban_time: datetime,
) -> discord.Embed:
    embed = discord.Embed(
        title=t('ban.tempban_dm_title'),
        description=t('ban.tempban_dm_description').format(guild_name=guild.name),
        color=discord.Color.orange(),
        timestamp=discord.utils.utcnow(),
    )
    _set_guild_thumbnail(embed, guild)

    embed.add_field(
        name=t('ban.tempban_dm_reason_field'),
        value=reason,
        inline=False,
    )
    embed.add_field(
        name=t('ban.tempban_dm_duration_field'),
        value=duration,
        inline=True,
    )
    embed.add_field(
        name=t('ban.tempban_dm_unban_time_field'),
        value=_discord_timestamp(unban_time),
        inline=True,
    )
    embed.set_footer(
        text=t('ban.tempban_dm_footer'),
        icon_url=user.display_avatar.url,
    )

    return embed


def build_mute_dm_embed(
    user: discord.User,
    guild: discord.Guild,
    reason: str,
    duration: str,
    unmute_time: datetime,
) -> discord.Embed:
    embed = discord.Embed(
        title=t('ban.mute_dm_title'),
        description=t('ban.mute_dm_description').format(guild_name=guild.name),
        color=discord.Color.yellow(),
        timestamp=discord.utils.utcnow(),
    )
    _set_guild_thumbnail(embed, guild)

    embed.add_field(
        name=t('ban.mute_dm_reason_field'),
        value=reason,
        inline=False,
    )
    embed.add_field(
        name=t('ban.mute_dm_duration_field'),
        value=duration,
        inline=True,
    )
    embed.add_field(
        name=t('ban.mute_dm_unmute_time_field'),
        value=_discord_timestamp(unmute_time),
        inline=True,
    )
    embed.set_footer(
        text=t('ban.mute_dm_footer'),
        icon_url=user.display_avatar.url,
    )

    return embed


def _discord_timestamp(value: datetime) -> str:
    return f"<t:{int(value.timestamp())}:F>"


def _set_bot_thumbnail(embed: discord.Embed, bot_user: discord.ClientUser) -> None:
    if bot_user.avatar:
        embed.set_thumbnail(url=bot_user.avatar.url)


def _set_guild_thumbnail(embed: discord.Embed, guild: discord.Guild) -> None:
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)


def _set_user_footer(embed: discord.Embed, user: discord.User) -> None:
    embed.set_footer(
        text=f"User: {user.display_name}",
        icon_url=user.display_avatar.url,
    )


async def admin_list_embed(bot, guild, settings):
    embed = discord.Embed(title=t('ban.admin_list_title'), color=discord.Color.blue(), timestamp=discord.utils.utcnow())
    roles = []
    for role_id in settings.get('admin_roles', []):
        role = guild.get_role(role_id)
        roles.append(role.mention if role else f"<@&{role_id}> (不存在)")
    embed.add_field(name=t('ban.admin_roles_title'), value='\n'.join(roles) or t('ban.none'), inline=False)

    users = []
    for user_id in settings.get('admin_users', []):
        try:
            user = await bot.fetch_user(user_id)
            users.append(f"{user.mention} ({user.display_name})")
        except discord.HTTPException:
            users.append(f"<@{user_id}> (不存在)")
    embed.add_field(name=t('ban.admin_users_title'), value='\n'.join(users) or t('ban.none'), inline=False)

    channel_id = settings.get('ban_notification_channel_id')
    channel_text = t('ban.none')
    if channel_id:
        channel = guild.get_channel(channel_id)
        channel_text = channel.mention if channel else f"<#{channel_id}> (不存在)"
    embed.add_field(name=t('ban.notification_channel_title'), value=channel_text, inline=False)

    link = settings.get('invite_link')
    embed.add_field(name="🔗 邀请链接", value=f"[点击查看]({link})" if link else t('ban.none'), inline=False)
    embed.set_footer(text=t('ban.admin_note'))
    return embed


async def tempban_list_embed(bot, rows):
    embed = discord.Embed(
        title=t('ban.active_tempbans_title'), color=discord.Color.orange(), timestamp=discord.utils.utcnow(),
    )
    for _, user_id, _, banned_by, reason, _, unban_at, _ in rows[:10]:
        expires = f"**解封时间:** <t:{int(parse_unban_time(unban_at).timestamp())}:R>"
        try:
            user = await bot.fetch_user(user_id)
            moderator = await bot.fetch_user(banned_by)
            name = user.display_name
            details = f"**ID:** {user_id}\n**原因:** {reason}\n**管理员:** {moderator.display_name}"
        except discord.HTTPException:
            name = f"用户 {user_id}"
            details = f"**原因:** {reason}"
        embed.add_field(name=f"👤 {name}", value=f"{details}\n{expires}", inline=False)
    if len(rows) > 10:
        embed.set_footer(text=f"显示前10个，总共{len(rows)}个活跃临时封禁")
    return embed
