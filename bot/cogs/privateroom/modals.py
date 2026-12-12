import discord

from bot.utils.i18n import t
from bot.utils.modal_helpers import add_labeled_text_input


class PurchaseModal(discord.ui.Modal):
    def __init__(self, cog, cost, balance, is_restore=False, old_room=None, is_restore_settings=False, is_renewal=False):
        if is_renewal:
            title = t('privateroom.messages.renewal_modal_title')
            label = t('privateroom.messages.renewal_modal_label')
            placeholder = t('privateroom.messages.renewal_modal_placeholder')
        else:
            title = t('privateroom.messages.modal_title')
            label = t('privateroom.messages.modal_label')
            placeholder = t('privateroom.messages.modal_placeholder')

        super().__init__(title=title)
        self.cog = cog
        self.cost = cost
        self.balance = balance
        self.is_restore = is_restore
        self.old_room = old_room
        self.is_restore_settings = is_restore_settings
        self.is_renewal = is_renewal
        # 添加确认输入
        self.confirmation = add_labeled_text_input(
            self,
            label,
            placeholder=placeholder,
            required=True,
            max_length=5
        )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=False)

        # 确认输入验证
        if self.confirmation.value.lower() != 'yes':
            await interaction.followup.send(
                t('privateroom.messages.error_confirmation_failed'),
                ephemeral=True
            )
            return

        if not await self.cog._room_store_open(interaction):
            return
        if self.is_renewal:
            await self.cog.process_advance_renewal(interaction, self.cost, quote=self.old_room)
            return
        await self.cog.process_room_checkout(
            interaction, self.cost, restore=self.is_restore, quote=self.old_room,
        )
