"""Product settings and artwork for the shared store message."""

import logging
from collections.abc import Iterable
from pathlib import Path

import discord

from bot.utils.paths import project_path


COLORS = ('glacier', 'sunset', 'nebula')
FOUR_COLORS = (*COLORS, 'firefly')
ART = project_path('resources', 'images', 'shop')
BANNER = ART / 'gradient-roles.png'
FOUR_COLOR_BANNER = ART / 'gradient-roles-4.png'


def gradient_banner(gradient: dict) -> Path:
    return FOUR_COLOR_BANNER if 'firefly' in gradient['role_ids'] else BANNER


def valid_role_ids(ids: dict, sponsor: int | None) -> bool:
    """Only allow the role sets represented by the shop artwork."""
    return (isinstance(ids, dict)
            and ids.keys() in (set(COLORS), set(FOUR_COLORS))
            and all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in ids.values())
            and len(set(ids.values())) == len(ids) and sponsor not in ids.values())


def gradient_settings(conf: dict, role_config: dict) -> dict:
    """Keep the other product available if a deployment has incomplete settings."""
    raw = conf.get('gradient')
    if not isinstance(raw, dict) or raw.get('enabled') is not True:
        return {'enabled': False}
    ids = raw.get('role_ids', {})
    if isinstance(ids, dict) and type(ids.get('firefly')) is int and ids['firefly'] == 0:
        ids = {key: value for key, value in ids.items() if key != 'firefly'}
    terms = {key: raw.get(key, default) for key, default in (
        ('price', 600), ('sponsor_price', 500), ('duration_days', 31),
    )}
    sponsor = raw.get('sponsor_role_id') or role_config.get('signature', {}).get('helper_role_id', 0)
    if (not valid_role_ids(ids, sponsor)
            or any(not isinstance(n, int) or isinstance(n, bool) or n <= 0 for n in terms.values())
            or not isinstance(sponsor, int) or isinstance(sponsor, bool) or sponsor < 0):
        logging.error("Gradient sales disabled: check privateroom.gradient role IDs, prices and duration")
        return {'enabled': False}
    # Keep buttons in artwork order even when YAML keys are rearranged.
    ordered = {key: ids[key] for key in FOUR_COLORS if key in ids}
    return dict(enabled=True, role_ids=ordered, sponsor_role_id=sponsor, **terms)


async def application_emojis(bot: discord.Client, colors: Iterable[str] = COLORS) -> dict[str, discord.Emoji]:
    """Provision missing app assets once. Do not edit guild emojis or replace existing art."""
    try:
        existing = {emoji.name: emoji for emoji in await bot.fetch_application_emojis()}
    except (OSError, discord.DiscordException):
        logging.warning("Could not load store application emojis, using text buttons", exc_info=True)
        return {}
    result = {}
    for key in colors:
        name = f'shop_{key}'
        try:
            result[key] = existing.get(name) or await bot.create_application_emoji(
                name=name, image=(ART / f'{key}-icon.png').read_bytes(),
            )
        except (OSError, discord.DiscordException):
            logging.warning("Could not create store emoji %s, using text label", name, exc_info=True)
    return result
