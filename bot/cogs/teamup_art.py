"""Use the guild's own archived artwork as Discord-hosted card thumbnails."""

import json
import logging
import random
from functools import lru_cache

from bot.utils.paths import project_path


@lru_cache(maxsize=1)
def _archived_names() -> frozenset[str]:
    folder = project_path('resources', 'images', 'teamup')
    try:
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        return frozenset(item['name'] for path, item in manifest.items() if (folder / path).is_file())
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        logging.warning("Team-up sticker archive unavailable, falling back to avatars")
        return frozenset()


def teamup_thumbnail(bot, author=None, *, guild=None, key=None) -> str | None:
    """Keep the same board snapshot stable. New invitations and prompts pick independently."""
    guild = guild or getattr(author, 'guild', None)
    urls = sorted(
        sticker.url for sticker in getattr(guild, 'stickers', ())
        if sticker.available and sticker.name in _archived_names()
        and sticker.url and sticker.url.endswith(('.gif', '.png'))
    )
    if urls:
        rng = random if key is None else random.Random(str(key))
        return rng.choice(urls)
    for user in (author, bot.user):
        url = getattr(getattr(user, 'avatar', None), 'url', None)
        if url:
            return url
    return None
