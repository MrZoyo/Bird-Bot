import logging

import discord

from bot.utils.i18n import t
from bot.utils.modal_helpers import add_labeled_text_input


async def _ticket_thread(interaction: discord.Interaction, thread_id: int) -> discord.Thread | None:
    """Discord can provide the thread on the interaction before the guild cache catches up."""
    channel = interaction.channel
    if isinstance(channel, discord.Thread) and channel.id == thread_id:
        return channel
    thread = interaction.guild.get_thread(thread_id) if interaction.guild else None
    if thread is None:
        await interaction.response.send_message(t('tickets.messages.ticket_thread_not_found'), ephemeral=True)
    return thread


class TicketConfirmModal(discord.ui.Modal):
    def __init__(self, cog, type_name: str):
        super().__init__(title=t('tickets.messages.ticket_modal_confirm_title').format(type_name=type_name))
        self.cog = cog
        self.type_name = type_name

        self.confirm_input = add_labeled_text_input(
            self,
            t('tickets.messages.ticket_modal_confirm_label').format(type_name=type_name),
            placeholder=t('tickets.messages.ticket_modal_confirm_placeholder'),
            max_length=10,
            required=True
        )

    async def on_submit(self, interaction: discord.Interaction):
        if self.confirm_input.value.lower() != "yes":
            await interaction.response.send_message(
                t('tickets.messages.ticket_confirmation_failed'),
                ephemeral=True
            )
            return

        # Acknowledge the interaction immediately to prevent timeout
        await interaction.response.defer(ephemeral=True)

        # Create the ticket thread
        await self.cog.service.create(interaction, self.type_name)


class AddUserModal(discord.ui.Modal):
    def __init__(self, cog, thread_id: int):
        super().__init__(title=t('tickets.messages.add_user_modal_title'))
        self.cog = cog
        self.thread_id = thread_id

        self.user_input = add_labeled_text_input(
            self,
            t('tickets.messages.add_user_modal_label'),
            placeholder=t('tickets.messages.add_user_modal_placeholder'),
            max_length=20,
            required=True
        )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            thread = await _ticket_thread(interaction, self.thread_id)
            if thread is None:
                return
            user_id = int(self.user_input.value)
            user = interaction.guild.get_member(user_id)

            if not user:
                await interaction.response.send_message(
                    t('tickets.messages.add_user_not_found'),
                    ephemeral=True
                )
                return

            await self.cog.service.add_member(interaction, user, panel_thread=thread)
        except ValueError:
            await interaction.response.send_message(
                t('tickets.messages.add_user_invalid_id'),
                ephemeral=True
            )
        except Exception as e:
            logging.error(f"Error in AddUserModal: {e}")
            await interaction.response.send_message(
                t('tickets.messages.add_user_error').format(error=str(e)),
                ephemeral=True
            )


class CloseTicketModal(discord.ui.Modal):
    def __init__(self, cog, thread_id: int):
        super().__init__(title=t('tickets.messages.close_modal_title'))
        self.cog = cog
        self.thread_id = thread_id

        self.reason_input = add_labeled_text_input(
            self,
            t('tickets.messages.close_modal_label'),
            placeholder=t('tickets.messages.close_modal_placeholder'),
            style=discord.TextStyle.paragraph,
            max_length=500,
            required=True
        )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            thread = await _ticket_thread(interaction, self.thread_id)
            if thread is not None:
                await self.cog.service.close(interaction, self.reason_input.value, panel_thread=thread)
        except Exception as e:
            logging.error(f"Error in CloseTicketModal: {e}")
            # Try to respond if we haven't already
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        t('tickets.messages.ticket_close_error'),
                        ephemeral=True
                    )
                else:
                    await interaction.followup.send(
                        t('tickets.messages.ticket_close_error'),
                        ephemeral=True
                    )
            except discord.HTTPException:
                pass  # Give up if both fail


class TicketTypeModal(discord.ui.Modal):
    def __init__(self, cog, edit_type=None):
        title = t('tickets.messages.ticket_type_modal_edit_title').format(type_name=edit_type) if edit_type else t('tickets.messages.ticket_type_modal_title')
        super().__init__(title=title)
        self.cog = cog
        self.edit_type = edit_type

        # Pre-fill if editing
        self.snapshot = cog.ticket_types.get(edit_type)
        existing_data = self.snapshot or {}

        self.type_name = add_labeled_text_input(
            self,
            t('tickets.messages.ticket_type_name_label'),
            placeholder=t('tickets.messages.ticket_type_name_placeholder'),
            default=(edit_type or "")[:50],  # Ensure default doesn't exceed max_length
            required=True,
            max_length=50
        )

        self.description = add_labeled_text_input(
            self,
            t('tickets.messages.ticket_type_description_label'),
            placeholder=t('tickets.messages.ticket_type_description_placeholder'),
            default=existing_data.get('description', '')[:100],  # Ensure default doesn't exceed max_length
            required=True,
            max_length=100
        )

        self.guide = add_labeled_text_input(
            self,
            t('tickets.messages.ticket_type_guide_label'),
            placeholder=t('tickets.messages.ticket_type_guide_placeholder'),
            style=discord.TextStyle.paragraph,
            default=existing_data.get('guide', '')[:1000],  # Ensure default doesn't exceed max_length
            required=True,
            max_length=1000
        )

        self.button_color = add_labeled_text_input(
            self,
            t('tickets.messages.ticket_type_color_label'),
            placeholder=t('tickets.messages.ticket_type_color_placeholder'),
            default=existing_data.get('button_color', 'b')[:10],  # Ensure default doesn't exceed max_length
            required=False,
            max_length=10
        )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            type_name = self.type_name.value.strip()
            description = self.description.value.strip()
            guide = self.guide.value.strip()
            button_color = self.button_color.value.strip().lower() or 'b'

            # Validate button color
            valid_colors = {'r': 'r', 'g': 'g', 'b': 'b', 'grey': 'grey', 'gray': 'grey',
                           'red': 'r', 'green': 'g', 'blue': 'b'}
            button_color = valid_colors.get(button_color, 'b')

            message = await self.cog.save_type(interaction.user, self.edit_type, self.snapshot, {
                'name': type_name, 'description': description, 'guide': guide, 'button_color': button_color,
            })
        except Exception:
            logging.exception("Could not save ticket type")
            message = t('tickets.messages.ticket_type_upsert_failure')
        await interaction.response.send_message(message, ephemeral=True)
