import discord

from bot.utils.i18n import t
from bot.utils.modal_helpers import add_labeled_text_input
from bot.utils.role_db import RoleDatabaseManager
from bot.utils.signature_cooldown import (
    DEFAULT_SIGNATURE_MAX_CHANGES,
    resolve_signature_cooldown_days,
)


class SignatureModal(discord.ui.Modal):
    def __init__(self, bot, max_length):
        super().__init__(title=t('role.signature.modal_title'))
        self.bot = bot
        self.signature = add_labeled_text_input(
            self,
            t('role.signature.modal_label'),
            placeholder=t('role.signature.modal_placeholder'),
            max_length=max_length,
            style=discord.TextStyle.paragraph
        )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()

        role_cog = self.bot.get_cog('RoleCog')
        signature_config = role_cog.role_config['signature']
        cooldown_days = resolve_signature_cooldown_days(signature_config)
        role_db = RoleDatabaseManager(role_cog.main_config['db_path'])

        result = await role_db.update_user_signature(
            interaction.user.id, str(self.signature), cooldown_days=cooldown_days,
        )
        if result.status == 'disabled':
            message = t('role.signature.disabled_message')
        elif result.status == 'cooldown':
            message = t('role.signature.cooldown_message', signature=result.signature,
                        max_changes=DEFAULT_SIGNATURE_MAX_CHANGES, cooldown_days=cooldown_days)
        elif result.status == 'saved':
            message = t('role.signature.success_message', signature=result.signature, remaining_times=result.remaining,
                        max_changes=DEFAULT_SIGNATURE_MAX_CHANGES, cooldown_days=cooldown_days)
        else:
            message = t('role.signature.update_failed_message')
        await interaction.followup.send(message, ephemeral=True)
