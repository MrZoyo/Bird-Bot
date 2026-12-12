import logging

import discord

from bot.utils.i18n import t
from bot.utils.log_helpers import fmt_user
from bot.utils.modal_helpers import add_labeled_text_input
from bot.utils.shop_db import InsufficientBalance


class CheckinMakeupModal(discord.ui.Modal):
    def __init__(self, db, user_id, conf, remaining_count, balance, cost, missed_date):
        super().__init__(title=t('shop.makeup_modal_title'))
        self.db = db
        self.user_id = user_id
        self.conf = conf
        self.remaining_count = remaining_count
        self.balance = balance
        self.cost = cost
        self.missed_date = missed_date
        
        self.info_field = add_labeled_text_input(
            self,
            t('shop.makeup_modal_info_label'),
            default=t('shop.makeup_modal_info_format').format(
                remaining=remaining_count,
                total=conf['makeup_checkin_limit_per_month'],
                cost=cost,
                balance=balance
            ),
            style=discord.TextStyle.paragraph,
            required=False
        )
        
        self.confirm_field = add_labeled_text_input(
            self,
            t('shop.makeup_modal_confirm_label'),
            placeholder=t('shop.makeup_modal_confirm_placeholder'),
            required=True,
            max_length=10,
            style=discord.TextStyle.short
        )
    
    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        
        confirm_text = self.confirm_field.value.strip().lower()
        if confirm_text not in ['yes', 'y']:
            await interaction.followup.send(
                t('shop.makeup_modal_invalid_confirm'), 
                ephemeral=True
            )
            return
        
        try:
            result = await self.db.makeup_checkin(self.user_id, self.missed_date, cost=self.cost)
        except InsufficientBalance as exc:
            message = t('shop.makeup_checkin_insufficient_balance_description').format(
                cost=self.cost, balance=exc.balance,
            )
        except Exception:
            logging.exception("Failed to save makeup check-in for %s", fmt_user(interaction.user))
            message = t('shop.checkin_save_failed')
        else:
            if result == "duplicate":
                message = t('shop.makeup_already_checked_in').format(date=self.missed_date)
            elif result == "no_quota":
                message = t('shop.makeup_checkin_no_quota_description').format(
                    limit=self.conf['makeup_checkin_limit_per_month']
                )
            else:
                message = t('shop.makeup_modal_success_private').format(date=self.missed_date, cost=self.cost)
        await interaction.followup.send(message, ephemeral=True)


class BalanceModifyModal(discord.ui.Modal):
    def __init__(self, db, target_user, conf, current_balance):
        super().__init__(
            title=t('shop.modify_balance_modal_title').format(
                user_name=target_user.display_name
            )
        )
        self.db = db
        self.target_user = target_user
        self.conf = conf

        amount_label = (
            f"{t('shop.modify_balance_amount_label')} (💰:{current_balance})"
        )
        self.amount = add_labeled_text_input(
            self,
            amount_label,
            placeholder=t('shop.modify_balance_amount_placeholder'),
            required=True
        )

        self.operation_type = add_labeled_text_input(
            self,
            t('shop.modify_balance_type_label'),
            placeholder=t('shop.modify_balance_type_placeholder'),
            required=False
        )

        self.reason = add_labeled_text_input(
            self,
            t('shop.modify_balance_reason_label'),
            placeholder=t('shop.modify_balance_reason_placeholder'),
            style=discord.TextStyle.paragraph,
            required=True
        )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        try:
            # Parse and validate amount
            amount = int(self.amount.value)

            # Validate operation type
            op_type = self.operation_type.value.strip().lower()
            if not op_type or op_type not in ["shop", "admin"]:
                op_type = "admin"

            # Get reason
            reason = self.reason.value.strip()

            # Update balance with record
            new_balance = await self.db.update_user_balance_with_record(
                self.target_user.id,
                amount,
                op_type,
                interaction.user.id,
                reason
            )

            # Send success message
            await interaction.followup.send(
                t('shop.modify_balance_success').format(
                    user_name=self.target_user.display_name,
                    amount=('+' if amount > 0 else '') + str(amount),
                    balance=new_balance
                ),
            )

        except ValueError:
            await interaction.followup.send(
                t('shop.modify_balance_invalid_amount'),
                ephemeral=True
            )
