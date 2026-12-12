"""Age, exemption and deletion rules for expired Discord invites."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

import discord

from bot.utils import config, fmt_channel, fmt_guild, fmt_user

from .links import as_aware_utc
from .settings import InviteCleanerSettings, normalize_invite_code


@dataclass
class InviteCleanupSummary:
    dry_run: bool
    scanned: int = 0
    deleted: int = 0
    would_delete: int = 0
    skipped_whitelist: int = 0
    skipped_young: int = 0
    skipped_missing_created_at: int = 0
    failed: int = 0

    @property
    def skipped_total(self) -> int:
        return self.skipped_whitelist + self.skipped_young + self.skipped_missing_created_at

    def log(self, source: str) -> None:
        logging.info(
            "[InviteCleaner] source=%s scanned=%s deleted=%s would_delete=%s skipped=%s failed=%s dry_run=%s",
            source, self.scanned, self.deleted, self.would_delete,
            self.skipped_total, self.failed, str(self.dry_run).lower(),
        )


async def clean_invites(
    bot, guild: discord.Guild, invites: list[discord.Invite], settings: InviteCleanerSettings,
    summary: InviteCleanupSummary, now: datetime | None,
) -> None:
    summary.scanned = len(invites)
    current_time = as_aware_utc(now or discord.utils.utcnow())
    for invite in invites:
        try:
            await _process_invite(bot, guild, invite, settings, summary, current_time)
        except Exception:
            summary.failed += 1
            logging.exception(
                "[InviteCleaner] Unexpected error while processing invite %s in %s",
                getattr(invite, "code", "unknown"), fmt_guild(guild),
            )


async def _process_invite(bot, guild, invite, settings, summary, now):
    created_at = getattr(invite, "created_at", None)
    if created_at is None:
        summary.skipped_missing_created_at += 1
        logging.debug("[InviteCleaner] Skipping invite %s because created_at is missing.",
                      getattr(invite, "code", "unknown"))
        return

    code = normalize_invite_code(getattr(invite, "code", ""))
    inviter = getattr(invite, "inviter", None)
    if code in settings.invite_code_whitelist or await _is_whitelisted_creator(bot, inviter, guild, settings):
        summary.skipped_whitelist += 1
        logging.debug("[InviteCleaner] Skipping whitelisted invite %s from %s.", code, fmt_user(inviter))
        return

    age = now - as_aware_utc(created_at)
    if age <= timedelta(days=settings.max_age_days):
        summary.skipped_young += 1
        return

    if summary.dry_run:
        summary.would_delete += 1
        action = "DRY RUN: would delete"
    else:
        try:
            await invite.delete(reason=_audit_reason(settings))
        except discord.Forbidden:
            summary.failed += 1
            logging.error(
                "[InviteCleaner] Cannot delete invite %s. The bot needs permission to delete invites; "
                "usually Manage Guild / Manage Server or the relevant channel Manage Channels permission is required.",
                code,
            )
            return
        except discord.NotFound:
            logging.debug("[InviteCleaner] Invite %s was already gone before deletion.", code)
            return
        except discord.HTTPException as e:
            summary.failed += 1
            logging.error("[InviteCleaner] Failed to delete invite %s: %s", code, e)
            return
        summary.deleted += 1
        action = "Deleted"

    logging.info(
        "[InviteCleaner] %s invite %s created_by=%s age_days=%.2f uses=%s max_age=%s",
        action, code, fmt_user(inviter), age.total_seconds() / 86400,
        getattr(invite, "uses", None), getattr(invite, "max_age", None),
    )


def _audit_reason(settings: InviteCleanerSettings) -> str:
    try:
        return settings.audit_reason.format(max_age_days=settings.max_age_days)
    except (KeyError, IndexError, ValueError):
        return settings.audit_reason


async def _is_whitelisted_creator(
    bot,
    inviter: discord.User | discord.Member | None,
    guild: discord.Guild,
    settings: InviteCleanerSettings,
) -> bool:
    if inviter is None:
        return False

    inviter_id = getattr(inviter, "id", None)
    if inviter_id in settings.invite_creator_whitelist:
        return True

    try:
        if await bot.is_owner(inviter):
            return True
    except Exception as e:
        logging.debug("[InviteCleaner] Could not check bot owner for %s: %s", fmt_user(inviter), e)

    member = inviter if isinstance(inviter, discord.Member) else guild.get_member(inviter_id)
    if member is None and inviter_id is not None:
        try:
            member = await guild.fetch_member(inviter_id)
        except discord.NotFound:
            return False
        except discord.Forbidden:
            logging.debug(
                "[InviteCleaner] Cannot fetch invite creator %s for admin whitelist check.",
                fmt_user(inviter),
            )
            return False
        except discord.HTTPException as e:
            logging.debug(
                "[InviteCleaner] Failed to fetch invite creator %s for admin whitelist check: %s",
                fmt_user(inviter),
                e,
            )
            return False

    if member is None:
        return False

    permissions = getattr(member, "guild_permissions", None)
    if getattr(permissions, "administrator", False):
        return True

    return _member_has_admin_channel_access(bot, member)


def _member_has_admin_channel_access(bot, member: discord.Member) -> bool:
    admin_channel_id = config.get_config('main').get('admin_channel_id')
    if not admin_channel_id:
        return False

    channel = bot.get_channel(admin_channel_id)
    if channel is None:
        logging.debug(
            "[InviteCleaner] Admin channel %s is not cached; invite creator admin-channel whitelist skipped.",
            fmt_channel(admin_channel_id),
        )
        return False

    permissions_for = getattr(channel, "permissions_for", None)
    if permissions_for is None:
        return False

    return bool(getattr(permissions_for(member), "view_channel", False))
