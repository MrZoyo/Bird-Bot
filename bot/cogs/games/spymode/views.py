import asyncio
import random

import discord

from bot.utils.i18n import t


class JoinBlueTeamButton(discord.ui.Button):
    def __init__(self, view):
        super().__init__(
            label=t('spymode.blue_team_button_label'),
            style=discord.ButtonStyle.primary,
        )
        self.view_ref = view

    async def callback(self, interaction: discord.Interaction):
        await self.view_ref.join_blue_team(interaction, self)


class JoinRedTeamButton(discord.ui.Button):
    def __init__(self, view):
        super().__init__(
            label=t('spymode.red_team_button_label'),
            style=discord.ButtonStyle.danger,
        )
        self.view_ref = view

    async def callback(self, interaction: discord.Interaction):
        await self.view_ref.join_red_team(interaction, self)


class SpyActionButton(discord.ui.Button):
    def __init__(self, view, *, reveal=False):
        super().__init__(
            label=t('spymode.result_button_label') if reveal else t('spymode.random_button_label'),
            style=discord.ButtonStyle.secondary,
        )
        self.view_ref = view
        self.reveal = reveal

    async def callback(self, interaction: discord.Interaction):
        await self.view_ref.random_spy(interaction, self)


class SpyModeView(discord.ui.View):
    def __init__(self, bot, team_size: int, spy: int, command_user: discord.Member,
                 voice_channel: discord.VoiceChannel, game_id: int):
        super().__init__(timeout=None)
        self.bot = bot
        self.blue_team = []
        self.red_team = []
        self.team_size = team_size
        self.spy = spy
        self.spies = []
        self.command_user = command_user
        self.voice_channel = voice_channel
        self.game_id = game_id
        self.started = False
        self.delivered = set()
        self.start_lock = asyncio.Lock()

        self.add_item(JoinBlueTeamButton(self))
        self.add_item(JoinRedTeamButton(self))
        self.add_item(SpyActionButton(self))

    async def join_blue_team(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._join(interaction, self.blue_team, self.red_team)

    async def join_red_team(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._join(interaction, self.red_team, self.blue_team)

    async def _join(self, interaction, team, other):
        await interaction.response.defer()
        user = interaction.user
        if self.spies:
            return
        if user in team:
            team.remove(user)
        elif user.voice is None or user.voice.channel != self.voice_channel:
            await interaction.followup.send(t('spymode.spymode_wrong_channel_message'), ephemeral=True)
            return
        elif len(team) >= self.team_size:
            await interaction.followup.send(t('spymode.full_team_message'), ephemeral=True)
            return
        else:
            if user in other:
                other.remove(user)
            team.append(user)
        await self.update_embed(interaction)

    async def random_spy(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        if interaction.user != self.command_user:
            await interaction.followup.send(t('spymode.spymode_wrong_user_message'), ephemeral=True)
            return
        # A delayed start click must never act as a request to reveal the spies.
        if self.start_lock.locked() or self.is_finished() or button.reveal != self.started:
            return
        async with self.start_lock:
            if button.reveal:
                await self._reveal(interaction)
            else:
                await self._start(interaction, button)

    async def _start(self, interaction, button):
        if len(self.blue_team) != self.team_size or len(self.red_team) != self.team_size:
            await interaction.followup.send(t('spymode.spymode_wrong_start_message'), ephemeral=True)
            return
        for child in self.children:
            if child != button:
                child.disabled = True
        if not await self.randomize_spies():
            await interaction.followup.send(t('spymode.dm_failed'), ephemeral=True)
            await interaction.message.edit(view=self)
            return

        embed = self.teams_embed(t('spymode.spymode_embed_start_title', game_id=self.game_id), discord.Color.orange())
        reveal = SpyActionButton(self, reveal=True)
        self.remove_item(button).add_item(reveal)
        try:
            await interaction.message.edit(embed=embed, view=self)
        except Exception:
            self.remove_item(reveal).add_item(button)
            raise
        self.started = True

    async def _reveal(self, interaction):
        embed = self.teams_embed(t('spymode.spymode_embed_end_title', game_id=self.game_id), discord.Color.red())
        embed.add_field(name="", value="​", inline=False)
        for label, team in ((t('spymode.blue_team_result'), self.blue_team),
                            (t('spymode.red_team_result'), self.red_team)):
            embed.add_field(name=label, value="\n".join(u.display_name for u in team if u in self.spies))
        await interaction.message.edit(embed=embed, view=None)
        self.stop()

    def teams_embed(self, title, color, *, private=False):
        embed = discord.Embed(title=title, color=color)
        game_info = t(
            'spymode.spymode_gameinfo',
            name=self.command_user.display_name if private else self.command_user.mention,
            team_size=self.team_size,
            spy=self.spy,
        )
        embed.add_field(name="", value=game_info, inline=False)
        for label, team in ((t('spymode.blue_team_name', team_size=self.team_size), self.blue_team),
                            (t('spymode.red_team_name', team_size=self.team_size), self.red_team)):
            embed.add_field(name=label, value="\n".join(u.display_name for u in team) or "​")
        if not private:
            embed.set_footer(text=t('spymode.spymode_embed_footer'))
        return embed

    async def update_embed(self, interaction: discord.Interaction):
        embed = self.teams_embed(t('spymode.spymode_embed_title', game_id=self.game_id), discord.Color.blue())
        await interaction.message.edit(embed=embed, view=self)

    async def randomize_spies(self):
        if not self.spies:
            self.spies = random.sample(self.blue_team, self.spy) + random.sample(self.red_team, self.spy)
        embed = self.teams_embed(
            t('spymode.spymode_embed_saved_title', game_id=self.game_id), discord.Color.green(), private=True,
        )
        spy_msg = t('spymode.you_are_spy')
        not_spy_msg = t('spymode.you_are_not_spy')
        for user in self.blue_team + self.red_team:
            if user.id in self.delivered:
                continue
            try:
                await user.send(spy_msg if user in self.spies else not_spy_msg, embed=embed)
            except (discord.HTTPException, OSError):
                continue
            self.delivered.add(user.id)
        return len(self.delivered) == self.team_size * 2
