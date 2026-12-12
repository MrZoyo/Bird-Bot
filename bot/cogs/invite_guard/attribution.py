"""Resolve one batch of joins from the difference between two attribution snapshots."""

from __future__ import annotations

import logging

import discord

from bot.utils import fmt_guild, fmt_user
from bot.utils.invite_guard_db import InviteGuardDatabaseManager, InviteLinkRecord

from .links import InviteSnapshot
from .settings import InviteLeaderboardSettings


def invite_deltas(
    records: list[InviteLinkRecord], baseline: dict[str, InviteSnapshot],
) -> list[tuple[InviteLinkRecord, int]]:
    changes = []
    for record in records:
        previous = baseline.get(record.code)
        if previous is not None and record.uses > previous.uses:
            changes.append((record, record.uses - previous.uses))
    return changes


async def attribute_batch(
    db: InviteGuardDatabaseManager,
    batch: list[discord.Member],
    deltas: list[tuple[InviteLinkRecord, int]],
    settings: InviteLeaderboardSettings,
    now: str,
) -> None:
    guild = batch[0].guild
    member_ids = [member.id for member in batch]
    points = settings.reward_points_per_invite

    async def mark(status, *, allow, code=None, inviter_id=None):
        for member in batch:
            try:
                await db.set_member_attribution_status(
                    guild.id, member.id, status, code=code, inviter_id=inviter_id,
                    allow_reattribution=allow, now=now,
                )
            except Exception:
                logging.exception("[InviteLeaderboard] Failed to mark %s as %s in %s.",
                                  fmt_user(member), status, fmt_guild(guild))

    if not deltas:
        await mark('unknown', allow=settings.unknown_allow_reattribution)
        return

    total = sum(delta for _, delta in deltas)
    if len(batch) == len(deltas) == 1 and (total == 1 or not settings.require_single_delta_for_attribution):
        record, _ = deltas[0]
        if record.ignored:
            await mark('ignored', code=record.code, allow=True)
            return
        if record.inviter_id is None or record.inviter_id in member_ids:
            await mark('unknown', code=record.code, inviter_id=record.inviter_id,
                       allow=settings.unknown_allow_reattribution)
            return
    elif not (
        settings.pooled_attribution_enabled
        and total == len(batch)
        and all(not row.ignored and row.inviter_id is not None and row.inviter_id not in member_ids
                for row, _ in deltas)
    ):
        await mark('ambiguous', allow=settings.ambiguous_allow_reattribution)
        return

    if len(deltas) == 1:
        # A single matching code gives an exact inviter even for multiple joins.
        record, _ = deltas[0]
        for member in batch:
            try:
                counted = await db.attribute_member(
                    guild.id, member.id, record.inviter_id, record.code, now, reward_points_per_invite=points,
                )
                if counted:
                    logging.info("[InviteLeaderboard] Attributed %s to %s in %s.",
                                 fmt_user(member), fmt_user(record.inviter_id), fmt_guild(guild))
            except Exception:
                logging.exception("[InviteLeaderboard] Failed to attribute %s in %s.",
                                  fmt_user(member), fmt_guild(guild))
        return

    # Multiple codes establish totals per inviter but no specific member-to-code mapping.
    awards = [(row.inviter_id, row.code, delta) for row, delta in deltas]
    counted = await db.pool_attribute_members(
        guild.id, member_ids, awards, now, reward_points_per_invite=points,
    )
    if counted:
        logging.info("[InviteLeaderboard] Pooled %s joins in %s.", len(batch), fmt_guild(guild))
    else:
        await mark('ambiguous', allow=settings.ambiguous_allow_reattribution)
