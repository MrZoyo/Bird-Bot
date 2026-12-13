import asyncio
import logging
from datetime import datetime, timedelta

import discord
from discord import app_commands
from discord.app_commands import locale_str
from discord.ext import commands, tasks

from bot.utils import (
    ShopDatabaseManager,
    check_channel_validity,
    config,
    fmt_channel,
    fmt_user,
)
from bot.utils.i18n import t
from bot.utils.privateroom_db import PrivateRoomDatabaseManager
from bot.utils.shop_db import InsufficientBalance
from bot.utils.task_helpers import cancel_and_wait, wait_until_ready_or_stop

from . import notifications, offers
from .checkout import provision_room, renew_room, renewal_terms
from .lifecycle import RoomUnavailable, check_recovery, expire_room, revoke_room, room_permissions
from .gradient import GradientService
from .store import application_emojis, gradient_banner, gradient_settings
from .views import (
    ConfirmPurchaseView,
    PrivateRoomShopView,
    ResetConfirmView,
    RoomListView,
)


class PrivateRoomCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

        # 加载配置
        self.main_config = config.get_config('main')
        self.db_path = self.main_config['db_path']
        self.conf = config.get_config('privateroom')
        self.role_config = config.get_config('role')  # 加载role配置以获取助力用户身份组ID

        # 初始化数据库管理器
        self.db = PrivateRoomDatabaseManager(self.db_path)
        self.shop_db = ShopDatabaseManager(self.db_path)
        self.daily_reward = (config.get_config('shop', silent=True).get('checkin_daily_reward')
                             if config.is_feature_enabled('shop') else None)
        self.gradient_config = gradient_settings(self.conf, self.role_config)
        self.gradient = GradientService(self)
        self.gradient_emojis = {}
        self._refresh_lock = asyncio.Lock()

    async def cog_load(self):
        await self.db.initialize_database()
        await self.gradient.initialize()
        if self.bot.is_ready():
            await self.on_ready()
        self.check_expired_rooms.start()
        self.check_gradient_passes.start()

    async def cog_unload(self):
        await cancel_and_wait(self.check_expired_rooms, self.check_gradient_passes)
        for view in self.bot.persistent_views:
            if isinstance(view, PrivateRoomShopView) and view.cog is self:
                view.stop()

    @tasks.loop(minutes=1)
    async def check_gradient_passes(self):
        # Already issued passes still expire when new sales are switched off.
        try:
            await self.gradient.expire()
        except Exception:
            logging.exception("Gradient pass expiry scan failed, retrying next minute")

    @check_gradient_passes.before_loop
    async def before_gradient_passes(self):
        await wait_until_ready_or_stop(self.bot, self.check_gradient_passes, 'PrivateRoomCog.check_gradient_passes')

    def _renewal_days_remaining(self, end_date: datetime, now: datetime | None = None) -> int:
        now = now or datetime.now()
        return max((end_date - now).days, 0)

    def _calculate_renewal_end_date(
            self,
            current_end_date: datetime,
            now: datetime | None = None,
    ) -> datetime:
        """Return the paid renewal end date without charging for already-expired days."""
        now = now or datetime.now()
        base_date = current_end_date if current_end_date > now else now
        extend_days = self.conf.get('renewal_extend_days', 31)
        return (base_date + timedelta(days=extend_days)).replace(
            hour=self.conf['check_time_hour'],
            minute=0,
            second=0,
            microsecond=0,
        )

    @tasks.loop()
    async def check_expired_rooms(self):
        # Room expiry uses host-local wall time. Resolve the offset for each target date.
        now = datetime.now()
        target = now.replace(hour=self.conf['check_time_hour'], minute=self.conf['check_time_minute'],
                             second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        await discord.utils.sleep_until(target.astimezone())
        await self.scan_expired_rooms()

    async def scan_expired_rooms(self):
        """检查并删除过期的私人房间，并发送续费提醒"""
        try:
            expired_rooms = await self.db.get_expired_rooms()
        except Exception:
            logging.exception("Could not scan private rooms, will retry next run")
            return

        changed = False
        for room in expired_rooms:
            try:
                if await expire_room(self, room):
                    changed = True
            except Exception:
                logging.exception(
                    "Private room expiry failed for %s owned by %s, will retry next run",
                    fmt_channel(self.bot.get_channel(room['room_id']) or room['room_id']),
                    fmt_user(room['user_id']),
                )

        if self.conf.get('shop_enabled', True):
            try:
                await notifications.send_due_reminders(self)
            except Exception:
                logging.exception("Could not process renewal reminders")
            if changed:
                await self.update_shop_messages()

    @check_expired_rooms.before_loop
    async def before_check_expired_rooms(self):
        await wait_until_ready_or_stop(
            self.bot,
            self.check_expired_rooms,
            'PrivateRoomCog.check_expired_rooms',
        )

    async def send_expiration_notification(self, user_id, room_name, room_data):
        user = await self.bot.fetch_user(user_id)
        if user:
            shops = await self.db.get_shop_messages() if self.conf.get('shop_enabled', True) else []
            await notifications.send_expiration(user, room_name, self.main_config['guild_id'], shops)

    @app_commands.command(
        name="privateroom_init",
        description=locale_str(
            "Initialize the private room system (admin only)",
            key="privateroom.privateroom_init.description",
        ),
    )
    async def initialize_system(self, interaction: discord.Interaction):
        """初始化私人房间系统"""
        # 验证管理员权限
        if not await check_channel_validity(interaction):
            return

        await interaction.response.defer(ephemeral=True)

        # 检查是否已初始化
        category_id = await self.db.get_category_id()
        if category_id:
            await interaction.followup.send(t('privateroom.messages.init_already'), ephemeral=True)
            return

        # 创建分类
        try:
            guild = interaction.guild
            category = await guild.create_category(
                name="私人房间",
                reason="初始化私人房间系统"
            )

            await category.edit(overwrites=room_permissions(guild))

            # 保存分类ID
            await self.db.set_category_id(category.id)

            # 初始化数据库
            await self.db.initialize_database()

            await interaction.followup.send(
                t('privateroom.messages.init_success').format(
                    category_id=category.id
                ),
                ephemeral=True
            )

        except discord.HTTPException as e:
            logging.error(f"Failed to initialize private room system: {e}")
            await interaction.followup.send(t('privateroom.messages.init_fail'), ephemeral=True)

    @app_commands.command(
        name="privateroom_reset",
        description=locale_str(
            "Reset the private room system (admin only)",
            key="privateroom.privateroom_reset.description",
        ),
    )
    async def reset_system_command(self, interaction: discord.Interaction):
        """重置私人房间系统命令"""
        # 验证管理员权限
        if not await check_channel_validity(interaction):
            return

        # 显示确认对话框
        view = ResetConfirmView(self)
        await interaction.response.send_message(
            t('privateroom.messages.reset_confirm'),
            view=view,
            ephemeral=True
        )

    async def reset_system(self, interaction: discord.Interaction):
        """执行系统重置逻辑"""
        try:
            # 获取所有活跃房间
            category_id = await self.db.get_category_id()
            if category_id:
                category = interaction.guild.get_channel(category_id)
                if category:
                    # 删除分类下的所有频道
                    for channel in category.channels:
                        await channel.delete(reason="Resetting private room system")

                    # 删除分类
                    await category.delete(reason="Resetting private room system")

            # 删除所有商店消息
            shop_messages = await self.db.get_shop_messages()
            for channel_id, message_id in shop_messages:
                channel = self.bot.get_channel(channel_id)
                if channel:
                    try:
                        message = await channel.fetch_message(message_id)
                        await message.delete()
                    except (discord.NotFound, discord.Forbidden):
                        pass

            # 重置数据库
            await self.db.reset_privateroom_system()

            await interaction.followup.send(t('privateroom.messages.reset_success'), ephemeral=True)

        except Exception as e:
            logging.error(f"Failed to reset private room system: {e}")
            await interaction.followup.send(f"重置系统时出错: {e}", ephemeral=True)

    @app_commands.command(
        name="privateroom_setup",
        description=locale_str(
            "Set up the points shop (admin only)",
            key="privateroom.privateroom_setup.description",
        ),
    )
    @app_commands.describe(
        channel=locale_str(
            "Channel to host the shop",
            key="privateroom.privateroom_setup.params.channel",
        ),
    )
    async def setup_shop(self, interaction: discord.Interaction, channel: discord.TextChannel):
        """设置私人房间商店"""
        # 验证管理员权限
        if not await check_channel_validity(interaction):
            return

        await interaction.response.defer(ephemeral=True)

        # 检查是否已初始化
        if self.conf.get('shop_enabled', True) and not await self.db.get_category_id():
            await interaction.followup.send(t('privateroom.messages.error_no_category'), ephemeral=True)
            return

        try:
            # 首先验证并清理不存在的旧商店消息
            cleaned_count = await self.verify_shop_messages()

            # 直接使用传入的频道
            target_channel = channel

            # 检查频道类型
            if not isinstance(target_channel, discord.TextChannel):
                await interaction.followup.send("指定的频道必须是文字频道。", ephemeral=True)
                return

            message = await self._publish_store(target_channel, await self._available_rooms())

            # 保存消息ID到数据库
            await self.db.save_shop_message(target_channel.id, message.id)

            # 构建响应消息
            response_message = t('privateroom.messages.setup_success').format(channel=target_channel.mention)
            if cleaned_count > 0:
                response_message += "\n" + t('privateroom.messages.shop_cleaned_old').format(count=cleaned_count)

            await interaction.followup.send(response_message, ephemeral=True)

        except Exception as e:
            logging.error(f"Failed to setup private room shop: {e}")
            await interaction.followup.send(
                t('privateroom.messages.setup_fail').format(error=str(e)),
                ephemeral=True
            )

    async def get_last_month_voice_hours(self, user_id: int) -> float:
        last_month = datetime.now().replace(day=1) - timedelta(days=1)
        seconds = await self.db.get_user_monthly_voice_seconds(user_id, last_month.year, last_month.month)
        return seconds / 3600

    async def is_booster(self, interaction: discord.Interaction) -> bool:
        signature = self.role_config.get('signature')
        helper_role_id = signature.get('helper_role_id') if isinstance(signature, dict) else None
        if not offers.booster_hours(self.conf):
            return False
        if not helper_role_id:
            raise ValueError("Set role.signature.helper_role_id or disable the room booster bonus")

        guild = interaction.guild
        if guild is None or guild.id != self.main_config['guild_id']:
            raise ValueError("Cannot verify booster status outside the configured guild")
        roles = getattr(interaction.user, "roles", None)
        if roles is None:
            roles = (await guild.fetch_member(interaction.user.id)).roles
        if any(role.id == helper_role_id for role in roles):
            return True
        # discord.py omits unresolved guild roles from Member.roles.
        if guild.get_role(helper_role_id) is None:
            raise ValueError("Cannot verify configured booster role")
        return False

    async def calculate_discount(self, interaction: discord.Interaction) -> offers.RoomPrice:
        hours = await self.get_last_month_voice_hours(interaction.user.id)
        return offers.room_price(self.conf, hours, await self.is_booster(interaction))

    async def _room_store_open(self, interaction: discord.Interaction) -> bool:
        if self.conf.get('shop_enabled', True):
            return True
        await interaction.followup.send(t('privateroom.store.room_disabled'), ephemeral=True)
        return False

    async def handle_purchase_request(self, interaction: discord.Interaction):
        """处理购买私人房间的请求"""
        await interaction.response.defer(ephemeral=True)
        if not await self._room_store_open(interaction):
            return

        active_room = await self.db.get_active_room_by_user(interaction.user.id)
        if active_room:
            return await self._process_room_restoration(interaction, active_room)
        if await self.db.get_active_rooms_count() >= self.conf.get('max_rooms', 40):
            await interaction.followup.send(t('privateroom.messages.error_room_limit_reached'), ephemeral=True)
            return

        await self._offer_room(interaction)

    async def handle_advance_renewal_request(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if not await self._room_store_open(interaction):
            return
        room = await self.db.get_active_room_by_user(interaction.user.id)
        try:
            channel, now = await renewal_terms(self, room)
        except RoomUnavailable as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        await self._offer_room(
            interaction, room=room, room_name=channel.name,
            remaining=self._renewal_days_remaining(room['end_date'], now),
        )

    async def _offer_room(self, interaction, *, room=None, room_name=None, remaining=0):
        """One price, affordability decision and confirmation path for both kinds of purchase."""
        user = interaction.user
        try:
            price = await self.calculate_discount(interaction)
            balance = await self.shop_db.get_user_balance(user.id)
        except Exception:
            logging.exception("Could not quote a private room for %s", fmt_user(user))
            await interaction.followup.send(t('privateroom.messages.error_quote_failed'), ephemeral=True)
            return
        renewal = room is not None
        if price.cost > 0 and balance < price.cost:
            embed = offers.insufficient_funds(price, balance, self.conf, renewal=renewal)
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        embed = offers.confirmation(
            price, balance, room_name=room_name, remaining=remaining,
            extend_days=self.conf.get('renewal_extend_days', 31),
        )
        view = ConfirmPurchaseView(
            self, user, price.cost, balance, old_room=room, is_renewal=renewal,
        )
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)

    async def handle_restore_request(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if not await self._room_store_open(interaction):
            return

        user_id = interaction.user.id
        room = await self.db.get_active_room_by_user(user_id)
        if not room:
            # Older inactive records can also represent administrator revocation.
            if await self.db.get_inactive_valid_room(user_id):
                message = t('privateroom.messages.error_room_not_found')
            else:
                message = t('privateroom.messages.error_no_room_to_restore')
            await interaction.followup.send(message, ephemeral=True)
            return
        await self._process_room_restoration(interaction, room)

    async def _process_room_restoration(self, interaction: discord.Interaction, room_data):
        try:
            await check_recovery(self, room_data)
        except RoomUnavailable as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return

        view = ConfirmPurchaseView(self, interaction.user, 0, 0, is_restore=True, old_room=room_data)
        await interaction.followup.send(embed=offers.restore_confirmation(room_data), view=view, ephemeral=True)

    async def process_advance_renewal(self, interaction: discord.Interaction, cost: int, *, quote=None) -> bool:
        user = interaction.user
        try:
            channel, end_date, days = await renew_room(self, user.id, cost, quote, getattr(interaction, 'id', None))
        except RoomUnavailable as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return False
        except Exception:
            logging.exception("Could not renew private room for %s", fmt_user(user))
            await interaction.followup.send(t('privateroom.messages.error_renewal_failed'), ephemeral=True)
            return False

        logging.info("Renewed %s for %s through %s", fmt_channel(channel), fmt_user(user), end_date.isoformat())
        await notifications.renewal_receipts(self.bot.user, interaction, channel, end_date, days)
        return True

    @app_commands.command(
        name="privateroom_fix",
        description=locale_str(
            "Adjust a user's private room validity period (admin only)",
            key="privateroom.privateroom_fix.description",
        ),
    )
    @app_commands.describe(
        user=locale_str(
            "User whose room to adjust",
            key="privateroom.privateroom_fix.params.user",
        ),
        days=locale_str(
            "Remaining validity in days",
            key="privateroom.privateroom_fix.params.days",
        ),
    )
    async def fix_private_room(self, interaction: discord.Interaction, user: discord.User, days: int):
        """调整指定用户的私人房间有效期"""
        if not await check_channel_validity(interaction):
            return

        await interaction.response.defer(ephemeral=False)

        if days <= 0:
            await interaction.followup.send(
                t('privateroom.messages.fix_invalid_days'),
                ephemeral=False
            )
            return

        active_room = await self.db.get_active_room_by_user(user.id)
        if not active_room:
            await interaction.followup.send(
                t('privateroom.messages.fix_no_active_room').format(user_mention=user.mention),
                ephemeral=False
            )
            return

        now = datetime.now()
        if active_room['end_date'] <= now:
            await interaction.followup.send(
                t('privateroom.messages.fix_no_active_room').format(user_mention=user.mention),
                ephemeral=False
            )
            return

        channel = self.bot.get_channel(active_room['room_id'])
        if not channel:
            await interaction.followup.send(
                t('privateroom.messages.fix_room_not_found').format(user_mention=user.mention),
                ephemeral=False
            )
            return

        new_end_date = now + timedelta(days=days)
        new_end_date = new_end_date.replace(
            hour=self.conf['check_time_hour'],
            minute=0,
            second=0,
            microsecond=0
        )

        persisted_room = await self.db.extend_room_validity(active_room['room_id'], new_end_date)
        if not persisted_room:
            await interaction.followup.send(
                t('privateroom.messages.error_renewal_failed'),
                ephemeral=False,
            )
            return

        persisted_end_date = persisted_room['end_date']

        await interaction.followup.send(
            t('privateroom.messages.fix_success').format(
                user_mention=user.mention,
                days=days,
                end_date=persisted_end_date.strftime("%Y-%m-%d %H:%M")
            ),
            ephemeral=False
        )

    async def process_room_checkout(self, interaction, cost, *, restore, quote):
        user = interaction.user
        try:
            channel, start, end = await provision_room(self, interaction, cost, restore=restore, quote=quote)
        except RoomUnavailable as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        except InsufficientBalance:
            await interaction.followup.send(t('privateroom.messages.error_insufficient_balance'), ephemeral=True)
            return
        except Exception:
            logging.exception("Could not provision private room for %s", fmt_user(user))
            await interaction.followup.send(t('privateroom.messages.error_create_failed'), ephemeral=True)
            return

        logging.info("Provisioned %s for %s through %s", fmt_channel(channel), fmt_user(user), end.isoformat())
        await notifications.purchase_receipts(self.bot.user, interaction, channel, start, end, restore=restore)
        await self.update_shop_messages()

    async def verify_shop_messages(self):
        """验证并清理不存在的商店消息"""
        removed_count = await self.db.clean_nonexistent_shop_messages(self.bot)
        if removed_count > 0:
            logging.info(f"Cleaned up {removed_count} non-existent shop messages")
        return removed_count

    @commands.Cog.listener()
    async def on_ready(self):
        if self.gradient_config['enabled']:
            self.gradient_emojis = await application_emojis(self.bot, self.gradient_config['role_ids'])
        await self.update_shop_messages()
        logging.info("PrivateRoom Cog is ready")

    async def _available_rooms(self) -> int | None:
        if not self.conf.get('shop_enabled', True):
            return None
        return max(0, self.conf['max_rooms'] - await self.db.get_active_rooms_count())

    async def _publish_store(self, channel, available_rooms, message=None):
        """Use a fresh upload on edits as well as sends, never a stale attachment URL."""
        gradient = getattr(self, 'gradient_config', {}).get('enabled')
        banner = None
        if gradient:
            try:
                banner = discord.File(gradient_banner(self.gradient_config))
            except OSError:
                logging.warning("Missing shop banner for %s", fmt_channel(channel))
        try:
            view = PrivateRoomShopView(self, available_rooms=available_rooms, show_banner=bool(banner))
            if message is not None:
                return await message.edit(content=None, embed=None, attachments=[banner] if banner else [], view=view)
            if banner:
                return await channel.send(view=view, file=banner)
            return await channel.send(view=view)
        finally:
            if banner:
                banner.close()

    @app_commands.command(
        name="privateroom_list",
        description=locale_str(
            "List all active private rooms (admin only)",
            key="privateroom.privateroom_list.description",
        ),
    )
    async def list_rooms(self, interaction: discord.Interaction):
        """列出所有活跃的私人房间"""
        await interaction.response.defer()

        # Verify admin privileges
        if not await check_channel_validity(interaction):
            return

        try:
            # Get paginated rooms
            rooms, total_count = await self.db.get_paginated_active_rooms(page=1, items_per_page=10)

            if not rooms:
                await interaction.followup.send("目前没有活跃的私人房间。")
                return

            # Create pagination view
            view = RoomListView(self, rooms, total_count)

            # Get and send first page
            embed = await view.format_page()
            await interaction.followup.send(embed=embed, view=view)

        except Exception as e:
            logging.error(f"Error listing private rooms: {e}")
            await interaction.followup.send(f"获取房间列表时出错: {e}")


    @app_commands.command(
        name="privateroom_ban",
        description=locale_str(
            "Revoke a private room and its remaining term (admin only)",
            key="privateroom.privateroom_ban.description",
        ),
    )
    @app_commands.describe(
        user=locale_str(
            "Owner of the private room to revoke",
            key="privateroom.privateroom_ban.params.user",
        ),
    )
    async def ban_user(self, interaction: discord.Interaction, user: discord.User):
        """删除用户的私人房间并将其标记为不活跃"""
        # Verify admin privileges
        if not await check_channel_validity(interaction):
            return

        await interaction.response.defer(ephemeral=True)

        try:
            if not await revoke_room(self, user):
                await interaction.followup.send(
                    t('privateroom.messages.ban_no_room').format(user_mention=user.mention), ephemeral=True,
                )
                return

            # Update the shop message to reflect the new available count
            await self.update_shop_messages()

            # Send success message
            await interaction.followup.send(
                t('privateroom.messages.ban_success').format(
                    user_mention=user.mention
                ),
                ephemeral=True
            )

        except Exception as e:
            logging.error(f"Error banning user from private rooms: {e}")
            await interaction.followup.send(
                t('privateroom.messages.ban_error').format(error=str(e)),
                ephemeral=True
            )

    async def update_shop_messages(self):
        """One edit restores persistent buttons, artwork and current availability."""
        async with self._refresh_lock:
            try:
                available = await self._available_rooms()
                messages = await self.db.get_shop_messages()
            except Exception:
                logging.exception("Could not load store panels")
                return

            for channel_id, message_id in messages:
                channel = self.bot.get_channel(channel_id)
                if not channel:
                    logging.warning("Store channel unavailable: %s", fmt_channel(channel_id))
                    continue
                try:
                    message = await channel.fetch_message(message_id)
                    await self._publish_store(channel, available, message)
                    logging.info("Restored store message %s in %s", message_id, fmt_channel(channel))
                except discord.NotFound as exc:
                    if exc.code == 10008:
                        await self.db.remove_shop_message(channel_id, message_id)
                    else:
                        logging.warning("Store unavailable in %s: %s", fmt_channel(channel), exc)
                except Exception:
                    logging.exception("Could not update store message %s in %s", message_id, fmt_channel(channel))
