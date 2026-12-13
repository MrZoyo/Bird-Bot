import asyncio
import io
import logging
import re
import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import discord
from matplotlib.figure import Figure
from discord.app_commands import locale_str
from discord.ext import commands, tasks

from bot.utils import CheckStatusDatabaseManager, check_channel_validity, config, fmt_user
from bot.utils.i18n import t
from bot.utils.paths import resolve_project_path_string
from bot.utils.task_helpers import cancel_and_wait, wait_until_ready_or_stop

from .views import MemberPositionView


def _voice_counts(guild, viewer=None):
    counts = defaultdict(lambda: {"people": 0, "channels": 0})
    for channel in guild.voice_channels:
        if viewer is not None and not channel.permissions_for(viewer).view_channel:
            continue
        if people := len(channel.members):
            parent = channel.category
            if parent and viewer is not None and not parent.permissions_for(viewer).view_channel:
                parent = None
            category = parent.name if parent else t("checkstatus.uncategorized")
            counts[category]["people"] += people
            counts[category]["channels"] += 1
    return counts, sum(c["people"] for c in counts.values()), sum(c["channels"] for c in counts.values())


def _member_list(members):
    names = [member.display_name for member in members]
    if not names:
        return "—"
    text = "\n".join(names)
    # Discord caps a field at 1024 characters. Preserve whole names, including emoji.
    if len(text.encode("utf-16-le")) <= 2048:
        return text
    shown = []
    used = 0
    for name in names:
        suffix = t("checkstatus.more_members", count=len(names) - len(shown) - 1)
        size = len(name.encode("utf-16-le")) + 2
        if used + size + len(suffix.encode("utf-16-le")) > 2048:
            break
        shown.append(name)
        used += size
    shown.append(t("checkstatus.more_members", count=len(names) - len(shown)))
    return "\n".join(shown)


def _log_tail(path, lines):
    chunks = []
    with open(path, "rb") as stream:
        pos = stream.seek(0, 2)
        remaining = lines
        while pos and remaining >= 0:
            size = min(pos, 8192)
            pos -= size
            stream.seek(pos)
            chunk = stream.read(size)
            chunks.append(chunk)
            remaining -= chunk.count(b"\n")
    return b"".join(b"".join(reversed(chunks)).splitlines(keepends=True)[-lines:]).decode(errors="replace")


_plot_lock = threading.Lock()


def _render_charts(rows, mode, date):
    # Matplotlib shares caches between figures. Serialize rendering off the event loop.
    with _plot_lock:
        timestamps = [datetime.strptime(row[0], '%Y-%m-%d %H:%M:%S') for row in rows]
        charts = []
        for column, label, color in ((1, "People", "#4c78a8"), (2, "Rooms", "#72b7b2")):
            figure = Figure(figsize=(10, 5))
            axis = figure.subplots()
            values = [row[column] for row in rows]
            if mode == "day":
                peak = max(values)
                when = timestamps[values.index(peak)]
                axis.plot(timestamps, values, color=color, marker="o", markersize=4, label=label)
                axis.scatter([when], [peak], color="red", zorder=5, label=f"Peak {peak}")
                axis.annotate(str(peak), (when, peak), ha="center", va="bottom")
                axis.set(title=f"Voice {label.lower()} (max {peak} at {when:%H:%M})", xlabel="Time")
                axis.tick_params(axis="x", labelrotation=45)
            else:
                daily = mode == "month"
                peaks = defaultdict(int)
                for stamp, value in zip(timestamps, values):
                    key = stamp.strftime("%Y-%m-%d" if daily else "%m")
                    peaks[key] = max(peaks[key], value)
                keys = sorted(peaks)
                period = "Daily" if daily else "Monthly"
                series = [peaks[key] for key in keys]
                if daily:
                    axis.plot(keys, series, color=color, marker="o", label=f"Daily peak {label.lower()}")
                    axis.scatter(keys, series, color="red", zorder=5)
                    axis.tick_params(axis="x", labelrotation=45)
                else:
                    axis.bar(keys, series, color=color, label=f"Monthly peak {label.lower()}")
                for index, value in enumerate(series):
                    axis.annotate(str(value), (index, value), ha="center", va="bottom")
                axis.set(title=f"{date} {period.lower()} voice peaks ({label.lower()})",
                         xlabel="Day" if daily else "Month")
            axis.set_ylabel(label)
            axis.grid(axis="y", alpha=0.3)
            axis.legend()
            buf = io.BytesIO()
            figure.savefig(buf, format="png", bbox_inches="tight")
            buf.seek(0)
            charts.append(buf)
        return charts


class CheckStatusCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

        self.where_is_menu = discord.app_commands.ContextMenu(
            name='Where Is',
            callback=self.where_is_context_menu,
        )

        main_config = config.get_config('main')
        self.guild_id = int(main_config["guild_id"])
        self.db_path = resolve_project_path_string(main_config['db_path'])
        self.db = CheckStatusDatabaseManager(self.db_path)
        self.logging_file = resolve_project_path_string(main_config['logging_file'])
        self.keyword_log_file = resolve_project_path_string(
            main_config.get('keyword_log_file') or './data/keyword_detection.log'
        )
        self.room_log_file = resolve_project_path_string(
            main_config.get('room_log_file') or './data/room_activity.log'
        )

    async def cog_load(self):
        await self.db.initialize_database()
        self.bot.tree.add_command(self.where_is_menu)
        self.check_voice_status_task.start()

    async def cog_unload(self):
        await cancel_and_wait(self.check_voice_status_task)
        menu = self.where_is_menu
        if self.bot.tree.get_command(menu.name, type=menu.type) is menu:
            self.bot.tree.remove_command(menu.name, type=menu.type)

    @tasks.loop(minutes=10)
    async def check_voice_status_task(self):
        """Record voice-channel occupancy every 10 minutes."""
        try:
            guild = self.bot.get_guild(self.guild_id)
            if guild is None or guild.unavailable:
                return
            _, total_people, total_channels = _voice_counts(guild)

            await self.db.record_status(
                datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
                total_people,
                total_channels,
            )

            logging.info(f"Voice status checked at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        except Exception as e:
            logging.error(f"An error occurred while checking voice status: {str(e)}")

    @check_voice_status_task.before_loop
    async def before_check_voice_status_task(self):
        if not await wait_until_ready_or_stop(
            self.bot, self.check_voice_status_task, 'CheckStatusCog.check_voice_status_task',
        ):
            return
        now = datetime.now()
        next_run = (now + timedelta(minutes=10 - now.minute % 10)).replace(second=0, microsecond=0)
        await asyncio.sleep((next_run - now).total_seconds())

    @discord.app_commands.command(
        name="print_voice_status",
        description=locale_str(
            "Plot long-term voice activity charts for a given date / month / year",
            key="checkstatus.print_voice_status.description",
        ),
    )
    @discord.app_commands.describe(
        date=locale_str(
            "The date in format YYYY-MM-DD, YYYY-MM, or YYYY.",
            key="checkstatus.print_voice_status.params.date",
        ),
    )
    async def print_voice_status(self, interaction: discord.Interaction, date: str):
        """Generates line graphs for the number of people and channels on a specific date, month, or year."""
        if interaction.guild_id != self.guild_id:
            await interaction.response.send_message(t("checkstatus.guild_only"), ephemeral=True)
            return
        await interaction.response.defer()
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                mode = "day"
            elif re.fullmatch(r"\d{4}-\d{2}", date):
                mode = "month"
            elif re.fullmatch(r"\d{4}", date):
                mode = "year"
            else:
                await interaction.followup.send(t('checkstatus.date_format_error'), ephemeral=True)
                return

            rows = await self.db.fetch_status_by_date_prefix(date)

            if not rows:
                await interaction.followup.send(
                    t('checkstatus.no_data_for_date', date=date), ephemeral=True,
                )
                return

            people_buf, channels_buf = await asyncio.to_thread(_render_charts, rows, mode, date)
            await interaction.followup.send(files=[
                discord.File(people_buf, filename='people_stats.png'),
                discord.File(channels_buf, filename='channels_stats.png'),
            ])
        except Exception as e:
            await interaction.followup.send(
                t('checkstatus.error_generic', error=str(e)), ephemeral=True,
            )

    @discord.app_commands.command(
        name="check_log",
        description=locale_str(
            "Return the last N lines of a server log",
            key="checkstatus.check_log.description",
        ),
    )
    @discord.app_commands.describe(
        x=locale_str(
            "Number of lines from the end of the log file to return.",
            key="checkstatus.check_log.params.x",
        ),
        log_type=locale_str(
            "Log type: 1/main, 2/keyword, 3/room. Defaults to main.",
            key="checkstatus.check_log.params.log_type",
        ),
    )
    async def check_log(self, interaction: discord.Interaction, x: discord.app_commands.Range[int, 1, 1000], log_type: str = "main"):
        if not await check_channel_validity(interaction):
            return

        log_type_map = {
            "1": "main",
            "2": "keyword",
            "3": "room",
            "main": "main",
            "keyword": "keyword",
            "room": "room",
        }
        normalized_type = log_type_map.get(log_type.lower() if log_type else "main", "main")

        log_config = {
            "main":    {"file": self.logging_file,     "name": t('checkstatus.log_type_main')},
            "keyword": {"file": self.keyword_log_file, "name": t('checkstatus.log_type_keyword')},
            "room":    {"file": self.room_log_file,    "name": t('checkstatus.log_type_room')},
        }

        log_file = log_config[normalized_type]["file"]
        log_type_name = log_config[normalized_type]["name"]

        if not 1 <= x <= 1000:
            await interaction.response.send_message(t("checkstatus.log_range"), ephemeral=True)
            return
        try:
            last_x_lines = await asyncio.to_thread(_log_tail, log_file, x)
        except FileNotFoundError:
            await interaction.response.send_message(
                t('checkstatus.log_file_not_found', log_type_name=log_type_name)
            )
            return

        if not last_x_lines:
            await interaction.response.send_message(
                t('checkstatus.log_file_empty', log_type_name=log_type_name)
            )
            return

        if len(last_x_lines) > 1900:
            await interaction.response.send_message(
                t('checkstatus.log_too_long', log_type_name=log_type_name),
                file=discord.File(io.BytesIO(last_x_lines.encode()), filename=f"{log_type_name}_log.txt"),
            )
        else:
            await interaction.response.send_message(
                t(
                    'checkstatus.log_last_lines',
                    log_type_name=log_type_name,
                    x=x,
                    lines=last_x_lines,
                )
            )

    @discord.app_commands.command(
        name="check_voice_status",
        description=locale_str(
            "Privately show counts for voice channels you can see",
            key="checkstatus.check_voice_status.description",
        ),
    )
    async def check_voice_status(self, interaction: discord.Interaction):
        """Returns the number of people and active channels in each category and the total numbers."""
        await interaction.response.defer(ephemeral=True)
        try:
            category_counts, total_people, total_channels = _voice_counts(interaction.guild, interaction.user)

            embed = discord.Embed(title=t('checkstatus.voice_stats_title'), color=discord.Color.blue())
            # Leave two fields for totals. Summarize overflow without exposing hidden rooms.
            for index, (category, counts) in enumerate(category_counts.items()):
                if index == 23:
                    embed.set_footer(text=t("checkstatus.more_categories", count=len(category_counts) - index))
                    break
                embed.add_field(
                    name=category,
                    value=t(
                        'checkstatus.voice_stats_category_value',
                        people=counts['people'],
                        channels=counts['channels'],
                    ),
                    inline=False,
                )
            embed.add_field(
                name=t('checkstatus.voice_stats_total_people_title'),
                value=t('checkstatus.voice_stats_total_people_value', count=total_people),
                inline=False,
            )
            embed.add_field(
                name=t('checkstatus.voice_stats_total_channels_title'),
                value=t('checkstatus.voice_stats_total_channels_value', count=total_channels),
                inline=False,
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception as e:
            await interaction.followup.send(
                t('checkstatus.error_generic', error=str(e)), ephemeral=True,
            )

    async def _send_where_is(self, interaction: discord.Interaction, member: discord.Member):
        """Shared body for /where_is slash command and the Where Is context menu."""
        channel = member.voice.channel if member.voice else None
        if channel is None or not channel.permissions_for(interaction.user).view_channel:
            await interaction.followup.send(
                t('checkstatus.where_is_not_found_message', name=member.display_name),
                ephemeral=True,
            )
            return

        logging.info(
            "Checking position for %s by %s",
            fmt_user(member),
            fmt_user(interaction.user),
        )

        vc_url_direct = f"https://discord.com/channels/{member.guild.id}/{channel.id}"

        embed = discord.Embed(
            title=t('checkstatus.where_is_title_message', name=member.display_name),
            color=discord.Color.blue(),
        )
        embed.add_field(
            name=t('checkstatus.current_channel_name_message'),
            value=vc_url_direct,
            inline=False,
        )
        embed.add_field(
            name=t('checkstatus.current_channel_members_message'),
            value=_member_list(channel.members),
            inline=False,
        )

        view = MemberPositionView(self.bot, vc_url_direct)
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)

    @discord.app_commands.command(
        name="where_is",
        description=locale_str(
            "Show the voice channel a member is currently in",
            key="checkstatus.where_is.description",
        ),
    )
    @discord.app_commands.describe(
        member=locale_str(
            "The member to check the position for",
            key="checkstatus.where_is.params.member",
        ),
    )
    async def check_member_position(self, interaction: discord.Interaction, member: discord.Member):
        """Returns the current channel of the member and a list of members within the channel."""
        await interaction.response.defer(ephemeral=True)
        try:
            await self._send_where_is(interaction, member)
        except Exception as e:
            await interaction.followup.send(
                t('checkstatus.error_generic', error=str(e)), ephemeral=True,
            )

    async def where_is_context_menu(self, interaction: discord.Interaction, member: discord.Member):
        """Find out where the member is in voice channels."""
        await interaction.response.defer(ephemeral=True)
        try:
            await self._send_where_is(interaction, member)
        except Exception as e:
            await interaction.followup.send(
                t('checkstatus.error_generic', error=str(e)), ephemeral=True,
            )
