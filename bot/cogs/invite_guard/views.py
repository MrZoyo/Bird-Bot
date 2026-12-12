"""Components V2 layouts shared by lifetime and monthly invitation features."""

from typing import Any

import discord

from bot.utils.i18n import t


REWARD_NOTIFICATION_ATTACHMENT_NAME = "invite_reward.png"
LEADERBOARD_PANEL_COLOR = 0x7C3AED


def leaderboard_body(rows) -> str:
    return '\n'.join(
        t('invite_guard.leaderboard.entry', badge=_leaderboard_badge(rank),
          user=f"<@{row['user_id']}>", count=row['total_count'])
        for rank, row in enumerate(rows, 1)
    ) or t('invite_guard.leaderboard.empty')


def _leaderboard_badge(rank: int) -> str:
    return {
        1: "🥇",
        2: "🥈",
        3: "🥉",
    }.get(rank, f"🔹 #{rank:02d}")


def leaderboard_view(bot, subtitle, total_body, footer, *, monthly_body=None) -> discord.ui.LayoutView:
    avatar = getattr(getattr(bot, "user", None), "display_avatar", None)
    url = getattr(avatar, "url", None)
    total = (
        discord.ui.Section(total_body, accessory=discord.ui.Thumbnail(str(url)))
        if url else discord.ui.TextDisplay(total_body)
    )
    items: list[discord.ui.Item] = [
        discord.ui.TextDisplay(f"### {t('invite_guard.leaderboard.title')}\n{subtitle}"),
        discord.ui.Separator(),
        total,
        discord.ui.Separator(),
    ]
    if monthly_body is not None:
        items.extend([discord.ui.TextDisplay(monthly_body), discord.ui.Separator()])
    items.append(discord.ui.TextDisplay(footer))
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*items, accent_color=LEADERBOARD_PANEL_COLOR))
    return view


def reward_view(
    *, body: str, footer: str, guild_id: int, channel_id: int, message_id: int,
    with_image: bool, title: str | None = None,
) -> discord.ui.LayoutView:
    title = title or t('invite_guard.notification.title')
    items: list[discord.ui.Item] = [discord.ui.TextDisplay(f"### {title}\n{body}")]
    if with_image:
        gallery = discord.ui.MediaGallery()
        gallery.add_item(media=f"attachment://{REWARD_NOTIFICATION_ATTACHMENT_NAME}")
        items.extend([discord.ui.Separator(), gallery])
    items.extend([discord.ui.Separator(), discord.ui.TextDisplay(f"-# {footer}")])

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*items, accent_color=LEADERBOARD_PANEL_COLOR))
    view.add_item(discord.ui.ActionRow(
        discord.ui.Button(
            label=t('invite_guard.notification.leaderboard_button'),
            style=discord.ButtonStyle.link,
            url=f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}",
        )
    ))
    return view


def format_user_record(record: dict[str, Any]) -> str:
    return t(
        'invite_guard.messages.user_summary',
        user=f"<@{record['user_id']}>",
        invited_count=record['invited_count'],
        pooled_count=record['pooled_count'],
        invited_by=_fmt_user_id(record['invited_by_user_id']),
        invited_by_code=record['invited_by_code'] or t('invite_guard.labels.none'),
        attribution_status=record['attribution_status'],
        attribution_locked=record['attribution_locked'],
        allow_reattribution=record['allow_reattribution'],
        join_count=record['join_count'],
        leave_count=record['leave_count'],
        last_joined_at=record['last_joined_at'] or t('invite_guard.labels.none'),
        last_left_at=record['last_left_at'] or t('invite_guard.labels.none'),
    )


def _fmt_user_id(user_id: int | None) -> str:
    if user_id is None:
        return "unknown"
    return f"<@{user_id}> ({user_id})"
