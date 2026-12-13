import datetime

import discord
from discord import components, ui
from discord.ui import Button
from discord.utils import format_dt

from bot.utils.i18n import t


INLINE_SPACER_VALUE = "\u200b"


def add_lead_and_three_stat_fields(
    embed: discord.Embed,
    lead_label: str,
    lead_value: str,
    first_label: str,
    first_value: str,
    second_label: str,
    second_value: str,
    third_label: str,
    third_value: str,
) -> None:
    """Render one full-width lead field followed by three compact stat fields."""
    for label, value, inline in (
        (lead_label, lead_value, False),
        (first_label, first_value, True),
        (second_label, second_value, True),
        (third_label, third_value, True),
    ):
        embed.add_field(name=label, value=value or INLINE_SPACER_VALUE, inline=inline)


def format_participant_count(participant_count: int, empty_text: str) -> str:
    if int(participant_count or 0) <= 0:
        return empty_text
    return str(participant_count)


class GiveawayParticipationView(ui.View):
    def __init__(self, bot, giveaway_id, giveaway_channel_id):
        super().__init__(timeout=None)  # No interaction time limit
        self.bot = bot
        self.giveaway_id = giveaway_id
        self.giveaway_channel_id = int(giveaway_channel_id)
        self.message_id = None

        self.giveaway_join_button_label = t('giveaway.giveaway_join_button_label')
        self.giveaway_exit_button_label = t('giveaway.giveaway_exit_button_label')
        # buttons definition
        self.participate_button = Button(label=self.giveaway_join_button_label,
                                         style=components.ButtonStyle.primary,
                                         custom_id=f"participate_{str(self.giveaway_id)}")
        self.participate_button.callback = self.participate
        self.add_item(self.participate_button)

    def disable_all_buttons(self):
        for item in self.children:
            if isinstance(item, ui.Button):
                item.disabled = True

    def to_dict(self):
        return {
            'giveaway_id': self.giveaway_id,
            'giveaway_channel_id': self.giveaway_channel_id,
            'message_id': self.message_id,
        }

    async def participate(self, interaction: discord.Interaction):
        await self._change_participation(interaction, join=True)

    async def exit(self, interaction: discord.Interaction):
        await self._change_participation(interaction, join=False)

    async def _change_participation(self, interaction, *, join):
        if interaction.response.is_done():
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        cog = self.bot.get_cog('GiveawayCog')
        result = await cog.change_participation(self.giveaway_id, interaction.user.id, join=join)
        options = {}
        if result in {'joined', 'already_joined'}:
            button = ui.Button(label=self.giveaway_exit_button_label, style=discord.ButtonStyle.danger)
            button.callback = self.exit
            options["view"] = ui.View().add_item(button)
        messages = {
            'joined': t('giveaway.giveaway_joined_message'),
            'already_joined': t('giveaway.giveaway_already_joined_message'),
            'left': t('giveaway.giveaway_leave_message'),
            'ineligible': t('giveaway.giveaway_not_access_message'),
            'closed': t('giveaway.giveaway_end_message'),
        }
        await interaction.followup.send(messages[result], ephemeral=True, **options)
        if result in {'joined', 'left'}:
            await cog.refresh_participants(self.giveaway_id)


class GiveawayPanelView(GiveawayParticipationView):
    def __init__(
        self,
        bot,
        giveaway_id,
        giveaway_channel_id,
        *,
        record=None,
        participant_count=0,
        status="open",
        winners=None,
        disabled=False,
    ):
        super().__init__(bot, giveaway_id, giveaway_channel_id)
        self.participate_button.disabled = disabled
        self.record = None
        self.participant_count = participant_count
        self.status = status
        self.winners = winners or []

        self.giveaway_default_provider = t('giveaway.giveaway_default_provider')
        self.giveaway_embed_title_open = t('giveaway.giveaway_embed_title_open')
        self.giveaway_embed_end_label = t('giveaway.giveaway_embed_end_label')
        self.giveaway_embed_cancel_label = t('giveaway.giveaway_embed_cancel_label')
        self.giveaway_embed_earlyend_label = t('giveaway.giveaway_embed_earlyend_label')
        self.giveaway_embed_provider_title = t('giveaway.giveaway_embed_provider_title')
        self.giveaway_embed_timeend_title = t('giveaway.giveaway_embed_timeend_title')
        self.giveaway_embed_winner_number_title = t('giveaway.giveaway_embed_winner_number_title')
        self.giveaway_embed_participants_title = t('giveaway.giveaway_embed_participants_title')
        self.giveaway_embed_participants_text = t('giveaway.giveaway_embed_participants_text')
        self.giveaway_embed_description_title = t('giveaway.giveaway_embed_description_title')
        self.giveaway_embed_footer = t('giveaway.giveaway_embed_footer')
        self.giveaway_embed_winner_title = t('giveaway.giveaway_embed_winner_title')
        self.giveaway_requirement_title = t('giveaway.giveaway_requirement_title')
        self.giveaway_requirement_text = t('giveaway.giveaway_requirement_text')
        self.giveaway_no_requirement_text = t('giveaway.giveaway_no_requirement_text')

        if record is not None:
            self.populate_panel(
                record,
                participant_count=participant_count,
                status=status,
                winners=winners or [],
                disabled=disabled,
            )

    def populate_panel(
        self,
        record,
        *,
        participant_count=0,
        status="open",
        winners=None,
        disabled=False,
    ):
        winners = winners or []
        self.record = record
        self.participant_count = participant_count
        self.status = status
        self.winners = winners
        self.participate_button.disabled = disabled

    def format_embed(self):
        record = self.record or {}
        participant_count = self.participant_count
        winners = self.winners
        status = self.status

        embed = discord.Embed(
            title=self._build_title(record, status),
            color=self._status_color(status),
        )

        provider = record.get('provider') or self.giveaway_default_provider
        add_lead_and_three_stat_fields(
            embed,
            self.giveaway_embed_provider_title,
            provider,
            self.giveaway_embed_timeend_title,
            self._format_end_time(record),
            self.giveaway_embed_winner_number_title,
            str(record.get('winner_number', 1)),
            self.giveaway_embed_participants_title,
            format_participant_count(participant_count, self.giveaway_embed_participants_text),
        )

        embed.add_field(
            name=self.giveaway_requirement_title,
            value=self._format_requirements(record),
            inline=False,
        )
        description = record.get('description') or ""
        if description:
            embed.add_field(
                name=self.giveaway_embed_description_title,
                value=description,
                inline=False,
            )
        if winners:
            embed.add_field(
                name=self.giveaway_embed_winner_title,
                value=', '.join(winners),
                inline=False,
            )

        media_url = self._resolve_media_url(record)
        if media_url:
            embed.set_image(url=media_url)

        if self.bot.user.avatar:
            embed.set_thumbnail(url=self.bot.user.avatar.url)

        embed.set_footer(text=self.giveaway_embed_footer.format(giveaway_id=self.giveaway_id))
        return embed

    def _build_title(self, record, status):
        title = self.giveaway_embed_title_open.format(prizes=record.get('prizes', ''))
        if status == "cancelled":
            return self.giveaway_embed_cancel_label + title
        if status == "earlyended":
            return self.giveaway_embed_earlyend_label + title
        if status == "ended":
            return self.giveaway_embed_end_label + title
        return title

    def _status_color(self, status):
        if status == "cancelled":
            return discord.Color.orange()
        if status in {"earlyended", "ended"}:
            return discord.Color.red()
        return discord.Color.blue()

    def _resolve_media_url(self, record):
        # Reusing a CDN URL when editing exposes the same upload as a standalone
        # attachment too. Keep uploaded images bound to the embed by filename.
        image_filename = record.get('image_filename')
        if image_filename:
            return f"attachment://{image_filename}"
        return record.get('image_url') or None

    def _format_end_time(self, record):
        starttime = record.get('starttime')
        duration = int(record.get('duration') or 0)
        try:
            start = datetime.datetime.fromisoformat(starttime)
        except (TypeError, ValueError):
            start = datetime.datetime.now()
        return format_dt(start + datetime.timedelta(minutes=duration), style='R')

    def _format_requirements(self, record):
        reaction_req = int(record.get('reaction_req') or 0)
        message_req = int(record.get('message_req') or 0)
        timespent_req = int(record.get('timespent_req') or 0)
        if not any((reaction_req, message_req, timespent_req)):
            return self.giveaway_no_requirement_text
        return self.giveaway_requirement_text.format(
            reaction_req=reaction_req,
            message_req=message_req,
            timespent_req=timespent_req // 60,
        )


class GiveawayCheckParticipantView(ui.View):
    def __init__(self, giveaway_id, participant_ids):
        super().__init__()
        self.giveaway_id = giveaway_id
        self.participant_ids = participant_ids
        self.current_page = 0
        self.items_per_page = 50
        self.message = None

        self.previous_button = ui.Button(style=discord.ButtonStyle.blurple, label="Previous", disabled=True)
        self.next_button = ui.Button(style=discord.ButtonStyle.green,
                                     label="Next",
                                     disabled=len(participant_ids) <= self.items_per_page)

        self.previous_button.callback = self.previous_page
        self.next_button.callback = self.next_page

        self.add_item(self.previous_button)
        self.add_item(self.next_button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return True

    async def previous_page(self, interaction: discord.Interaction):
        await interaction.response.defer()
        self.current_page -= 1
        await self.update_buttons()
        await interaction.edit_original_response(embed=self.format_page(), view=self)

    async def next_page(self, interaction: discord.Interaction):
        await interaction.response.defer()
        self.current_page += 1
        await self.update_buttons()
        await interaction.edit_original_response(embed=self.format_page(), view=self)

    async def update_buttons(self):
        max_pages = self.get_max_pages()  # Ensure you calculate it fresh
        self.previous_button.disabled = self.current_page == 0
        self.next_button.disabled = self.current_page >= max_pages - 1
        if self.message:
            await self.message.edit(view=self)

    def get_max_pages(self):
        return (len(self.participant_ids) - 1) // self.items_per_page + 1

    def format_page(self):
        # Create an Embed object
        embed_title = f"Participants for Giveaway ID: {self.giveaway_id}"
        embed = discord.Embed(title=embed_title, color=discord.Color.blue())

        # Calculate the range of participants for the current page
        start_index = self.current_page * self.items_per_page
        end_index = start_index + self.items_per_page

        # Get the participants for the current page
        current_page_participants = self.participant_ids[start_index:end_index]

        message = ""

        # Add the participants to the Embed object
        for i, participant_id in enumerate(current_page_participants, start=start_index + 1):
            message += f"{i}. <@{participant_id}>\n"

        embed.description = message

        # Add the page number to the footer
        embed.set_footer(
            text=f"Page {self.current_page + 1}/{self.get_max_pages()} | Total Participants: {len(self.participant_ids)}")

        return embed
