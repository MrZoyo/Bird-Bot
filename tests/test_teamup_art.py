import hashlib
import json
from types import SimpleNamespace

from PIL import Image

from bot.cogs import teamup_art
from bot.utils.paths import project_path


def test_sticker_archive_contains_intact_animations():
    folder = project_path('resources', 'images', 'teamup')
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    assert len(manifest) == 31
    for filename, meta in manifest.items():
        path = folder / filename
        assert hashlib.sha256(path.read_bytes()).hexdigest() == meta['sha256']
        with Image.open(path) as image:
            assert image.format == 'GIF'
            assert image.n_frames == meta['frames'] > 1


def test_sticker_selection_is_guild_local_and_stable_for_the_same_board(monkeypatch):
    guild = SimpleNamespace(stickers=[
        SimpleNamespace(name=name, available=available, url=f'https://media.discordapp.net/stickers/{i}.gif')
        for i, (name, available) in enumerate([('A', True), ('B', True), ('C', False), ('D', True)])
    ])
    monkeypatch.setattr(teamup_art, '_archived_names', lambda: {'A', 'B', 'C'})
    bot = SimpleNamespace(user=SimpleNamespace(avatar=SimpleNamespace(url='bot')))
    author = SimpleNamespace(guild=guild, avatar=SimpleNamespace(url='author'))
    choose = teamup_art.teamup_thumbnail
    assert {choose(bot, guild=guild, key=i) for i in range(50)} == {s.url for s in guild.stickers[:2]}
    first = choose(bot, guild=guild, key=123)
    guild.stickers.reverse()
    assert choose(bot, guild=guild, key=123) == first
    assert choose(bot, author) in {s.url for s in guild.stickers[-2:]}
    guild.stickers.clear()
    assert choose(bot, author) == 'author'
    author.avatar = None
    assert choose(bot, author) == 'bot'
    bot.user.avatar = None
    assert choose(bot, author) is None
