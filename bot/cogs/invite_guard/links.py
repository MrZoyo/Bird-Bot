"""Normalize Discord invite data for storage and in-memory usage comparisons."""

from dataclasses import dataclass
from datetime import datetime, timezone

import discord

from bot.utils.invite_guard_db import InviteLinkRecord

from .settings import InviteLeaderboardSettings, coerce_int, normalize_invite_code


@dataclass(frozen=True)
class InviteSnapshot:
    code: str
    uses: int
    inviter_id: int | None
    ignored: bool

    @classmethod
    def from_record(cls, record: InviteLinkRecord):
        return cls(record.code, record.uses, record.inviter_id, record.ignored)


def as_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def invite_record(
    guild_id: int, invite: discord.Invite, settings: InviteLeaderboardSettings,
) -> InviteLinkRecord | None:
    code = normalize_invite_code(getattr(invite, "code", ""))
    if not code:
        return None

    inviter_id = getattr(getattr(invite, "inviter", None), "id", None)
    created = getattr(invite, "created_at", None)
    return InviteLinkRecord(
        guild_id=guild_id,
        code=code,
        channel_id=getattr(getattr(invite, "channel", None), "id", None),
        inviter_id=inviter_id,
        created_at=as_aware_utc(created).isoformat() if created is not None else None,
        max_age=coerce_int(getattr(invite, "max_age", None)),
        max_uses=coerce_int(getattr(invite, "max_uses", None)),
        uses=max(0, coerce_int(getattr(invite, "uses", 0)) or 0),
        temporary=bool(getattr(invite, "temporary", False)),
        ignored=code in settings.ignored_codes or inviter_id in settings.ignored_inviter_ids,
    )


def invite_records(
    guild_id: int, invites: list[discord.Invite], settings: InviteLeaderboardSettings,
) -> list[InviteLinkRecord]:
    return [record for invite in invites if (record := invite_record(guild_id, invite, settings)) is not None]
