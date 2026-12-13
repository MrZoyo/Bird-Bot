import logging

import discord

from bot.utils.i18n import t

from .embeds import EmbedColors
from .modals import (
    AddUserModal,
    CloseTicketModal,
    TicketConfirmModal,
    TicketTypeModal,
)


class TicketCreateView(discord.ui.LayoutView):
    def __init__(self, cog, ticket_types):
        super().__init__(timeout=None)
        self.cog = cog

        components = [
            discord.ui.TextDisplay(
                f"### {t('tickets.messages.ticket_main_title')}\n"
                f"{t('tickets.messages.ticket_main_description')}"
            ),
            discord.ui.Separator(),
        ]

        for index, (type_name, type_data) in enumerate(ticket_types.items()):
            color_map = {
                'r': discord.ButtonStyle.danger,
                'g': discord.ButtonStyle.success,
                'b': discord.ButtonStyle.primary,
                'grey': discord.ButtonStyle.secondary
            }

            button_style = color_map.get(type_data.get('button_color', 'b'), discord.ButtonStyle.primary)

            button = discord.ui.Button(
                style=button_style,
                label=t('tickets.messages.ticket_create_button_label'),
                custom_id=f'create_ticket_{type_name}'
            )

            # Create callback function
            async def button_callback(interaction, type_name=type_name):
                await self.create_ticket_callback(interaction, type_name)

            button.callback = button_callback

            if index > 0:
                components.append(discord.ui.Separator())
            components.append(
                discord.ui.Section(
                    f"**{type_name}**\n{type_data.get('description', '无描述')}",
                    accessory=button,
                )
            )

        footer = t('tickets.messages.ticket_main_footer')
        if footer:
            components.append(discord.ui.Separator())
            components.append(discord.ui.TextDisplay(f"-# {footer}"))

        self.add_item(discord.ui.Container(
            *components,
            accent_color=EmbedColors.DEFAULT,
        ))

    async def create_ticket_callback(self, interaction: discord.Interaction, type_name: str):
        """Handle ticket creation button click"""
        try:
            # Show confirmation modal
            modal = TicketConfirmModal(self.cog, type_name)
            await interaction.response.send_modal(modal)

        except Exception as e:
            logging.error(f"Error in create_ticket_callback: {e}")
            await interaction.response.send_message(
                t('tickets.messages.ticket_thread_create_error'),
                ephemeral=True
            )


class TicketThreadView(discord.ui.View):
    def __init__(self, cog, thread_id: int, type_name: str, is_accepted: bool = False):
        super().__init__(timeout=None)
        self.cog = cog
        self.thread_id = thread_id
        self.type_name = type_name

        # Accept button
        accept_button = discord.ui.Button(
            style=discord.ButtonStyle.success,
            label=t('tickets.messages.ticket_accept_button_disabled') if is_accepted else t('tickets.messages.ticket_accept_button'),
            custom_id=f'accept_ticket_{thread_id}',
            disabled=is_accepted
        )
        accept_button.callback = self.accept_callback
        self.add_item(accept_button)

        # Add user button
        add_user_button = discord.ui.Button(
            style=discord.ButtonStyle.secondary,
            label=t('tickets.messages.ticket_add_user_button'),
            custom_id=f'add_user_{thread_id}'
        )
        add_user_button.callback = self.add_user_callback
        self.add_item(add_user_button)

        # Close button
        close_button = discord.ui.Button(
            style=discord.ButtonStyle.danger,
            label=t('tickets.messages.ticket_close_button'),
            custom_id=f'close_ticket_{thread_id}'
        )
        close_button.callback = self.close_callback
        self.add_item(close_button)

    async def accept_callback(self, interaction: discord.Interaction):
        try:
            await self.cog.service.accept(interaction, panel=self)
        except Exception:
            logging.exception("Could not accept ticket")
            if not interaction.response.is_done():
                await interaction.response.send_message(t('tickets.messages.ticket_accept_get_info_error'), ephemeral=True)

    async def add_user_callback(self, interaction: discord.Interaction):
        """Handle add user button"""
        modal = AddUserModal(self.cog, self.thread_id)
        await interaction.response.send_modal(modal)

    async def close_callback(self, interaction: discord.Interaction):
        """Handle close ticket button"""
        modal = CloseTicketModal(self.cog, self.thread_id)
        await interaction.response.send_modal(modal)


class AdminTypeSelectView(discord.ui.View):
    def __init__(self, cog, action_type, target_type, target_id):
        super().__init__()
        self.cog = cog
        self.action_type = action_type
        self.target_type = target_type
        self.target_id = target_id
        self.snapshots = cog.ticket_types.copy()

        options = [
            discord.SelectOption(
                label=t('tickets.messages.global_ticket_select_label'),
                description=t('tickets.messages.global_ticket_select_description'),
                value="global"
            )
        ]

        for type_name, type_data in cog.ticket_types.items():
            options.append(
                discord.SelectOption(
                    label=type_name,
                    description=type_data.get('description', '')[:100],
                    value=f"type:{type_name}"
                )
            )

        select = discord.ui.Select(
            placeholder=t('tickets.messages.ticket_type_select_placeholder'),
            min_values=1,
            max_values=1,
            options=options
        )
        select.callback = self.select_callback
        self.add_item(select)

    async def select_callback(self, interaction: discord.Interaction):
        value = interaction.data['values'][0]
        selected_type = None if value == 'global' else value.removeprefix('type:')
        await interaction.response.defer(ephemeral=True)

        if self.target_type == 'role':
            target = interaction.guild.get_role(self.target_id)
        else:
            target = await self.cog.bot.fetch_user(self.target_id)

        if not target:
            await interaction.followup.send(t('tickets.messages.target_not_found'), ephemeral=True)
            return

        await self.cog.change_admin(
            interaction, target, action=self.action_type, kind=self.target_type, ticket_type=selected_type,
            snapshot=self.snapshots.get(selected_type),
        )


class TypeSelectView(discord.ui.View):
    def __init__(self, cog, action):
        super().__init__()
        self.cog = cog
        self.action = action  # 'edit' or 'delete'
        self.snapshots = cog.ticket_types.copy()

        if not cog.ticket_types:
            return

        options = []
        for type_name, type_data in cog.ticket_types.items():
            options.append(discord.SelectOption(
                label=type_name,
                description=type_data.get('description', '')[:100],
                emoji='✏️' if action == 'edit' else '🗑️'
            ))

        if options:
            select = discord.ui.Select(
                placeholder=t('tickets.messages.ticket_type_select_placeholder'),
                options=options[:25]  # Discord limit
            )
            select.callback = self.select_callback
            self.add_item(select)

    async def select_callback(self, interaction: discord.Interaction):
        selected_type = interaction.data['values'][0]

        if not await self.cog._require_admin(interaction):
            return
        if selected_type not in self.snapshots or self.cog.ticket_types.get(selected_type) is not self.snapshots[selected_type]:
            await interaction.response.send_message(t('tickets.messages.ticket_type_missing'), ephemeral=True)
            return
        if self.action == 'edit':
            modal = TicketTypeModal(self.cog, edit_type=selected_type)
            await interaction.response.send_modal(modal)
        elif self.action == 'delete':
            # Confirm deletion
            embed = discord.Embed(
                title="⚠️ 确认删除",
                description=f"确定要删除工单类型 **{selected_type}** 吗？\n\n这个操作无法撤销！",
                color=discord.Color.red()
            )

            view = DeleteConfirmView(self.cog, selected_type)
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class DeleteConfirmView(discord.ui.View):
    def __init__(self, cog, type_name):
        super().__init__()
        self.cog = cog
        self.type_name = type_name
        self.snapshot = cog.ticket_types.get(type_name)

    @discord.ui.button(label="确认删除", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def confirm_delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.is_finished():
            return await interaction.response.defer()
        self.stop()
        try:
            message = await self.cog.save_type(interaction.user, self.type_name, self.snapshot, None)
        except Exception:
            logging.exception("Could not delete ticket type")
            message = t('tickets.messages.ticket_type_delete_failure')
        await interaction.response.edit_message(content=message, embed=None, view=None)

    @discord.ui.button(label="取消", style=discord.ButtonStyle.secondary, emoji="❌")
    async def cancel_delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.is_finished():
            return await interaction.response.defer()
        self.stop()
        await interaction.response.edit_message(content=t('tickets.messages.ticket_type_cancelled'), embed=None, view=None)
