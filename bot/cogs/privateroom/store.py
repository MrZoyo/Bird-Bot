"""Product settings and artwork for the shared store message."""

import logging

import discord

from bot.utils.paths import project_path


COLORS = ('glacier', 'sunset', 'nebula')
ART = project_path('resources', 'images', 'shop')
BANNER = ART / 'gradient-roles.png'


def gradient_settings(conf: dict, role_config: dict) -> dict:
    """Keep the other product available if a deployment has incomplete settings."""
    raw = conf.get('gradient')
    if not isinstance(raw, dict) or raw.get('enabled') is not True:
        return {'enabled': False}
    ids = raw.get('role_ids', {})
    terms = {key: raw.get(key, default) for key, default in (
        ('price', 600), ('sponsor_price', 500), ('duration_days', 31),
    )}
    sponsor = raw.get('sponsor_role_id') or role_config.get('signature', {}).get('helper_role_id', 0)
    if (not isinstance(ids, dict) or set(ids) != set(COLORS)
            or any(not isinstance(n, int) or isinstance(n, bool) or n <= 0 for n in (*ids.values(), *terms.values()))
            or not isinstance(sponsor, int) or isinstance(sponsor, bool) or sponsor < 0 or sponsor in ids.values()
            or len(set(ids.values())) != len(COLORS)):
        logging.error("Gradient sales disabled: check privateroom.gradient role IDs, prices and duration")
        return {'enabled': False}
    return dict(enabled=True, role_ids=ids, sponsor_role_id=sponsor, **terms)


async def application_emojis(bot: discord.Client) -> dict[str, discord.Emoji]:
    """Provision missing app assets once. Do not edit guild emojis or replace existing art."""
    try:
        existing = {emoji.name: emoji for emoji in await bot.fetch_application_emojis()}
    except (OSError, discord.DiscordException):
        logging.warning("Could not load store application emojis, using text buttons", exc_info=True)
        return {}
    result = {}
    for key in COLORS:
        name = f'shop_{key}'
        try:
            result[key] = existing.get(name) or await bot.create_application_emoji(
                name=name, image=(ART / f'{key}-icon.png').read_bytes(),
            )
        except (OSError, discord.DiscordException):
            logging.warning("Could not create store emoji %s, using text label", name, exc_info=True)
    return result
