import asyncio
import logging
import random
import tempfile

import discord
from discord import app_commands
from discord.app_commands import locale_str
from discord.ext import commands, tasks
from discord.utils import format_dt

from bot.utils import GiveawayDatabaseManager, check_channel_validity, config, fmt_channel, fmt_user
from bot.utils.i18n import t
from bot.utils.task_helpers import cancel_and_wait, wait_until_ready_or_stop

from .editing import GiveawayEditView, giveaway_deadline, giveaway_is_closed
from .modals import GiveawayCreateModal, GiveawayDraftState
from .views import (
    GiveawayCheckParticipantView, GiveawayPanelView, GiveawayParticipationView, format_participant_count, winner_pages,
)


class GiveawayCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.giveaways = {}
        self._giveaway_locks = {}

        self.main_config = config.get_config('main')
        self.db_path = self.main_config['db_path']
        self.db = GiveawayDatabaseManager(self.db_path)

        self.conf = config.get_config('giveaway')
        self.giveaway_channel_id = self.conf['giveaway_channel_id']
        self.giveaway_embed_end_label = t('giveaway.giveaway_embed_end_label')
        self.giveaway_embed_winner_title = t('giveaway.giveaway_embed_winner_title')
        self.giveaway_embed_no_winner = t('giveaway.giveaway_embed_no_winner')
        self.giveaway_embed_cancel_label = t('giveaway.giveaway_embed_cancel_label')
        self.giveaway_embed_earlyend_label = t('giveaway.giveaway_embed_earlyend_label')
        self.giveaway_embed_time_extend_label = t('giveaway.giveaway_embed_time_extend_label')
        self.giveaway_embed_timeend_title = t('giveaway.giveaway_embed_timeend_title')
        self.giveaway_win_public_message = t('giveaway.giveaway_win_public_message')
        self.giveaway_win_private_message = t('giveaway.giveaway_win_private_message')
        self.giveaway_fail_message = t('giveaway.giveaway_fail_message')

    async def cog_load(self):
        await self.db.initialize_database()
        self.check_giveaways.start()

    async def cog_unload(self):
        await cancel_and_wait(self.check_giveaways)

    def giveaway_lock(self, giveaway_id):
        # SQLite stores a numeric ID even when a legacy panel includes leading zeroes.
        key = str(giveaway_id).strip()
        if key.isdecimal():
            key = str(int(key))
        return self._giveaway_locks.setdefault(key, asyncio.Lock())

    async def draw_winners(self, giveaway_id, winner_number):
        # Older panels may have recorded the same participant more than once.
        ids = list(dict.fromkeys(await self.fetch_participant_ids(giveaway_id)))
        return random.sample(ids, min(winner_number, len(ids)))

    @tasks.loop(seconds=30)
    async def check_giveaways(self):
        if self.bot.is_closed():
            return
        try:
            giveaways = await self.fetch_all_giveaways(is_end=False)
        except Exception:
            logging.exception("Could not load active giveaways")
            return

        for giveaway_id, *_ in giveaways:
            try:
                async with self.giveaway_lock(giveaway_id):
                    record = await self.fetch_giveaway(giveaway_id)
                    if record and not record['is_end'] and giveaway_is_closed(record):
                        await self._finish_locked(record, early=False)
            except Exception:
                logging.exception("Could not finish giveaway %s", giveaway_id)

    @check_giveaways.before_loop
    async def before_check_giveaways(self):
        await wait_until_ready_or_stop(
            self.bot,
            self.check_giveaways,
            'GiveawayCog.check_giveaways',
        )

    async def fetch_all_giveaways(self, is_end=True):
        return await self.db.fetch_all_giveaways(include_ended=is_end)

    def _uses_components_v2(self, giveaway_details) -> bool:
        return int(giveaway_details.get('ui_version') or 1) >= 2

    def _format_winner_mentions(self, winners):
        return [
            f"<@{winner_id}>"
            for winner_id in winners
            if winner_id is not None and winner_id != 0
        ]

    def _build_giveaway_panel_view(
        self,
        giveaway_details,
        *,
        status="open",
        winners=None,
        disabled=False,
    ):
        participant_count = len(self._participants(giveaway_details))
        view = GiveawayPanelView(
            self.bot,
            giveaway_details['giveaway_id'],
            self.giveaway_channel_id,
            record=giveaway_details,
            participant_count=participant_count,
            status=status,
            winners=winners or [],
            disabled=disabled,
        )
        view.message_id = giveaway_details['message_id']
        return view

    @staticmethod
    async def _edit_panel(message, embed, view):
        # Retry an idempotent edit once, never a public post, replacement message or DM.
        try:
            await message.edit(embed=embed, view=view)
        except discord.HTTPException as error:
            if error.status < 500:
                raise
            await message.edit(embed=embed, view=view)

    async def edit_giveaway_panel_message(self, message, view):
        embed = view.format_embed()
        try:
            await self._edit_panel(message, embed, view)
            return message
        except discord.HTTPException as error:
            if not self._is_components_v2_edit_error(error):
                raise

            channel = getattr(message, 'channel', None)
            if channel is None:
                raise

            logging.warning(
                "Recreating giveaway %s because Discord rejected converting "
                "an existing Components v2 message back to an embed.",
                view.giveaway_id,
            )
            replacement = await channel.send(embed=embed, view=view)
            view.message_id = replacement.id
            await self.db.update_giveaway_message_id(view.giveaway_id, replacement.id)
            if view.status == 'open':
                await self.db.save_giveaway_view(
                    view.giveaway_id, view.giveaway_channel_id, replacement.id,
                )
            try:
                await message.delete()
            except discord.HTTPException:
                logging.warning(
                    "Could not delete replaced giveaway message %s",
                    getattr(message, 'id', 'unknown'),
                    exc_info=True,
                )
            return replacement

    def _is_components_v2_edit_error(self, error: discord.HTTPException) -> bool:
        message = str(error).lower()
        return "components v2" in message or "is_components_v2" in message

    async def mark_giveaway_as_ended(self, giveaway_id):
        logging.info(f"Marking giveaway {giveaway_id} as ended")
        await self.db.mark_giveaway_as_ended(giveaway_id)
        await self.cleanup_ended_giveaways()

    @app_commands.command(
        name="ga_create",
        description=locale_str(
            "Create a new giveaway",
            key="giveaway.ga_create.description",
        ),
    )
    async def create_giveaway(self, interaction: discord.Interaction):
        if not await check_channel_validity(interaction, ephemeral=False):
            return

        state = GiveawayDraftState(
            creator_id=interaction.user.id,
            giveaway_channel_id=self.giveaway_channel_id,
            default_provider=t('giveaway.giveaway_default_provider'),
        )
        form = GiveawayCreateModal(self.bot, self.db, state)
        await interaction.response.send_modal(form)

    @app_commands.command(
        name="check_giveaway",
        description=locale_str(
            "Check all current giveaways",
            key="giveaway.check_giveaway.description",
        ),
    )
    async def check_giveaway(self, interaction: discord.Interaction):
        if not await check_channel_validity(interaction, ephemeral=False):
            return

        giveaways = await self.fetch_all_giveaways()

        with tempfile.NamedTemporaryFile(mode='w+', delete=False, suffix=".txt") as temp:
            for giveaway in giveaways:
                temp.write(f"{giveaway}\n")
            temp.flush()  # Ensure data is written to disk
            temp.seek(0)  # Reset file pointer to the beginning for reading

            # Create a discord file object directly from the temporary file
            discord_file = discord.File(temp.name, filename="giveaways.txt")
            await interaction.response.send_message("Here are all the current giveaways:", file=discord_file)

        # File will be automatically deleted when exiting the with block

    @staticmethod
    def _participants(record):
        return [pid for pid in (record.get('participant_ids') or '').split(',') if pid]

    async def change_participation(self, giveaway_id, participant_id, *, join):
        async with self.giveaway_lock(giveaway_id):
            record = await self.fetch_giveaway(giveaway_id)
            if giveaway_is_closed(record):
                return 'closed'
            if join:
                if str(participant_id) in self._participants(record):
                    return 'already_joined'
                eligible = await self.check_participant_eligibility(record, participant_id)
                if eligible is None:
                    return 'unavailable'
                if not eligible:
                    return 'ineligible'
            changed = await self.db.change_participant(
                giveaway_id, participant_id, join=join, deadline=giveaway_deadline(record),
            )
            if not changed:
                return 'closed'
            return 'joined' if join else 'left'

    async def check_participant_eligibility(self, record, participant_id):
        message_req = record['message_req'] or 0
        reaction_req = record['reaction_req'] or 0
        timespent_req = record['timespent_req'] or 0
        if not any((message_req, reaction_req, timespent_req)):
            return True
        if not self.bot.get_cog('AchievementCog'):
            return None
        try:
            counters = await self.db.fetch_user_achievements(participant_id)
        except Exception:
            logging.exception("Cannot check giveaway eligibility for %s", fmt_user(participant_id))
            return None
        if counters is None:
            return False
        _, message_count, reaction_count, time_spent, _giveaway_count = counters
        return (message_count >= message_req
                and reaction_count >= reaction_req
                and time_spent >= timespent_req)

    async def refresh_participants(self, giveaway_id):
        # The acknowledgement may have raced a draw, panel replacement or edit.
        async with self.giveaway_lock(giveaway_id):
            record = await self.fetch_giveaway(giveaway_id)
            if giveaway_is_closed(record):
                return
            channel = self.bot.get_channel(self.giveaway_channel_id)
            if channel is None:
                logging.error("Giveaway channel %s not found", fmt_channel(self.giveaway_channel_id))
                return
            message = await channel.fetch_message(int(record['message_id']))
            if self._uses_components_v2(record):
                view = self._build_giveaway_panel_view(record)
                self.giveaways[giveaway_id] = view
                await self.edit_giveaway_panel_message(message, view)
                return
            embed = message.embeds[0]
            for index, field in enumerate(embed.fields):
                if field.name == t('giveaway.giveaway_embed_participants_title'):
                    count = format_participant_count(
                        len(self._participants(record)), t('giveaway.giveaway_embed_participants_text'),
                    )
                    embed.set_field_at(index, name=field.name, value=count, inline=True)
                    await message.edit(embed=embed)
                    break

    async def fetch_participant_ids(self, giveaway_id):
        return await self.db.fetch_participant_ids(giveaway_id)

    async def fetch_winner_ids(self, giveaway_id):
        return await self.db.fetch_winner_ids(giveaway_id)

    async def get_participant_count(self, giveaway_id):
        participant_ids = await self.fetch_participant_ids(giveaway_id)
        return len(participant_ids)

    async def fetch_giveaway(self, giveaway_id):
        # SQLite would also match e.g. "+1", "1.0" and "1e0" under different locks.
        if not str(giveaway_id).strip().isdecimal():
            return None
        return await self.db.fetch_giveaway(giveaway_id)

    @app_commands.command(
        name="ga_cancel",
        description=locale_str(
            "Cancel a giveaway without selecting winners",
            key="giveaway.ga_cancel.description",
        ),
    )
    @app_commands.describe(
        giveaway_id=locale_str(
            "Enter the giveaway ID to cancel",
            key="giveaway.ga_cancel.params.giveaway_id",
        ),
    )
    async def cancel_giveaway(self, interaction: discord.Interaction, giveaway_id: str):
        if not await check_channel_validity(interaction, ephemeral=False):
            return
        await interaction.response.defer()
        async with self.giveaway_lock(giveaway_id):
            await self._cancel_giveaway_locked(interaction, giveaway_id)

    async def _cancel_giveaway_locked(self, interaction, giveaway_id):
        # Fetch the giveaway details from the database
        giveaway_details = await self.fetch_giveaway(giveaway_id)

        if giveaway_details is None:
            # The giveaway does not exist
            await interaction.followup.send(f"Giveaway {giveaway_id} does not exist.")
        elif giveaway_details['is_end']:
            # The giveaway has already ended
            await interaction.followup.send(f"Giveaway {giveaway_id} has already ended.")
        else:
            # The giveaway is not ended, so cancel it
            # Mark the giveaway as ended in the database
            await self.mark_giveaway_as_ended(giveaway_id)

            # Fetch the giveaway message
            channel = self.bot.get_channel(self.giveaway_channel_id)
            message = await channel.fetch_message(giveaway_details['message_id'])

            if self._uses_components_v2(giveaway_details):
                view = self._build_giveaway_panel_view(
                    giveaway_details,
                    status="cancelled",
                    disabled=True,
                )
                view.message_id = message.id
                await self.edit_giveaway_panel_message(message, view)
            else:
                # Update the embed to indicate that the giveaway is cancelled
                embed = message.embeds[0]
                embed.title = self.giveaway_embed_cancel_label + embed.title
                embed.color = discord.Color.orange()

                # Create a new instance of GiveawayParticipationView and set the message_id attribute
                view = GiveawayParticipationView(self.bot, giveaway_id, self.giveaway_channel_id)
                view.message_id = message.id
                view.disable_all_buttons()

                # Edit the message with the disabled view
                await message.edit(embed=embed, view=view)

            await interaction.followup.send(f"Giveaway {giveaway_id} has been cancelled.")

    @app_commands.command(
        name="ga_end",
        description=locale_str(
            "End a giveaway early and select the winner",
            key="giveaway.ga_end.description",
        ),
    )
    @app_commands.describe(
        giveaway_id=locale_str(
            "Enter the giveaway ID to end",
            key="giveaway.ga_end.params.giveaway_id",
        ),
    )
    async def end_giveaway(self, interaction: discord.Interaction, giveaway_id: str):
        if not await check_channel_validity(interaction, ephemeral=False):
            return
        await interaction.response.defer()
        async with self.giveaway_lock(giveaway_id):
            record = await self.fetch_giveaway(giveaway_id)
            if record is None:
                reply = f"Giveaway {giveaway_id} does not exist."
            elif record['is_end'] or not await self._finish_locked(record, early=True):
                reply = f"Giveaway {giveaway_id} has already ended."
            else:
                reply = f"Giveaway {giveaway_id} has been ended early."
        await interaction.followup.send(reply)

    async def _finish_locked(self, record, *, early):
        giveaway_id = record['giveaway_id']
        winners = await self.draw_winners(giveaway_id, record['winner_number'])
        if not await self.db.update_giveaway_winners(giveaway_id, winners):
            return False

        record['is_end'] = 1
        try:
            await self.notify_winners(winners, record['prizes'], giveaway_id)
        except Exception:
            logging.exception("Giveaway %s settled but notifications failed", giveaway_id)
        try:
            await self._show_result(record, winners, early=early)
        except Exception:
            logging.exception("Giveaway %s settled but panel update failed", giveaway_id)
        await self.cleanup_ended_giveaways()
        return True

    async def _show_result(self, record, winners, *, early):
        giveaway_id = record['giveaway_id']
        channel = self.bot.get_channel(self.giveaway_channel_id)
        if channel is None:
            logging.error("Giveaway channel %s not found", fmt_channel(self.giveaway_channel_id))
            return
        message = await channel.fetch_message(int(record['message_id']))
        mentions = self._format_winner_mentions(winners)
        if self._uses_components_v2(record):
            view = self._build_giveaway_panel_view(
                record, status='earlyended' if early else 'ended', winners=mentions, disabled=True,
            )
            await self.edit_giveaway_panel_message(message, view)
        else:
            embed = message.embeds[0].copy()
            prefix = self.giveaway_embed_earlyend_label if early else self.giveaway_embed_end_label
            embed.title = prefix + embed.title
            for page in winner_pages(mentions or [self.giveaway_embed_no_winner]):
                embed.add_field(name=self.giveaway_embed_winner_title, value=page, inline=False)
            embed.color = discord.Color.red()
            view = GiveawayParticipationView(self.bot, giveaway_id, self.giveaway_channel_id)
            view.message_id = message.id
            view.disable_all_buttons()
            await self._edit_panel(message, embed, view)

    @app_commands.command(
        name="ga_time_extend",
        description=locale_str(
            "Extend the time of a giveaway",
            key="giveaway.ga_time_extend.description",
        ),
    )
    @app_commands.describe(
        giveaway_id=locale_str(
            "Enter the giveaway ID to extend",
            key="giveaway.ga_time_extend.params.giveaway_id",
        ),
        time=locale_str(
            "Enter the time to extend the giveaway by (in minutes)",
            key="giveaway.ga_time_extend.params.time",
        ),
    )
    async def extend_giveaway(self, interaction: discord.Interaction, giveaway_id: str, time: int):
        if not await check_channel_validity(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        async with self.giveaway_lock(giveaway_id):
            await self._extend_giveaway_locked(interaction, giveaway_id, time)

    async def _extend_giveaway_locked(self, interaction, giveaway_id, time):
        current = await self.fetch_giveaway(giveaway_id)
        if giveaway_is_closed(current):
            await interaction.followup.send(t('giveaway.giveaway_edit_closed_message'), ephemeral=True)
            return
        proposed = {**current, 'duration': current['duration'] + time}
        try:
            deadline = format_dt(giveaway_deadline(proposed), style='F') if time > 0 else None
        except (OverflowError, OSError, ValueError):
            deadline = None
        if not deadline:
            await interaction.followup.send(t('giveaway.extension_invalid'), ephemeral=True)
            return
        if not await self.db.update_giveaway_settings(
            current, {'duration': proposed['duration']}, deadline=giveaway_deadline(current),
        ):
            await interaction.followup.send(t('giveaway.giveaway_edit_stale_message'), ephemeral=True)
            return

        if await self._refresh_deadline(proposed):
            await interaction.followup.send(t('giveaway.extension_saved', giveaway_id=giveaway_id, deadline=deadline))
            return

        async def retry(request):
            if request.user.id != interaction.user.id:
                await request.response.send_message(t('giveaway.giveaway_edit_owner_only_message'), ephemeral=True)
                return
            if not await check_channel_validity(request):
                return
            await request.response.defer()
            async with self.giveaway_lock(giveaway_id):
                latest = await self.fetch_giveaway(giveaway_id)
                if giveaway_is_closed(latest):
                    await request.edit_original_response(content=t('giveaway.giveaway_edit_closed_message'), view=None)
                elif await self._refresh_deadline(latest):
                    await request.edit_original_response(content=t('giveaway.refresh_done'), view=None)
                else:
                    await request.followup.send(t('giveaway.refresh_failed'), ephemeral=True)

        button = discord.ui.Button(label=t('giveaway.refresh_button'))
        button.callback = retry
        await interaction.followup.send(
            t('giveaway.extension_pending', giveaway_id=giveaway_id, deadline=deadline),
            view=discord.ui.View().add_item(button), ephemeral=True,
        )

    async def _refresh_deadline(self, record):
        try:
            channel = self.bot.get_channel(self.giveaway_channel_id)
            if channel is None:
                return False
            message = await channel.fetch_message(int(record['message_id']))
            if self._uses_components_v2(record):
                view = self._build_giveaway_panel_view(record)
                await self.edit_giveaway_panel_message(message, view)
            else:
                embed = message.embeds[0].copy()
                if not embed.title.endswith(self.giveaway_embed_time_extend_label):
                    embed.title += self.giveaway_embed_time_extend_label
                embed.set_field_at(1, name=self.giveaway_embed_timeend_title,
                                   value=format_dt(giveaway_deadline(record), style='R'), inline=True)
                await message.edit(embed=embed)
            return True
        except Exception:
            logging.exception("Could not display deadline for giveaway %s", record['giveaway_id'])
            return False

    @app_commands.command(
        name="ga_participant",
        description=locale_str(
            "Fetch all participants for a giveaway",
            key="giveaway.ga_participant.description",
        ),
    )
    @app_commands.describe(
        giveaway_id=locale_str(
            "Enter the giveaway ID to fetch participants for",
            key="giveaway.ga_participant.params.giveaway_id",
        ),
    )
    async def ga_participant(self, interaction: discord.Interaction, giveaway_id: str):
        if not await check_channel_validity(interaction, ephemeral=False):
            return

        if await self.fetch_giveaway(giveaway_id) is None:
            await interaction.response.send_message(f"Giveaway {giveaway_id} does not exist.")
            return

        participant_ids = await self.fetch_participant_ids(giveaway_id)
        if not participant_ids:
            await interaction.response.send_message(f"No participants found for giveaway {giveaway_id}.")
            return

        view = GiveawayCheckParticipantView(giveaway_id, participant_ids)
        await interaction.response.send_message(
            content=f"Participants for giveaway {giveaway_id}:", embed=view.format_page(), view=view,
        )

    @app_commands.command(
        name="ga_change",
        description=locale_str(
            "Edit an active giveaway with a confirmation panel",
            key="giveaway.ga_change.description",
        ),
    )
    @app_commands.describe(
        giveaway_id=locale_str(
            "Enter the giveaway ID to modify",
            key="giveaway.ga_change.params.giveaway_id",
        ),
    )
    async def ga_change(self, interaction: discord.Interaction, giveaway_id: str):
        if not await check_channel_validity(interaction, ephemeral=True):
            return
        await interaction.response.defer(ephemeral=True)
        record = await self.fetch_giveaway(giveaway_id)
        if giveaway_is_closed(record):
            await interaction.followup.send(t('giveaway.giveaway_edit_closed_message'), ephemeral=True)
            return
        view = GiveawayEditView(self, record, interaction.user.id)
        await interaction.followup.send(embed=view.format_embed(), view=view, ephemeral=True)

    @app_commands.command(
        name="ga_sendtowinner",
        description=locale_str(
            "Send a message to all winners of a giveaway",
            key="giveaway.ga_sendtowinner.description",
        ),
    )
    @app_commands.describe(
        giveaway_id=locale_str(
            "Enter the giveaway ID to fetch winners for",
            key="giveaway.ga_sendtowinner.params.giveaway_id",
        ),
        message=locale_str(
            "Enter the message to send to winners",
            key="giveaway.ga_sendtowinner.params.message",
        ),
    )
    async def ga_sendtowinner(self, interaction: discord.Interaction, giveaway_id: str, message: str):
        """ Send a message to all winners of a giveaway"""
        if not await check_channel_validity(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        if not message.strip() or len(message.encode('utf-16-le')) > 4000:
            await interaction.followup.send(t('giveaway.dm_invalid'), ephemeral=True)
            return
        winner_ids = await self.fetch_winner_ids(giveaway_id)
        if not winner_ids:
            await interaction.followup.send(t('giveaway.giveaway_embed_no_winner'), ephemeral=True)
            return
        failed = []
        for winner_id in winner_ids:
            try:
                winner = await self.bot.fetch_user(winner_id)
                await winner.send(content=message)
            except (discord.HTTPException, OSError):
                failed.append(winner_id)
        await interaction.followup.send(
            t('giveaway.dm_summary', sent=len(winner_ids) - len(failed), failed=len(failed)), ephemeral=True,
        )
        for page in winner_pages(self._format_winner_mentions(failed)):
            await interaction.followup.send(t('giveaway.dm_failed', users=page), ephemeral=True,
                                            allowed_mentions=discord.AllowedMentions.none())

    async def update_giveaway_description(self, giveaway_id, new_description):
        await self.db.update_giveaway_description(giveaway_id, new_description)

    async def cleanup_ended_giveaways(self):
        logging.info("Cleaning up ended giveaways...")
        await self.db.cleanup_ended_giveaway_views()

    async def load_giveaways(self):
        records = await self.db.load_giveaway_views()
        for giveaway_id, giveaway_channel_id, _ in records:
            try:
                async with self.giveaway_lock(giveaway_id):
                    record = await self.fetch_giveaway(giveaway_id)
                    if giveaway_is_closed(record):
                        continue
                    channel = self.bot.get_channel(int(giveaway_channel_id))
                    if channel is None:
                        logging.error("Giveaway channel %s not found", fmt_channel(giveaway_channel_id))
                        continue
                    message = await channel.fetch_message(int(record['message_id']))
                    if self._uses_components_v2(record):
                        view = self._build_giveaway_panel_view(record)
                        await self.edit_giveaway_panel_message(message, view)
                    else:
                        view = GiveawayParticipationView(self.bot, giveaway_id, giveaway_channel_id)
                        view.message_id = message.id
                        await message.edit(view=view)
                    self.giveaways[giveaway_id] = view
            except Exception:
                logging.exception("Could not restore giveaway %s", giveaway_id)

    async def notify_winners(self, winners, prizes, giveaway_id):
        channel = self.bot.get_channel(self.giveaway_channel_id)
        embed = None
        if channel is not None:
            pages = winner_pages(self._format_winner_mentions(winners)) if winners else [None]
            for index, page in enumerate(pages, 1):
                try:
                    text = (self.giveaway_win_public_message.format(winner_mentions=page, prizes=prizes)
                            if page else self.giveaway_fail_message.format(prizes=prizes))
                    await channel.send(text)
                except (discord.HTTPException, OSError):
                    logging.exception("Could not announce giveaway %s page %s", giveaway_id, index)
            if winners:
                try:
                    record = await self.fetch_giveaway(giveaway_id)
                    message = await channel.fetch_message(int(record['message_id']))
                    if message.embeds:
                        embed = message.embeds[0].copy()
                        embed.color = discord.Color.green()
                except (discord.HTTPException, OSError):
                    logging.exception("Could not fetch giveaway %s for DMs", giveaway_id)

        for winner_id in winners:
            winner = None
            try:
                winner = await self.bot.fetch_user(int(winner_id))
                await winner.send(self.giveaway_win_private_message.format(prizes=prizes), embed=embed)
            except (discord.HTTPException, OSError):
                logging.warning("Could not send giveaway %s DM to %s", giveaway_id, fmt_user(winner or winner_id))

    @commands.Cog.listener()
    async def on_ready(self):
        await self.load_giveaways()
