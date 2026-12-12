"""Parse InviteGuard options and their historical environment aliases."""

import os
from dataclasses import dataclass, field
from typing import Any


DEFAULT_MAX_AGE_DAYS = 3
DEFAULT_INTERVAL_HOURS = 24
DEFAULT_AUDIT_REASON = "Auto cleanup: invite older than {max_age_days} days"
DEFAULT_LEADERBOARD_INTERVAL_MINUTES = 5
DEFAULT_LEADERBOARD_TOP_N = 15
DEFAULT_INVITE_REWARD_POINTS = 60
DEFAULT_POOLED_ATTRIBUTION_ENABLED = True
DEFAULT_ATTRIBUTION_BATCH_WINDOW_SECONDS = 2
DEFAULT_REWARD_NOTIFICATION_IMAGE = "invite_reward.png"


@dataclass(frozen=True)
class InviteCleanerSettings:
    enabled: bool = True
    guild_id: int | None = None
    max_age_days: int = DEFAULT_MAX_AGE_DAYS
    interval_hours: int = DEFAULT_INTERVAL_HOURS
    dry_run: bool = False
    invite_code_whitelist: frozenset[str] = field(default_factory=frozenset)
    invite_creator_whitelist: frozenset[int] = field(default_factory=frozenset)
    audit_reason: str = DEFAULT_AUDIT_REASON


@dataclass(frozen=True)
class InviteLeaderboardSettings:
    enabled: bool = True
    guild_id: int | None = None
    channel_id: int | None = None
    message_id: int | None = None
    interval_minutes: int = DEFAULT_LEADERBOARD_INTERVAL_MINUTES
    top_n: int = DEFAULT_LEADERBOARD_TOP_N
    ignored_codes: frozenset[str] = field(default_factory=frozenset)
    ignored_inviter_ids: frozenset[int] = field(default_factory=frozenset)
    unknown_allow_reattribution: bool = True
    ambiguous_allow_reattribution: bool = True
    require_single_delta_for_attribution: bool = True
    reward_points_per_invite: int = DEFAULT_INVITE_REWARD_POINTS
    pooled_attribution_enabled: bool = DEFAULT_POOLED_ATTRIBUTION_ENABLED
    attribution_batch_window_seconds: float = DEFAULT_ATTRIBUTION_BATCH_WINDOW_SECONDS
    reward_notification_enabled: bool = True
    reward_notification_image: str = DEFAULT_REWARD_NOTIFICATION_IMAGE
    monthly_enabled: bool = True
    monthly_timezone: str = 'Europe/Berlin'


def _value(data: dict, key: str, alias: str | None = None):
    # YAML always wins, even for an explicit false, null or zero.
    alias = alias or f"INVITE_{key.upper()}"
    for source in (data, os.environ):
        for name in (key, alias):
            if name in source:
                return source[name]
    return None


def _coerce_bool(value: Any, *, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "on"}:
            return True
        if normalized in {"0", "false", "no", "n", "off"}:
            return False
    return default


def coerce_int(value: Any) -> int | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _bounded_int(value: Any, default: int, minimum: int = 1) -> int:
    number = coerce_int(value)
    return default if number is None else max(minimum, number)


def _batch_window(value) -> float:
    if isinstance(value, bool):
        return DEFAULT_ATTRIBUTION_BATCH_WINDOW_SECONDS
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return DEFAULT_ATTRIBUTION_BATCH_WINDOW_SECONDS


def _coerce_code_set(value: Any) -> frozenset[str]:
    return frozenset(
        code
        for code in (normalize_invite_code(item) for item in _iter_config_values(value))
        if code
    )


def _coerce_int_set(value: Any) -> frozenset[int]:
    ids = set()
    for item in _iter_config_values(value):
        user_id = coerce_int(item)
        if user_id is not None:
            ids.add(user_id)
    return frozenset(ids)


def _iter_config_values(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(',')]
    if isinstance(value, list | tuple | set | frozenset):
        return list(value)
    return [value]


def normalize_invite_code(value: Any) -> str:
    code = str(value or "").strip()
    if not code:
        return ""
    code = code.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    if "/" in code:
        code = code.rsplit("/", 1)[-1]
    return code.strip()


def cleaner_settings(raw: dict, guild_id: int | None) -> InviteCleanerSettings:
    age = _value(raw, 'max_age_days', 'INVITE_CLEANER_MAX_AGE_DAYS')
    interval = _value(raw, 'interval_hours', 'INVITE_CLEANER_INTERVAL_HOURS')
    reason = _value(raw, 'audit_reason', 'INVITE_CLEANER_AUDIT_REASON')
    return InviteCleanerSettings(
        enabled=_coerce_bool(_value(raw, 'enabled', 'INVITE_CLEANER_ENABLED')),
        guild_id=coerce_int(guild_id),
        max_age_days=_bounded_int(age, DEFAULT_MAX_AGE_DAYS),
        interval_hours=_bounded_int(interval, DEFAULT_INTERVAL_HOURS),
        dry_run=_coerce_bool(_value(raw, 'dry_run', 'INVITE_CLEANER_DRY_RUN'), default=False),
        invite_code_whitelist=_coerce_code_set(_value(raw, 'invite_code_whitelist', 'INVITE_CODE_WHITELIST')),
        invite_creator_whitelist=_coerce_int_set(_value(raw, 'invite_creator_whitelist', 'INVITE_CREATOR_WHITELIST')),
        audit_reason=str(reason or DEFAULT_AUDIT_REASON),
    )


def leaderboard_settings(raw: dict, cleaner: InviteCleanerSettings) -> InviteLeaderboardSettings:
    interval = _value(raw, 'leaderboard_interval_minutes')
    top_n = _value(raw, 'leaderboard_top_n')
    points = _value(raw, 'reward_points_per_invite')
    return InviteLeaderboardSettings(
        enabled=_coerce_bool(_value(raw, 'leaderboard_enabled')),
        guild_id=cleaner.guild_id,
        channel_id=coerce_int(_value(raw, 'leaderboard_channel_id')),
        message_id=coerce_int(_value(raw, 'leaderboard_message_id')),
        interval_minutes=_bounded_int(interval, DEFAULT_LEADERBOARD_INTERVAL_MINUTES),
        top_n=_bounded_int(top_n, DEFAULT_LEADERBOARD_TOP_N),
        monthly_enabled=_coerce_bool(raw.get('monthly_enabled')),
        monthly_timezone=str(raw.get('monthly_timezone') or 'Europe/Berlin'),
        ignored_codes=cleaner.invite_code_whitelist | _coerce_code_set(_value(raw, 'ignored_codes')),
        ignored_inviter_ids=_coerce_int_set(_value(raw, 'ignored_inviter_ids')),
        unknown_allow_reattribution=_coerce_bool(_value(raw, 'unknown_allow_reattribution')),
        ambiguous_allow_reattribution=_coerce_bool(_value(raw, 'ambiguous_allow_reattribution')),
        require_single_delta_for_attribution=_coerce_bool(_value(raw, 'require_single_delta_for_attribution')),
        reward_points_per_invite=_bounded_int(points, DEFAULT_INVITE_REWARD_POINTS, minimum=0),
        pooled_attribution_enabled=_coerce_bool(
            _value(raw, 'pooled_attribution_enabled'), default=DEFAULT_POOLED_ATTRIBUTION_ENABLED,
        ),
        attribution_batch_window_seconds=_batch_window(_value(raw, 'attribution_batch_window_seconds')),
        reward_notification_enabled=_coerce_bool(_value(raw, 'reward_notification_enabled')),
        reward_notification_image=str(_value(raw, 'reward_notification_image') or DEFAULT_REWARD_NOTIFICATION_IMAGE),
    )
