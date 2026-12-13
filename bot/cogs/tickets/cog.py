import asyncio
import logging
from copy import deepcopy

import discord
from discord import app_commands
from discord.app_commands import locale_str
from discord.ext import commands

from bot.utils import TicketsDatabaseManager, fmt_channel, fmt_user
from bot.utils.config import Config
from bot.utils.i18n import t

from .embeds import EmbedColors
from .modals import TicketTypeModal
from .recovery import RefreshProgress, TicketRecovery
from .service import TicketService
from .views import (
    AdminTypeSelectView,
    TicketCreateView,
    TypeSelectView,
)


class TicketsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.config = Config()
        self.conf = self.config.get_config('tickets')
        # Ticket types live only in SQLite. Avoid copying legacy data back to YAML.
        self.conf.pop('ticket_types', None)
        self.main_conf = self.config.get_config('main')
        self.db_manager = TicketsDatabaseManager(self.main_conf['db_path'])
        # DB-backed cache refreshed on cog_load / after every CRUD.
        self.ticket_types: dict = {}
        self._admin_lock = asyncio.Lock()
        self.service = TicketService(self)

    async def cog_load(self):
        """Initialize the cog"""
        self.recovery = TicketRecovery(self)
        await self.db_manager.initialize_database()
        self.ticket_types = await self.db_manager.list_ticket_types()

        # Fix any tickets with NULL ticket_number
        fixed_count = await self.db_manager.fix_null_ticket_numbers()
        if fixed_count > 0:
            logging.info(f"Fixed {fixed_count} tickets with NULL ticket_number")

        logging.info(
            f"TicketsCog loaded successfully ({len(self.ticket_types)} ticket types)"
        )
        # A hot reload may happen long after the last gateway READY event.
        if self.bot.is_ready():
            await self.recovery.restore_open()

    async def cog_unload(self):
        await self.recovery.close()

    async def _refresh_ticket_types(self) -> None:
        """Reload the ticket_types cache from DB; call after any CRUD."""
        fresh = await self.db_manager.list_ticket_types()
        # Open forms track the identity of their row. Keep unrelated forms valid.
        for name, data in fresh.items():
            if self.ticket_types.get(name) == data:
                fresh[name] = self.ticket_types[name]
        self.ticket_types = fresh

    async def save_type(self, actor, original, snapshot, changes):
        """Serialize type edits, additions and deletions with permission changes."""
        async with self._admin_lock:
            if not await self.is_admin_for_type(actor):
                return t('tickets.messages.admin_no_permission')
            if original is not None and (snapshot is None or self.ticket_types.get(original) is not snapshot):
                return t('tickets.messages.ticket_type_missing')

            if changes is None:
                if not await self.db_manager.remove_ticket_type(original):
                    return t('tickets.messages.ticket_type_delete_failure')
                result = t('tickets.messages.ticket_type_delete_success', type_name=original)
            else:
                name = changes['name']
                if name != original and name in self.ticket_types:
                    return t('tickets.messages.ticket_type_exists', type_name=name)
                data = {'admin_users': [], 'admin_roles': [], **(snapshot or {}), **changes}
                if original is not None and original != name:
                    if not await self.db_manager.rename_ticket_type(original, name, data):
                        return t('tickets.messages.ticket_type_rename_failure')
                elif not await self.db_manager.upsert_ticket_type(name, data):
                    return t('tickets.messages.ticket_type_upsert_failure')
                result = t('tickets.messages.ticket_type_saved', type_name=name)
            await self._refresh_ticket_types()
            return result

    @commands.Cog.listener()
    async def on_ready(self):
        await self.recovery.restore_open()

    @commands.Cog.listener()
    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent):
        """Close a deleted ticket even if the private thread was not cached."""
        if payload.guild_id != self.main_conf['guild_id'] or payload.thread_type != discord.ChannelType.private_thread:
            return
        if await self.db_manager.close_ticket(
            payload.thread_id, self.bot.user.id, "thread_deleted", ticket_channel_id=payload.parent_id,
        ):
            logging.info("Closed deleted ticket thread %s", fmt_channel(payload.thread or payload.thread_id))

    async def is_admin_for_type(self, user: discord.Member | discord.User, ticket_type: str | None = None) -> bool:
        """All ticket grants are scoped to the configured guild."""
        guild = getattr(user, 'guild', None)
        if guild is None or guild.id != self.main_conf['guild_id']:
            return False
        for settings in (self.conf, self.ticket_types.get(ticket_type, {})):
            if user.id in settings.get('admin_users', []):
                return True
            if any(user.get_role(role_id) for role_id in settings.get('admin_roles', [])):
                return True
        return user.guild_permissions.manage_channels

    async def _require_admin(self, interaction: discord.Interaction, *, ephemeral=True) -> bool:
        if await self.is_admin_for_type(interaction.user):
            return True
        await interaction.response.send_message(t('tickets.messages.admin_no_permission'), ephemeral=ephemeral)
        return False

    @app_commands.command(
        name="tickets_init",
        description=locale_str(
            "Initialize the ticket system",
            key="tickets.tickets_init.description",
        ),
    )
    @app_commands.describe(
        ticket_channel=locale_str(
            "Ticket channel (optional — auto-created if empty)",
            key="tickets.tickets_init.params.ticket_channel",
        ),
        info_channel=locale_str(
            "Ticket info channel (optional — auto-created if empty)",
            key="tickets.tickets_init.params.info_channel",
        ),
    )
    async def init_ticket_system(self, interaction: discord.Interaction,
                                ticket_channel: discord.TextChannel = None,
                                info_channel: discord.TextChannel = None):
        """Initialize the ticket system with optional channel parameters"""
        if not await self._require_admin(interaction, ephemeral=False):
            return

        try:
            # Defer response since channel creation might take time
            await interaction.response.defer()

            # Check if system is already set up
            existing_config = await self.db_manager.get_config()
            if existing_config and existing_config.get('ticket_channel_id'):
                existing_ticket_channel = interaction.guild.get_channel(existing_config['ticket_channel_id'])
                existing_info_channel = interaction.guild.get_channel(existing_config['info_channel_id'])

                if existing_ticket_channel and existing_info_channel:
                    await interaction.followup.send(
                        t('tickets.messages.init_already_configured').format(
                            ticket_channel=existing_ticket_channel.mention,
                            info_channel=existing_info_channel.mention
                        )
                    )
                    return

            for channel in (ticket_channel, info_channel):
                if channel and not await self._validate_channel_permissions(channel):
                    await interaction.followup.send(t('tickets.messages.init_channel_permission_error'))
                    return

            # Create or use existing channels
            if not ticket_channel:
                # Create ticket channel
                ticket_channel = await interaction.guild.create_text_channel(
                    name="🎫工单",
                    category=None,  # Will be placed at the top
                    topic="在此频道创建工单 - 点击下方按钮开始",
                    reason="初始化工单系统"
                )

                # Set appropriate permissions for ticket channel
                await ticket_channel.set_permissions(
                    interaction.guild.default_role,
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True
                )

            if not info_channel:
                # Create info/log channel
                info_channel = await interaction.guild.create_text_channel(
                    name="📋工单日志",
                    category=None,
                    topic="工单系统日志记录频道",
                    reason="初始化工单系统",
                    overwrites={
                        interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False),
                        interaction.guild.me: discord.PermissionOverwrite(
                            view_channel=True, send_messages=True, embed_links=True, read_message_history=True,
                        ),
                    },
                )

            message = await ticket_channel.send(view=TicketCreateView(self, self.ticket_types))
            success = await self.db_manager.set_config(ticket_channel.id, info_channel.id, message.id)

            if success:
                # Determine if channels were auto-created or manually specified
                auto_created = not (interaction.data.get('options', [{}])[0].get('value') if interaction.data.get('options') else False)
                success_message = t(
                    'tickets.messages.init_success_auto'
                    if auto_created
                    else 'tickets.messages.init_success_manual'
                )

                # Send success message (visible to everyone)
                setup_embed = discord.Embed(
                    title=t('tickets.messages.init_success_title'),
                    description=success_message.format(
                        ticket_channel=ticket_channel.mention,
                        info_channel=info_channel.mention,
                        message_id=message.id,
                        setup_user=interaction.user.mention
                    ),
                    color=EmbedColors.CREATE
                )
                setup_embed.add_field(
                    name=t('tickets.messages.setup_types_field_name'),
                    value="\n".join([f"• {name}" for name in self.ticket_types.keys()]) or t('tickets.messages.setup_no_types'),
                    inline=False
                )

                await interaction.followup.send(embed=setup_embed, ephemeral=False)

                # Send a notification to the info channel
                log_embed = discord.Embed(
                    title=t('tickets.messages.init_log_title'),
                    description=t('tickets.messages.init_log_description').format(
                        setup_user=interaction.user.mention,
                        ticket_channel=ticket_channel.mention
                    ),
                    color=EmbedColors.CREATE,
                    timestamp=discord.utils.utcnow()
                )
                await info_channel.send(embed=log_embed)

            else:
                # If database save failed and we created channels, clean them up
                if not interaction.data.get('options'):  # Auto-created channels
                    await ticket_channel.delete(reason=t('tickets.messages.cleanup_reason'))
                    await info_channel.delete(reason=t('tickets.messages.cleanup_reason'))

                await interaction.followup.send(
                    t('tickets.messages.init_db_error')
                )

        except discord.Forbidden:
            await interaction.followup.send(
                t('tickets.messages.init_permission_error')
            )
        except Exception as e:
            logging.error("Error initializing ticket system by user %s: %s", fmt_user(interaction.user), e)
            await interaction.followup.send(
                t('tickets.messages.init_error').format(error=str(e))
            )

    async def _validate_channel_permissions(self, channel: discord.TextChannel) -> bool:
        """Validate that the bot has required permissions in the channel"""
        try:
            bot_member = channel.guild.get_member(self.bot.user.id)
            if not bot_member:
                return False

            permissions = channel.permissions_for(bot_member)
            required_perms = [
                permissions.view_channel,
                permissions.send_messages,
                permissions.manage_messages,
                permissions.embed_links
            ]

            return all(required_perms)
        except Exception:
            logging.exception("_validate_channel_permissions failed")
            return False

    @app_commands.command(
        name="tickets_add_user",
        description=locale_str(
            "Add a user to the current ticket",
            key="tickets.tickets_add_user.description",
        ),
    )
    @app_commands.describe(
        user=locale_str(
            "User to add",
            key="tickets.tickets_add_user.params.user",
        ),
    )
    async def add_user_command(self, interaction: discord.Interaction, user: discord.Member):
        try:
            await self.service.add_member(interaction, user)
        except discord.HTTPException as exc:
            if interaction.response.is_done():
                raise
            await interaction.response.send_message(t('tickets.messages.add_user_error', error=str(exc)), ephemeral=True)

    @app_commands.command(
        name="tickets_stats",
        description=locale_str(
            "View ticket system statistics",
            key="tickets.tickets_stats.description",
        ),
    )
    async def stats_command(self, interaction: discord.Interaction):
        """Show ticket statistics"""
        if not await self._require_admin(interaction):
            return

        try:
            stats = await self.db_manager.get_ticket_stats()

            embed = discord.Embed(title=t('tickets.messages.ticket_stats_title'), color=EmbedColors.DEFAULT)
            embed.add_field(name=t('tickets.messages.ticket_stats_total'), value=str(stats['total']))
            embed.add_field(name=t('tickets.messages.ticket_stats_active'), value=str(stats['active']))
            embed.add_field(name=t('tickets.messages.ticket_stats_closed'), value=str(stats['closed']))
            embed.add_field(
                name=t('tickets.messages.ticket_stats_response_time'),
                value=t('tickets.messages.ticket_stats_response_time_format').format(time=stats['avg_response_time']),
            )
            if stats['by_type']:
                type_stats = "\n".join(f"• {name}: {count}" for name, count in stats['by_type'])
                embed.add_field(
                    name=t('tickets.messages.ticket_stats_by_type'),
                    value=type_stats or t('tickets.messages.ticket_stats_no_data'),
                    inline=False,
                )
            await interaction.response.send_message(embed=embed, ephemeral=True)

        except Exception as e:
            logging.error(f"Error getting ticket stats: {e}")
            await interaction.response.send_message(
                t('tickets.messages.stats_error'),
                ephemeral=True
            )

    @app_commands.command(
        name="tickets_admin_list",
        description=locale_str(
            "Show current admin configuration",
            key="tickets.tickets_admin_list.description",
        ),
    )
    async def admin_list(self, interaction: discord.Interaction):
        """Display current admin configuration."""
        if not await self._require_admin(interaction):
            return

        await interaction.response.send_message(embed=self.format_admin_list())

    async def _select_admin_scope(self, interaction, target_id, *, action, kind, prompt):
        if await self._require_admin(interaction):
            view = AdminTypeSelectView(self, action, kind, target_id)
            await interaction.response.send_message(prompt, view=view, ephemeral=True)

    @app_commands.command(
        name="tickets_admin_add_role",
        description=locale_str(
            "Add an admin role",
            key="tickets.tickets_admin_add_role.description",
        ),
    )
    @app_commands.describe(
        role=locale_str(
            "Role to add",
            key="tickets.tickets_admin_add_role.params.role",
        ),
    )
    async def admin_add_role(self, interaction: discord.Interaction, role: discord.Role):
        await self._select_admin_scope(
            interaction, role.id, action='add', kind='role', prompt=t('tickets.messages.admin_type_select_add_role'),
        )

    @app_commands.command(
        name="tickets_admin_remove_role",
        description=locale_str(
            "Remove an admin role",
            key="tickets.tickets_admin_remove_role.description",
        ),
    )
    @app_commands.describe(
        role=locale_str(
            "Role to remove",
            key="tickets.tickets_admin_remove_role.params.role",
        ),
    )
    async def admin_remove_role(self, interaction: discord.Interaction, role: discord.Role):
        await self._select_admin_scope(
            interaction, role.id, action='remove', kind='role', prompt=t('tickets.messages.admin_type_select_remove_role'),
        )

    @app_commands.command(
        name="tickets_admin_add_user",
        description=locale_str(
            "Add an admin user",
            key="tickets.tickets_admin_add_user.description",
        ),
    )
    @app_commands.describe(
        user=locale_str(
            "User to add",
            key="tickets.tickets_admin_add_user.params.user",
        ),
    )
    async def admin_add_user(self, interaction: discord.Interaction, user: discord.User):
        await self._select_admin_scope(
            interaction, user.id, action='add', kind='user', prompt=t('tickets.messages.admin_type_select_add_user'),
        )

    @app_commands.command(
        name="tickets_admin_remove_user",
        description=locale_str(
            "Remove an admin user",
            key="tickets.tickets_admin_remove_user.description",
        ),
    )
    @app_commands.describe(
        user=locale_str(
            "User to remove",
            key="tickets.tickets_admin_remove_user.params.user",
        ),
    )
    async def admin_remove_user(self, interaction: discord.Interaction, user: discord.User):
        await self._select_admin_scope(
            interaction, user.id, action='remove', kind='user', prompt=t('tickets.messages.admin_type_select_remove_user'),
        )

    @app_commands.command(
        name="tickets_accept",
        description=locale_str(
            "Manually accept the current ticket",
            key="tickets.tickets_accept.description",
        ),
    )
    async def accept_ticket_command(self, interaction: discord.Interaction):
        await self.service.accept(interaction)

    @app_commands.command(
        name="tickets_close",
        description=locale_str(
            "Manually close the current ticket",
            key="tickets.tickets_close.description",
        ),
    )
    @app_commands.describe(
        reason=locale_str(
            "Reason for closing the ticket",
            key="tickets.tickets_close.params.reason",
        ),
    )
    async def close_ticket_command(self, interaction: discord.Interaction, reason: str):
        await self.service.close(interaction, reason)

    @app_commands.command(
        name="tickets_refresh_buttons",
        description=locale_str(
            "Refresh button states for all tickets",
            key="tickets.tickets_refresh_buttons.description",
        ),
    )
    async def refresh_buttons_command(self, interaction: discord.Interaction):
        """Refresh button states for all tickets"""
        if not await self._require_admin(interaction):
            return

        await interaction.response.defer(ephemeral=True)

        async def report(progress: RefreshProgress):
            if progress.processed:
                content = t('tickets.messages.refresh_buttons_progress').format(
                    current=progress.processed, total=progress.total, updated=progress.updated,
                    skipped=progress.skipped, errors=progress.errors,
                )
            else:
                content = t('tickets.messages.refresh_buttons_starting').format(total=progress.total)
            try:
                await interaction.edit_original_response(content=content)
            except discord.HTTPException:
                pass  # The repair can continue without intermediate progress messages.

        try:
            progress = await self.recovery.refresh_all(report)
            await interaction.followup.send(
                t('tickets.messages.refresh_buttons_complete').format(
                    updated=progress.updated, skipped=progress.skipped, errors=progress.errors,
                ),
                ephemeral=True,
            )

        except Exception as e:
            logging.error(f"Error in refresh_buttons_command: {e}")
            await interaction.followup.send(
                t('tickets.messages.refresh_buttons_error'),
                ephemeral=True
            )

    @app_commands.command(
        name="tickets_refresh_main",
        description=locale_str(
            "Refresh the main ticket creation page (bot avatar + ticket types)",
            key="tickets.tickets_refresh_main.description",
        ),
    )
    async def refresh_main_message_command(self, interaction: discord.Interaction):
        """Refresh the main ticket creation message"""
        if not await self._require_admin(interaction):
            return

        await interaction.response.defer(ephemeral=True)
        try:
            config = await self.db_manager.get_config()
        except Exception:
            logging.exception("TicketsCog: Cannot read main message configuration")
            await interaction.followup.send(t('tickets.messages.refresh_main_error'), ephemeral=True)
            return

        if not config:
            message = t('tickets.messages.refresh_main_no_config')
        elif not config.get('ticket_channel_id') or not config.get('main_message_id'):
            message = t('tickets.messages.refresh_main_config_incomplete')
        elif (channel := self.bot.get_channel(config['ticket_channel_id'])) is None:
            message = t('tickets.messages.refresh_main_channel_not_found')
        elif not self.ticket_types:
            message = t('tickets.messages.refresh_main_no_types')
        else:
            try:
                await self.recovery.refresh_main(channel, config['main_message_id'])
            except discord.NotFound:
                message = t('tickets.messages.refresh_main_message_not_found')
            except Exception:
                logging.exception("TicketsCog: Cannot refresh main message in %s", fmt_channel(channel))
                message = t('tickets.messages.refresh_main_update_error')
            else:
                avatar_status = (
                    t('tickets.messages.refresh_main_avatar_updated') if self.bot.user.avatar
                    else t('tickets.messages.refresh_main_no_avatar')
                )
                message = t('tickets.messages.refresh_main_success').format(
                    type_count=len(self.ticket_types), avatar_status=avatar_status,
                )
        await interaction.followup.send(message, ephemeral=True)

    # ================== Ticket Type Management Commands ==================

    @app_commands.command(
        name="tickets_add_type",
        description=locale_str(
            "Add a new ticket type",
            key="tickets.tickets_add_type.description",
        ),
    )
    async def add_ticket_type(self, interaction: discord.Interaction):
        """Add a new ticket type"""
        if not await self._require_admin(interaction):
            return

        modal = TicketTypeModal(self)
        await interaction.response.send_modal(modal)

    @app_commands.command(
        name="tickets_edit_type",
        description=locale_str(
            "Edit an existing ticket type",
            key="tickets.tickets_edit_type.description",
        ),
    )
    async def edit_ticket_type(self, interaction: discord.Interaction):
        """Edit an existing ticket type"""
        if not await self._require_admin(interaction):
            return

        if not self.ticket_types:
            await interaction.response.send_message(
                "❌ 没有可编辑的工单类型",
                ephemeral=True
            )
            return

        view = TypeSelectView(self, 'edit')
        await interaction.response.send_message(
            t('tickets.messages.ticket_type_edit_title'),
            view=view,
            ephemeral=True
        )

    @app_commands.command(
        name="tickets_delete_type",
        description=locale_str(
            "Delete a ticket type",
            key="tickets.tickets_delete_type.description",
        ),
    )
    async def delete_ticket_type(self, interaction: discord.Interaction):
        """Delete a ticket type"""
        if not await self._require_admin(interaction):
            return

        if not self.ticket_types:
            await interaction.response.send_message(
                "❌ 没有可删除的工单类型",
                ephemeral=True
            )
            return

        view = TypeSelectView(self, 'delete')
        await interaction.response.send_message(
            t('tickets.messages.ticket_type_delete_title'),
            view=view,
            ephemeral=True
        )

    def format_admin_list(self) -> discord.Embed:
        guild = self.bot.get_guild(self.main_conf['guild_id'])
        if not guild:
            raise ValueError("Could not find configured guild")

        embed = discord.Embed(title=t('tickets.messages.admin_list_title'), color=EmbedColors.DEFAULT)
        sections = [("全局管理员", self.conf)]
        sections.extend((f"{name} 管理员", data) for name, data in self.ticket_types.items())
        for title, settings in sections:
            embed.add_field(
                name=title,
                value=self._format_admin_entries(settings.get('admin_roles', []), settings.get('admin_users', []), guild),
                inline=False,
            )
        return embed

    def _format_admin_entries(self, role_ids: list, user_ids: list, guild: discord.Guild) -> str:
        """Helper method to format admin entries for each section."""
        lines = []

        if role_ids:
            lines.append(t('tickets.messages.admin_list_roles_header'))
            for role_id in role_ids:
                role = guild.get_role(role_id)
                if role:
                    lines.append(t('tickets.messages.admin_list_role_item').format(role=role.mention))

        if user_ids:
            if lines:
                lines.append("")
            lines.append(t('tickets.messages.admin_list_users_header'))
            for user_id in user_ids:
                user = self.bot.get_user(user_id)
                if user:
                    lines.append(t('tickets.messages.admin_list_user_item').format(user=user.mention))

        return "\n".join(lines) if lines else t('tickets.messages.admin_list_empty')

    async def _change_global_admin(self, key: str, target_id: int, action: str) -> bool:
        """Global grants live in YAML. Promotion also removes redundant per-type grants."""
        updated = deepcopy(self.conf)
        current = updated.setdefault(key, [])
        if (target_id in current) == (action == 'add'):
            return False
        if action == 'add':
            current.append(target_id)
        else:
            current.remove(target_id)

        # Keep the existing rights in memory and in SQLite until the YAML is durable.
        self.conf = await self.config.save_config('tickets', updated)
        self.conf.pop('ticket_types', None)
        if action == 'add':
            for name, data in self.ticket_types.items():
                if target_id in data.get(key, []):
                    scoped = {**data, key: [uid for uid in data[key] if uid != target_id]}
                    if not await self.db_manager.upsert_ticket_type(name, scoped):
                        raise RuntimeError("Could not remove redundant ticket type grant")
                    self.ticket_types[name] = scoped
        return True

    async def _change_type_admin(self, ticket_type: str, key: str, target_id: int, action: str) -> bool:
        data = self.ticket_types.get(ticket_type)
        if data is None:
            return False
        current = list(data.get(key, []))
        if action == 'add':
            if target_id in current:
                return False
            current.append(target_id)
        else:
            if target_id not in current:
                return False
            current.remove(target_id)
        if not await self.db_manager.upsert_ticket_type(ticket_type, {**data, key: current}):
            raise RuntimeError("Could not save ticket type grant")
        await self._refresh_ticket_types()
        return True

    async def change_admin(self, interaction, target, *, action, kind, ticket_type, snapshot):
        """Apply one selection and show the resulting global and per-type grants."""
        key = 'admin_roles' if kind == 'role' else 'admin_users'
        async with self._admin_lock:
            # A previously opened selection can outlive the caller's authority.
            if not await self.is_admin_for_type(interaction.user):
                await interaction.followup.send(t('tickets.messages.admin_no_permission'), ephemeral=True)
                return
            if ticket_type is not None and (snapshot is None or self.ticket_types.get(ticket_type) is not snapshot):
                await interaction.followup.send(t('tickets.messages.ticket_type_missing'), ephemeral=True)
                return
            if ticket_type is not None and action == 'add' and target.id in self.conf.get(key, []):
                notice = (t('tickets.messages.admin_global_role_exists') if kind == 'role'
                          else t('tickets.messages.admin_global_user_exists'))
                await interaction.followup.send(notice, ephemeral=True)
                return
            try:
                if ticket_type is None:
                    success = await self._change_global_admin(key, target.id, action)
                else:
                    success = await self._change_type_admin(ticket_type, key, target.id, action)
            except Exception:
                logging.exception("Could not complete ticket admin change by %s", fmt_user(interaction.user))
                await interaction.followup.send(t('tickets.messages.admin_save_failed'), ephemeral=True)
                return

        if not success:
            message = (t('tickets.messages.admin_add_failed', mention=target.mention) if action == 'add'
                       else t('tickets.messages.admin_remove_failed', mention=target.mention))
        elif ticket_type is None:
            message = (t('tickets.messages.admin_add_global', mention=target.mention) if action == 'add'
                       else t('tickets.messages.admin_remove_global', mention=target.mention))
        elif action == 'add':
            message = t('tickets.messages.admin_add_type', mention=target.mention, type=ticket_type)
        else:
            message = t('tickets.messages.admin_remove_type', mention=target.mention, type=ticket_type)
        await interaction.followup.send(message, ephemeral=True)
        await interaction.followup.send(embed=self.format_admin_list())
