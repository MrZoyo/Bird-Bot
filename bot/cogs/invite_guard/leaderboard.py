"""Filter ranked accounts, assemble the panel and publish it to Discord."""

import logging

import discord

from bot.utils import fmt_channel, fmt_user
from bot.utils.components_v2 import clear_legacy_message_payload
from bot.utils.i18n import t
from bot.utils.invite_months import month_key, shift_month

from .settings import InviteLeaderboardSettings
from .views import leaderboard_body, leaderboard_view


def panel_ids(cog, settings: InviteLeaderboardSettings) -> tuple[int | None, int | None]:
    """The most recently created panel takes precedence over file defaults."""
    return (
        cog._runtime_leaderboard_channel_id or settings.channel_id,
        cog._runtime_leaderboard_message_id or settings.message_id,
    )


async def human_rows(bot, guild_id, candidates, limit, *, strict=False):
    """Defer monthly settlement on lookup failure. Ordinary refreshes can skip a row."""
    guild = bot.get_guild(guild_id)
    rows = []
    for row in candidates:
        user_id = row['user_id']
        user = (guild.get_member(user_id) if guild else None) or bot.get_user(user_id)
        if user is None:
            try:
                # A departed member may still be a valid human inviter.
                user = await bot.fetch_user(user_id)
            except discord.NotFound:
                continue
            except discord.HTTPException as e:
                logging.warning(
                    "[InviteLeaderboard] Skipping unresolved account %s for this refresh: %s",
                    fmt_user(user_id),
                    e,
                )
                if strict:
                    raise
                continue
        if user.bot:
            continue
        rows.append(row)
        if len(rows) == limit:
            break
    return rows


async def build_view(bot, settings: InviteLeaderboardSettings, candidates, monthly_db) -> discord.ui.LayoutView:
    totals = await human_rows(bot, settings.guild_id, candidates, settings.top_n)
    now = discord.utils.utcnow()
    subtitle = t('invite_guard.leaderboard.updated_at', time=discord.utils.format_dt(now, style='R'))
    if not settings.monthly_enabled:
        return leaderboard_view(bot, subtitle, leaderboard_body(totals), f"-# {t('invite_guard.leaderboard.footer')}")

    key = month_key(now, settings.monthly_timezone)
    monthly = await monthly_db.get_leaderboard(settings.guild_id, key, settings.monthly_timezone)
    monthly_rows = await human_rows(bot, settings.guild_id, monthly, 10)
    previous = shift_month(key, -1)
    champion = await monthly_db.get_champion(settings.guild_id, previous)
    champion_user = f"<@{champion['user_id']}>" if champion else t('invite_guard.monthly.no_champion')
    subtitle += '　｜　' + t('invite_guard.monthly.champion', month=int(previous[-2:]), user=champion_user)
    return leaderboard_view(
        bot, subtitle, t('invite_guard.monthly.total_title') + '\n' + leaderboard_body(totals),
        t('invite_guard.monthly.footer', timezone=settings.monthly_timezone),
        monthly_body=t('invite_guard.monthly.title', month=int(key[-2:])) + '\n' + leaderboard_body(monthly_rows),
    )


async def message_channel(bot, channel_id: int):
    channel = bot.get_channel(channel_id)
    if channel is not None:
        return channel
    try:
        return await bot.fetch_channel(channel_id)
    except discord.NotFound:
        logging.warning("[InviteLeaderboard] Leaderboard channel %s was not found.", fmt_channel(channel_id))
    except discord.Forbidden:
        logging.error("[InviteLeaderboard] No permission to fetch leaderboard channel %s.", fmt_channel(channel_id))
    except discord.HTTPException as e:
        logging.error("[InviteLeaderboard] Failed to fetch leaderboard channel %s: %s", fmt_channel(channel_id), e)
    return None


async def publish(channel, message_id: int | None, view: discord.ui.LayoutView) -> int | None:
    """Replace a missing panel, preserving the existing one on transient failures."""
    mentions = discord.AllowedMentions.none()
    if message_id:
        try:
            message = await channel.fetch_message(message_id)
            await message.edit(view=view, allowed_mentions=mentions, **clear_legacy_message_payload())
            return message.id
        except discord.NotFound:
            logging.warning(
                "[InviteLeaderboard] Configured message %s was not found in %s; creating a new one.",
                message_id, fmt_channel(channel),
            )
        except discord.Forbidden:
            logging.error("[InviteLeaderboard] No permission to edit leaderboard message %s in %s.",
                          message_id, fmt_channel(channel))
            return None
        except discord.HTTPException as e:
            logging.error("[InviteLeaderboard] Failed to edit leaderboard message %s in %s: %s",
                          message_id, fmt_channel(channel), e)
            return None

    try:
        message = await channel.send(view=view, allowed_mentions=mentions)
        logging.warning(
            "[InviteLeaderboard] Created leaderboard message %s in %s. Save it as invite_guard.leaderboard_message_id.",
            message.id, fmt_channel(channel),
        )
        return message.id
    except discord.Forbidden:
        logging.error("[InviteLeaderboard] No permission to send leaderboard message in %s.", fmt_channel(channel))
    except discord.HTTPException as e:
        logging.error("[InviteLeaderboard] Failed to send leaderboard message in %s: %s", fmt_channel(channel), e)
    return None
