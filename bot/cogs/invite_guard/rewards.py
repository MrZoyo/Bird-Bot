"""Deliver invitation rewards already committed with the attribution."""

import logging
from pathlib import Path

import discord

from bot.utils import fmt_guild, fmt_user
from bot.utils.i18n import t
from bot.utils.invite_guard_db import PendingInviteReward
from bot.utils.paths import image_path

from .leaderboard import panel_ids
from .views import REWARD_NOTIFICATION_ATTACHMENT_NAME, reward_view


_reward_image_warned = False


async def pay_pending_rewards(cog, settings):
    try:
        rewards = await cog.db.pending_rewards(settings.guild_id)
    except Exception:
        logging.exception("[InviteReward] Could not load pending rewards for %s.", fmt_guild(settings.guild_id))
        return

    for reward in rewards:
        try:
            await cog.shop_db.update_user_balance_with_record(
                reward.inviter_id, reward.points, "invite_reward", cog.bot.user.id, reward.note,
                idempotency_key=f"invite-reward:{reward.guild_id}:{reward.id}",
            )
            # A crash before this delete replays the same Shop key. A crash after
            # it can only lose the best-effort DM, never duplicate the payment.
            if not await cog.db.complete_reward(reward):
                continue
        except Exception:
            logging.exception("[InviteReward] Payment for %s in %s will be retried.",
                              fmt_user(reward.inviter_id), fmt_guild(reward.guild_id))
            continue

        logging.info("[InviteReward] Credited %s points to %s in %s.",
                     reward.points, fmt_user(reward.inviter_id), fmt_guild(reward.guild_id))
        try:
            guild = cog.bot.get_guild(reward.guild_id)
            if guild is None or not settings.reward_notification_enabled:
                continue
            await _notify_inviter(cog, guild, settings, reward)
        except Exception:
            logging.exception("[InviteReward] Could not notify %s in %s.",
                              fmt_user(reward.inviter_id), fmt_guild(reward.guild_id))


def reward_file(image_name: str) -> discord.File | None:
    """Normal and monthly rewards share one attachment name and a text fallback."""
    global _reward_image_warned
    path = image_path(Path(image_name).name)
    if path.is_file():
        return discord.File(path, filename=REWARD_NOTIFICATION_ATTACHMENT_NAME)

    if not _reward_image_warned:
        _reward_image_warned = True
        logging.warning("[InviteReward] Reward notification image %s is missing; sending text-only DMs.", path)
    return None


async def _notify_inviter(cog, guild, settings, reward: PendingInviteReward):
    channel_id, message_id = panel_ids(cog, settings)
    if not channel_id or not message_id:
        logging.debug("[InviteReward] Skipping reward DM to %s: no active leaderboard panel.",
                      fmt_user(reward.inviter_id))
        return

    user = cog.bot.get_user(reward.inviter_id)
    if user is None:
        try:
            user = await cog.bot.fetch_user(reward.inviter_id)
        except discord.NotFound:
            logging.warning("[InviteReward] Cannot send reward DM: user %s was not found.", fmt_user(reward.inviter_id))
            return
        except discord.HTTPException as e:
            logging.error("[InviteReward] Failed to fetch user %s for reward DM: %s", fmt_user(reward.inviter_id), e)
            return

    if reward.member_id is None:
        body = t('invite_guard.notification.body_pooled', count=reward.invite_count,
                 guild=guild.name, points=reward.points)
    else:
        body = t('invite_guard.notification.body', member=f"<@{reward.member_id}>",
                 guild=guild.name, points=reward.points)
    file = reward_file(settings.reward_notification_image)
    try:
        view = reward_view(
            body=body,
            footer=t('invite_guard.notification.footer', count=reward.total_invited_count),
            guild_id=guild.id,
            channel_id=channel_id,
            message_id=message_id,
            with_image=file is not None,
        )
        if file is not None:
            await user.send(view=view, file=file)
        else:
            await user.send(view=view)
        logging.info("[InviteReward] Sent reward notification DM to %s for %s.", fmt_user(user), fmt_guild(guild))
    except discord.Forbidden:
        logging.info("[InviteReward] Cannot send reward DM to %s (DMs disabled).", fmt_user(user))
    except discord.HTTPException as e:
        logging.error("[InviteReward] Failed to send reward DM to %s: %s", fmt_user(user), e)
    finally:
        if file is not None:
            file.close()
