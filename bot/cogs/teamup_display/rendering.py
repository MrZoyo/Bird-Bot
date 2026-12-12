"""Pack complete team-up entries into Discord Components V2 messages."""

from collections import Counter
from dataclasses import dataclass

import discord

from bot.utils.i18n import t

MAX_TEAMS = 10
MAX_COMPONENTS = 40
MAX_TEXT = 4000


def text_length(text: str) -> int:
    return len(text.encode('utf-16-le')) // 2


@dataclass(frozen=True)
class Entry:
    game: str
    text: str
    url: str


def _header(summary: str, page: int, total: int) -> str:
    title = t('teamup_display.messages.display_title')
    if total > 1:
        title += f'　·　{page}/{total}'
    return f'## {title}\n{summary}'


def _panel(title: str, thumbnail: str | None, color: int) -> discord.ui.Container:
    if thumbnail:
        header = discord.ui.Section(title, accessory=discord.ui.Thumbnail(thumbnail))
    else:
        header = discord.ui.TextDisplay(title)
    return discord.ui.Container(header, accent_color=color)


def _finish(panel: discord.ui.Container, footer: str) -> discord.ui.LayoutView:
    panel.add_item(discord.ui.Separator())
    panel.add_item(discord.ui.TextDisplay(footer))
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(panel)
    if view.total_children_count > MAX_COMPONENTS or sum(
        text_length(item.content) for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay)
    ) > MAX_TEXT:
        raise ValueError('Team-up board exceeds Discord message limits')
    return view


def build_pages(entries: list[Entry], *, color: int, thumbnail: str | None,
                create_url: str | None) -> list[discord.ui.LayoutView]:
    footer = '-# ' + t('teamup_display.messages.footer_text')
    if not entries:
        header = _header(t('teamup_display.messages.no_teamup_message'), 1, 1)
        panel = _panel(header, thumbnail, color)
        panel.add_item(discord.ui.Separator())
        body = t('teamup_display.messages.empty_body')
        if create_url:
            create = discord.ui.Button(
                style=discord.ButtonStyle.link, label=t('teamup_display.messages.create_room'), url=create_url,
            )
            panel.add_item(discord.ui.Section(body, accessory=create))
        else:
            panel.add_item(discord.ui.TextDisplay(body))
        return [_finish(panel, footer)]

    counts = Counter(entry.game for entry in entries)
    headings = {game: t('teamup_display.messages.game_heading', game=game, count=count)
                for game, count in counts.items()}
    summary = t('teamup_display.messages.recruiting', count=len(entries))
    # A header with a thumbnail is Section + TextDisplay + Thumbnail. Also reserve
    # the outer Container, footer separator and footer text, and worst-case page digits.
    fixed_components = 6 if thumbnail else 4
    fixed_text = text_length(_header(summary, len(entries), len(entries))) + text_length(footer)
    chunks: list[list[Entry]] = [[]]
    components, length = fixed_components, fixed_text
    for entry in entries:
        # Keep each Section, its TextDisplay and link button together. Each group
        # begins with a separator and heading, repeated after every page break.
        starts_group = not chunks[-1] or chunks[-1][-1].game != entry.game
        group_length = text_length(headings[entry.game])
        line_length = text_length(entry.text)
        if chunks[-1] and (
            len(chunks[-1]) >= MAX_TEAMS
            or components + 3 + (2 if starts_group else 0) > MAX_COMPONENTS
            or length + line_length + (group_length if starts_group else 0) > MAX_TEXT
        ):
            chunks.append([])
            components, length = fixed_components, fixed_text
            starts_group = True
        components += 3 + (2 if starts_group else 0)
        length += line_length + (group_length if starts_group else 0)
        chunks[-1].append(entry)

    pages = []
    for index, chunk in enumerate(chunks, 1):
        panel = _panel(_header(summary, index, len(chunks)), thumbnail, color)
        previous = None
        for entry in chunk:
            if entry.game != previous:
                panel.add_item(discord.ui.Separator())
                panel.add_item(discord.ui.TextDisplay(headings[entry.game]))
                previous = entry.game
            join = discord.ui.Button(style=discord.ButtonStyle.link,
                                     label=t('teamup_display.messages.join'), url=entry.url)
            panel.add_item(discord.ui.Section(entry.text, accessory=join))
        pages.append(_finish(panel, footer))
    return pages
