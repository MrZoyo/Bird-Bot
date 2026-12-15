import logging
import asyncio
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.app_commands import locale_str
from discord.ext import commands, tasks

from bot.cogs.create_invitation.visibility import allowed_source, public_board_source, publicly_visible
from bot.cogs.teamup_art import teamup_thumbnail
from bot.utils import config, fmt_channel
from bot.utils.components_v2 import clear_legacy_message_payload
from bot.utils.channel_validator import check_channel_validity
from bot.utils.i18n import t
from bot.utils.mentions import strip_discord_mentions
from bot.utils.task_helpers import cancel_and_wait, wait_until_ready_or_stop
from bot.utils.teamup_display_manager import TeamupDisplayManager
from .rendering import Entry, build_pages


class TeamupDisplayCog(commands.Cog):
    """Teamup information display board functionality"""

    def __init__(self, bot):
        self.bot = bot
        self.main_config = config.get_config('main')
        self.db_path = self.main_config['db_path']
        self.db_manager = TeamupDisplayManager(self.db_path)

        # Data fields stay in YAML; the messages subtree lives in
        # bot/locales/zh_CN/teamup_display.yaml and is read via t().
        conf = config.get_config('teamup_display')
        self.display_config = conf['display']
        self.max_content_length = self.display_config['max_content_length']
        self.embed_color = self.display_config['embed_color']
        self.refresh_interval = self.display_config['refresh_interval_minutes']
        self.invitation_expire_minutes = max(1, int(self.display_config.get('invitation_expire_minutes', 5)))
        self.create_channel_id = config.get_config('invitation', silent=True).get('default_create_room_channel_id')

    async def cog_load(self):
        await self.db_manager.init_tables()
        self._refresh_lock = asyncio.Lock()
        self.refresh_displays.start()
    
    async def cog_unload(self):
        await cancel_and_wait(self.refresh_displays)
    
    @tasks.loop(minutes=2)
    async def refresh_displays(self):
        """Periodically refresh all display boards"""
        try:
            # Clean up expired invitations
            cleaned_count = await self.db_manager.cleanup_expired_invitations()
            if cleaned_count > 0:
                # Log to room activity log
                room_logger = logging.getLogger('room_activity')
                room_logger.info(f"Cleaned up {cleaned_count} completed invitation history")
            
            await self.refresh_all_boards()

        except Exception as e:
            logging.error(f"Failed to refresh display boards: {e}")
    
    @refresh_displays.before_loop
    async def before_refresh(self):
        """Wait for bot to be ready before starting scheduled tasks"""
        await wait_until_ready_or_stop(
            self.bot,
            self.refresh_displays,
            'TeamupDisplayCog.refresh_displays',
        )
    
    def format_time_ago(self, created_at: str) -> str:
        """Format time using Discord's relative time display"""
        try:
            # Parse time string from database and convert to datetime object
            created_time = datetime.strptime(created_at, '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
            # Use Discord's relative time formatting
            return discord.utils.format_dt(created_time, style='R')
        except Exception:
            return t('teamup_display.messages.time_just_now')
    
    def _entry(self, invitation, game: str) -> Entry | None:
        channel = self.bot.get_channel(invitation['voice_channel_id'])
        guild_id = self.main_config['guild_id']
        source = self.bot.get_channel(invitation['invitation_channel_id'])
        ignored = config.get_config('invitation', silent=True).get('ignore_channel_ids', ())
        if (not allowed_source(source, guild_id, ignored)
                or not publicly_visible(channel, guild_id)
                or (source.id != channel.id and not public_board_source(source, guild_id))):
            # Local invitations stay operable. Do not copy restricted content to shared boards.
            return None
        user = channel.guild.get_member(invitation['user_id']) or self.bot.get_user(invitation['user_id'])
        name = strip_discord_mentions(user.display_name) if user else ''
        name = ' '.join(name.split())[:64] or t('teamup_display.messages.unknown_user')
        content = ' '.join(strip_discord_mentions(invitation['message_content']).split())
        content = content or t('invitation.default_invite_embed_title')
        limit = max(4, min(self.max_content_length, 256))
        if len(content) > limit:
            content = content[:limit-3] + '...'
        text = t(
            'teamup_display.messages.entry', content=discord.utils.escape_markdown(content),
            name=discord.utils.escape_markdown(name), count=len(channel.members),
            time=self.format_time_ago(invitation['created_at']),
        )
        return Entry(game, text, f"https://discord.com/channels/{channel.guild.id}/{channel.id}")

    async def create_display_pages(self) -> list[discord.ui.LayoutView]:
        invitations = await self.db_manager.get_active_invitations(self.invitation_expire_minutes)
        game_types = await self.db_manager.get_all_game_types()
        # Multiple source channels can share a game. Preserve the configured order,
        # and newest-first DB order inside each game, without duplicating entries.
        groups = {game: [] for game in game_types.values()}
        general = t('teamup_display.messages.general_teamup_title')
        groups.setdefault(general, [])
        for invitation in invitations:
            game = invitation.get('game_type')
            if not game or game not in groups:
                game = general
            entry = self._entry(invitation, game[:128])
            if entry:
                groups[game].append(entry)
        entries = [entry for group in groups.values() for entry in group]
        guild = self.bot.get_guild(self.main_config['guild_id'])
        create_url = None
        if not entries and guild and self.create_channel_id:
            create_url = f"https://discord.com/channels/{guild.id}/{self.create_channel_id}"
        # The same set of invitations should not flicker on periodic refreshes.
        key = invitations[0]['id'] if invitations else datetime.now(timezone.utc).date()
        thumbnail = teamup_thumbnail(self.bot, guild=guild, key=key)
        return build_pages(entries, color=self.embed_color, thumbnail=thumbnail, create_url=create_url)

    async def _send_page(self, channel, view, *, primary=False):
        message = await channel.send(view=view, allowed_mentions=discord.AllowedMentions.none())
        try:
            if primary:
                if not await self.db_manager.save_display_board(channel.id, message.id):
                    raise RuntimeError('Could not register team-up board')
            else:
                await self.db_manager.save_extra_page(channel.id, message.id)
        except Exception:
            # Only undo the newly sent page, never a pre-existing message.
            await message.delete()
            raise

    async def _sync_pages(self, channel, message_id, pages):
        extra_ids = await self.db_manager.get_extra_pages(channel.id)
        # Reuse surviving messages in chronological order. A deleted middle page
        # shifts later content forward, so only the tail ever needs appending.
        index = 0
        missing_primary = False
        for mid in ([message_id] if message_id else []) + extra_ids:
            try:
                message = await channel.fetch_message(mid)
                if message.author.id != self.bot.user.id:
                    logging.warning("Unexpected board author in %s, skipping message %s", fmt_channel(channel), mid)
                    return False
                if not missing_primary and index < len(pages):
                    await message.edit(**clear_legacy_message_payload(), view=pages[index],
                                       allowed_mentions=discord.AllowedMentions.none())
                    index += 1
                    continue
                await message.delete()
            except discord.NotFound as exc:
                if exc.code != 10008:
                    raise
                if mid == message_id:
                    missing_primary = True
                    continue
            await self.db_manager.remove_extra_page(channel.id, mid)
        if missing_primary:
            return await self.db_manager.remove_display_board(channel.id)
        for view in pages[index:]:
            await self._send_page(channel, view, primary=not message_id and index == 0)
            index += 1
        return True

    async def update_display_board(self, channel_id: int, message_id: int):
        channel = self.bot.get_channel(channel_id)
        if not channel or channel.guild.id != self.main_config['guild_id']:
            logging.warning("Display board channel not found in configured guild: %s", fmt_channel(channel_id))
            return False
        try:
            return await self._sync_pages(channel, message_id, await self.create_display_pages())
        except Exception:
            logging.exception("Failed to refresh team-up board %s in %s", message_id, fmt_channel(channel))
            return False

    async def refresh_all_boards(self):
        # Serialize renders, so a slower old render cannot overwrite a newer one.
        async with self._refresh_lock:
            success = True
            for channel_id, message_id in await self.db_manager.get_all_display_boards():
                if not await self.update_display_board(channel_id, message_id):
                    success = False
            return success

    @app_commands.command(
        name="teamup_init",
        description=locale_str(
            "Create teamup display board in specified channel",
            key="teamup_display.teamup_init.description",
        ),
    )
    @app_commands.describe(
        channel=locale_str(
            "Channel where to create the display board",
            key="teamup_display.teamup_init.params.channel",
        ),
    )
    async def teamup_init(self, interaction: discord.Interaction, channel: discord.TextChannel):
        """Initialize teamup display board"""
        if not await check_channel_validity(interaction):
            return
        
        await interaction.response.defer()
        
        try:
            # Check permissions
            if channel.guild.id != self.main_config['guild_id'] or not channel.permissions_for(interaction.guild.me).send_messages:
                await interaction.followup.send(t('teamup_display.messages.permission_error'), ephemeral=True)
                return
            
            async with self._refresh_lock:
                existing = await self.db_manager.get_display_board(channel.id)
                pages = await self.create_display_pages()
                success = await self._sync_pages(channel, existing[0] if existing else None, pages)
                if existing and success and not await self.db_manager.get_display_board(channel.id):
                    # An explicitly requested reinitialization may replace a deleted primary.
                    success = await self._sync_pages(channel, None, pages)

            if success:
                await interaction.followup.send(
                    f"{t('teamup_display.messages.init_success')}\n"
                    f"{t('teamup_display.messages.board_created_in')} {channel.mention}"
                )
            else:
                await interaction.followup.send(t('teamup_display.messages.init_error'), ephemeral=True)
            
        except Exception as e:
            logging.error(f"Failed to create display board: {e}")
            await interaction.followup.send(t('teamup_display.messages.init_error'), ephemeral=True)
    
    @app_commands.command(
        name="teamup_type_add",
        description=locale_str(
            "Add game type with corresponding channel",
            key="teamup_display.teamup_type_add.description",
        ),
    )
    @app_commands.describe(
        channel=locale_str(
            "Channel for sending teamup messages",
            key="teamup_display.teamup_type_add.params.channel",
        ),
        game_type=locale_str(
            "Game type name",
            key="teamup_display.teamup_type_add.params.game_type",
        ),
    )
    async def teamup_type_add(self, interaction: discord.Interaction, channel: discord.TextChannel, game_type: str):
        """Add game type configuration"""
        if not await check_channel_validity(interaction):
            return
        
        await interaction.response.defer()
        
        try:
            success = await self.db_manager.add_game_type(channel.id, game_type)
            
            if success:
                embed = await self.create_game_types_embed()
                embed.title = t('teamup_display.messages.type_add_success')
                embed.description = t('teamup_display.messages.channel_set_as_type').format(
                    channel_mention=channel.mention, game_type=game_type
                ) + "\n\n" + (embed.description or "")
                await interaction.followup.send(embed=embed)
            else:
                await interaction.followup.send(t('teamup_display.messages.type_add_error'), ephemeral=True)
            
        except Exception as e:
            logging.error(f"Failed to add game type: {e}")
            await interaction.followup.send(t('teamup_display.messages.type_add_error'), ephemeral=True)
    
    @app_commands.command(
        name="teamup_type_delete",
        description=locale_str(
            "Delete game type configuration",
            key="teamup_display.teamup_type_delete.description",
        ),
    )
    @app_commands.describe(
        channel=locale_str(
            "Select channel to delete configuration for (if channel still exists)",
            key="teamup_display.teamup_type_delete.params.channel",
        ),
        channel_id=locale_str(
            "Enter channel ID manually (if channel was deleted)",
            key="teamup_display.teamup_type_delete.params.channel_id",
        ),
    )
    async def teamup_type_delete(
        self, 
        interaction: discord.Interaction, 
        channel: discord.TextChannel = None,
        channel_id: str = None
    ):
        """Delete game type configuration"""
        if not await check_channel_validity(interaction):
            return
        
        # Parameter validation: at least one must be provided
        if not channel and not channel_id:
            await interaction.response.send_message(
                "Please provide either a channel selection or channel ID.", 
                ephemeral=True
            )
            return
        
        await interaction.response.defer()
        
        try:
            # Determine target channel ID (prioritize channel_id if both provided)
            if channel_id:
                try:
                    target_channel_id = int(channel_id)
                except ValueError:
                    await interaction.followup.send(t('teamup_display.messages.invalid_channel'), ephemeral=True)
                    return
                
            else:
                target_channel_id = channel.id
            
            success = await self.db_manager.remove_game_type(target_channel_id)
            
            if success:
                embed = await self.create_game_types_embed()
                embed.title = t('teamup_display.messages.type_delete_success')
                embed.description = t('teamup_display.messages.channel_type_deleted').format(
                    channel_id=target_channel_id
                ) + "\n\n" + (embed.description or "")
                await interaction.followup.send(embed=embed)
            else:
                await interaction.followup.send(t('teamup_display.messages.type_delete_error'), ephemeral=True)
            
        except Exception as e:
            logging.error(f"Failed to delete game type: {e}")
            await interaction.followup.send(t('teamup_display.messages.type_delete_error'), ephemeral=True)
    
    @app_commands.command(
        name="teamup_type_list",
        description=locale_str(
            "View all game type configurations",
            key="teamup_display.teamup_type_list.description",
        ),
    )
    async def teamup_type_list(self, interaction: discord.Interaction):
        """List all game type configurations"""
        if not await check_channel_validity(interaction):
            return
        
        await interaction.response.defer()
        embed = await self.create_game_types_embed()
        await interaction.followup.send(embed=embed)
    
    async def create_game_types_embed(self) -> discord.Embed:
        """Create game type configuration display embed"""
        embed = discord.Embed(
            title=t('teamup_display.messages.type_list_title'),
            color=self.embed_color
        )
        
        game_types = await self.db_manager.get_all_game_types()
        
        if not game_types:
            embed.description = t('teamup_display.messages.type_list_empty')
            return embed
        
        type_list = []
        for channel_id, game_type in game_types.items():
            channel = self.bot.get_channel(channel_id)
            if channel:
                type_list.append(f"• **{game_type}** - {channel.mention}")
            else:
                type_list.append(f"• **{game_type}** - <#{channel_id}> {t('teamup_display.messages.channel_not_exist')}")
        
        embed.description = "\n".join(type_list)
        return embed
