import asyncio
from datetime import datetime

import discord

from bot.utils.components_v2 import build_panel_container
from bot.utils.i18n import t

from .modals import PurchaseModal
from .store import gradient_banner


class ConfirmPurchaseView(discord.ui.View):
    def __init__(self, cog, user, hours, percentage, cost, balance, is_restore=False, old_room=None, is_renewal=False):
        super().__init__(timeout=300)
        self.cog = cog
        self.user = user
        self.hours = hours
        self.percentage = percentage
        self.cost = cost
        self.balance = balance
        self.is_restore = is_restore
        self.old_room = old_room
        self.is_renewal = is_renewal

        # 加载消息文本

        # 添加确认按钮
        if is_renewal:
            confirm_label = t('privateroom.messages.renewal_confirm_button')
            cancel_label = t('privateroom.messages.renewal_cancel_button')
        else:
            confirm_label = t('privateroom.messages.confirm_button')
            cancel_label = t('privateroom.messages.cancel_button')

        confirm_button = discord.ui.Button(
            style=discord.ButtonStyle.green,
            label=confirm_label,
            custom_id='confirm_purchase'
        )
        confirm_button.callback = self.confirm_callback

        # 添加取消按钮
        cancel_button = discord.ui.Button(
            style=discord.ButtonStyle.red,
            label=cancel_label,
            custom_id='cancel_purchase'
        )
        cancel_button.callback = self.cancel_callback

        self.add_item(confirm_button)
        self.add_item(cancel_button)

    async def confirm_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.user.id:
            return

        # 显示购买确认modal
        modal = PurchaseModal(
            self.cog,
            self.cost,
            self.balance,
            self.is_restore,
            self.old_room,
            is_renewal=self.is_renewal
        )
        await interaction.response.send_modal(modal)

        # Schedule message deletion after 15 seconds
        await asyncio.sleep(15)
        try:
            await interaction.message.delete()
        except (discord.NotFound, discord.Forbidden):
            pass  # Message might already be deleted or not accessible

    async def cancel_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.user.id:
            return

        cancel_message = t('privateroom.messages.renewal_cancelled') if self.is_renewal else t('privateroom.messages.purchase_cancelled')
        await interaction.response.edit_message(
            content=cancel_message,
            embed=None,
            view=None
        )


class PrivateRoomShopView(discord.ui.LayoutView):
    def __init__(self, cog, *, available_rooms: int | None = None, show_banner: bool = False):
        super().__init__(timeout=None)
        self.cog = cog
        self.available_rooms = available_rooms
        rooms_enabled = cog.conf.get('shop_enabled', True)
        gradient = getattr(cog, 'gradient_config', {})

        if not gradient.get('enabled'):
            if rooms_enabled:
                # Preserve the deployment's existing single-product copy and layout.
                self.add_item(self._room_store())
            else:
                self.add_item(discord.ui.TextDisplay(f"## {t('privateroom.store.title')}\n{t('privateroom.store.closed')}"))
            return

        title = f"## {t('privateroom.store.title')}"
        reward = getattr(cog, 'daily_reward', None)
        if reward:
            title += "\n" + t('privateroom.store.checkin', reward=reward)
        avatar = self.cog.bot.user.avatar
        header = (discord.ui.Section(title, accessory=discord.ui.Thumbnail(avatar.url))
                  if avatar else discord.ui.TextDisplay(title))
        panel = discord.ui.Container(header, accent_color=discord.Color.purple())
        self._add_gradient(panel, gradient, show_banner)
        if rooms_enabled:
            self._add_rooms(panel)
        self.add_item(panel)

    def _add_gradient(self, panel: discord.ui.Container, gradient: dict, show_banner: bool):
        heading = t('privateroom.store.gradient')
        price = t('privateroom.store.terms', price=gradient['price'], days=gradient['duration_days'])
        if gradient.get('sponsor_role_id') and gradient['sponsor_price'] < gradient['price']:
            price += '\n' + t('privateroom.store.sponsor', discount=gradient['price'] - gradient['sponsor_price'])
        panel.add_item(discord.ui.Separator())
        panel.add_item(discord.ui.TextDisplay(f"### {heading}\n{price}\n{t('privateroom.store.choices')}"))
        colors = gradient['role_ids']
        if show_banner:
            gallery = discord.ui.MediaGallery()
            description = t('privateroom.store.banner_four') if 'firefly' in colors else t('privateroom.store.banner')
            gallery.add_item(media=f'attachment://{gradient_banner(gradient).name}', description=description)
            panel.add_item(gallery)
        panel.add_item(discord.ui.ActionRow(
            *(self._color_button(key, t(f'privateroom.gradient.{key}')) for key in colors),
        ))

    def _color_button(self, key: str, label: str) -> discord.ui.Button:
        button = discord.ui.Button(
            style=discord.ButtonStyle.secondary,
            label=label,
            emoji=getattr(self.cog, 'gradient_emojis', {}).get(key),
            custom_id=f'shop:gradient:{key}',
        )

        async def select_color(interaction: discord.Interaction):
            await self.cog.gradient.select(interaction, key)

        button.callback = select_color
        return button

    def _add_rooms(self, panel: discord.ui.Container):
        conf = self.cog.conf
        available = self.available_rooms if self.available_rooms is not None else conf['max_rooms']
        stock = (t('privateroom.store.availability', available=available, total=conf['max_rooms'])
                 if available else t('privateroom.store.full'))
        lines = [
            f"### {t('privateroom.store.room')}　·　{stock}",
            t('privateroom.store.terms', price=conf['points_cost'], days=conf['room_duration_days']),
            t('privateroom.store.discount', hours=conf['voice_hours_threshold']),
        ]
        bonus = conf.get('booster_discount_hours', 30)
        if bonus:
            lines.append(t('privateroom.store.bonus', hours=bonus))
        panel.add_item(discord.ui.Separator())
        panel.add_item(discord.ui.TextDisplay("\n".join(lines)))
        panel.add_item(discord.ui.Separator())
        panel.add_item(discord.ui.TextDisplay(f"-# {t('privateroom.store.expiration')}"))
        panel.add_item(discord.ui.ActionRow(*self._room_buttons(
            t('privateroom.store.purchase'), t('privateroom.store.renewal'), t('privateroom.store.restore'),
            icons=True,
        )))

    def _room_store(self) -> discord.ui.Container:
        avatar = self.cog.bot.user.avatar
        max_rooms = self.cog.conf['max_rooms']
        return build_panel_container(
            title=t('privateroom.messages.shop_title'),
            description=t('privateroom.messages.shop_description').format(
                points_cost=self.cog.conf['points_cost'],
                duration=self.cog.conf['room_duration_days'],
                hours_threshold=self.cog.conf['voice_hours_threshold'],
                booster_hours=self.cog.conf.get('booster_discount_hours', 30),
                available_rooms=self.available_rooms if self.available_rooms is not None else max_rooms,
                max_rooms=max_rooms,
            ),
            footer=t('privateroom.messages.shop_footer'),
            accent_color=discord.Color.purple(),
            thumbnail_url=avatar.url if avatar else None,
            buttons=self._room_buttons(
                t('privateroom.messages.shop_button_label'),
                t('privateroom.messages.shop_renewal_button_label'),
                t('privateroom.messages.shop_restore_button_label'),
            ),
        )

    def _room_buttons(self, buy: str, renew: str, restore: str, *, icons: bool = False) -> list[discord.ui.Button]:
        # Legacy single-product labels already include server-customized emoji.
        purchase_button = discord.ui.Button(
            style=discord.ButtonStyle.primary, label=buy, custom_id='purchase_privateroom',
            emoji='🛍️' if icons else None,
        )
        renewal_button = discord.ui.Button(
            style=discord.ButtonStyle.secondary, label=renew, custom_id='advance_renewal_privateroom',
            emoji='⏰' if icons else None,
        )
        restore_button = discord.ui.Button(
            style=discord.ButtonStyle.success, label=restore, custom_id='restore_privateroom',
            emoji='🔄' if icons else None,
        )
        purchase_button.callback = self.purchase_callback
        renewal_button.callback = self.renewal_callback
        restore_button.callback = self.restore_callback
        return [purchase_button, renewal_button, restore_button]

    async def purchase_callback(self, interaction: discord.Interaction):
        await self.cog.handle_purchase_request(interaction)

    async def renewal_callback(self, interaction: discord.Interaction):
        await self.cog.handle_advance_renewal_request(interaction)

    async def restore_callback(self, interaction: discord.Interaction):
        await self.cog.handle_restore_request(interaction)


class ResetConfirmView(discord.ui.View):
    def __init__(self, cog):
        super().__init__(timeout=60)
        self.cog = cog

        # 添加确认按钮
        confirm_button = discord.ui.Button(
            style=discord.ButtonStyle.danger,
            label=t('privateroom.messages.reset_confirm_button'),
            custom_id='confirm_reset'
        )
        confirm_button.callback = self.confirm_callback

        # 添加取消按钮
        cancel_button = discord.ui.Button(
            style=discord.ButtonStyle.secondary,
            label=t('privateroom.messages.reset_cancel_button'),
            custom_id='cancel_reset'
        )
        cancel_button.callback = self.cancel_callback

        self.add_item(confirm_button)
        self.add_item(cancel_button)

    async def confirm_callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=False)
        await self.cog.reset_system(interaction)

    async def cancel_callback(self, interaction: discord.Interaction):
        await interaction.response.edit_message(
            content=t('privateroom.messages.reset_cancelled'),
            view=None
        )


class RoomListView(discord.ui.View):
    def __init__(self, cog, rooms, total_rooms, page=1, items_per_page=10):
        super().__init__(timeout=180)  # 3 minute timeout
        self.cog = cog
        self.page = page
        self.items_per_page = items_per_page
        self.total_rooms = total_rooms
        self.total_pages = (total_rooms - 1) // items_per_page + 1 if total_rooms > 0 else 1

        # Messages

        # Add navigation buttons
        self.prev_button = discord.ui.Button(
            style=discord.ButtonStyle.secondary,
            label=t('privateroom.messages.list_prev_button'),
            disabled=page <= 1,
            row=0
        )
        self.prev_button.callback = self.previous_page

        self.next_button = discord.ui.Button(
            style=discord.ButtonStyle.secondary,
            label=t('privateroom.messages.list_next_button'),
            disabled=page >= self.total_pages,
            row=0
        )
        self.next_button.callback = self.next_page

        self.add_item(self.prev_button)
        self.add_item(self.next_button)

    async def format_page(self):
        """Format the embed for the current page"""
        rooms, _ = await self.cog.db.get_paginated_active_rooms(self.page, self.items_per_page)

        embed = discord.Embed(
            title=t('privateroom.messages.list_title'),
            color=discord.Color.blue()
        )

        # Add room information
        for room_id, user_id, start_date, end_date in rooms:
            # Get user and channel objects
            user = self.cog.bot.get_user(user_id)
            channel = self.cog.bot.get_channel(room_id)

            user_mention = user.mention if user else f"用户 ID: {user_id}"
            channel_name = channel.name if channel else f"未找到 (ID: {room_id})"

            # Format dates
            start = datetime.fromisoformat(start_date).strftime("%Y-%m-%d")
            end = datetime.fromisoformat(end_date).strftime("%Y-%m-%d")

            # Add field
            embed.add_field(
                name=channel_name,
                value=t('privateroom.messages.list_room_info').format(
                    owner_mention=user_mention,
                    start=start,
                    end=end
                ),
                inline=False
            )

        # Add pagination info to footer
        embed.set_footer(text=t('privateroom.messages.list_footer').format(
            current_page=self.page,
            total_pages=self.total_pages,
            total_rooms=self.total_rooms
        ))

        return embed

    async def previous_page(self, interaction: discord.Interaction):
        """Handle previous page button click"""
        self.page -= 1

        # Update button states
        self.prev_button.disabled = self.page <= 1
        self.next_button.disabled = False

        # Update message
        embed = await self.format_page()
        await interaction.response.edit_message(embed=embed, view=self)

    async def next_page(self, interaction: discord.Interaction):
        """Handle next page button click"""
        self.page += 1

        # Update button states
        self.prev_button.disabled = False
        self.next_button.disabled = self.page >= self.total_pages

        # Update message
        embed = await self.format_page()
        await interaction.response.edit_message(embed=embed, view=self)
