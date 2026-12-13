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


class RandomSpyButton(discord.ui.Button):
    def __init__(self, view):
        super().__init__(
            label=t('spymode.random_button_label'),
            style=discord.ButtonStyle.secondary,
        )
        self.view_ref = view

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
        self.add_item(RandomSpyButton(self))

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
        if self.start_lock.locked() or self.is_finished():
            return
        async with self.start_lock:
            await self._advance(interaction, button)

    async def _advance(self, interaction, button):
        if not self.started:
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

            button.label = t('spymode.result_button_label')
            embed = discord.Embed(
                title=t('spymode.spymode_embed_start_title', game_id=self.game_id),
                color=discord.Color.orange(),
            )
            game_info = t(
                'spymode.spymode_gameinfo',
                name=self.command_user.mention,
                team_size=self.team_size,
                spy=self.spy,
            )
            embed.add_field(name="", value=game_info, inline=False)
            embed.add_field(
                name=t('spymode.blue_team_name', team_size=self.team_size),
                value="\n".join([u.display_name for u in self.blue_team]),
                inline=True,
            )
            embed.add_field(
                name=t('spymode.red_team_name', team_size=self.team_size),
                value="\n".join([u.display_name for u in self.red_team]),
                inline=True,
            )
            embed.set_footer(text=t('spymode.spymode_embed_footer'))
            await interaction.message.edit(embed=embed, view=self)

            self.started = True
        else:
            embed = discord.Embed(
                title=t('spymode.spymode_embed_end_title', game_id=self.game_id),
                color=discord.Color.red(),
            )
            game_info = t(
                'spymode.spymode_gameinfo',
                name=self.command_user.mention,
                team_size=self.team_size,
                spy=self.spy,
            )
            embed.add_field(name="", value=game_info, inline=False)
            embed.add_field(
                name=t('spymode.blue_team_name', team_size=self.team_size),
                value="\n".join([u.display_name for u in self.blue_team]),
                inline=True,
            )
            embed.add_field(
                name=t('spymode.red_team_name', team_size=self.team_size),
                value="\n".join([u.display_name for u in self.red_team]),
                inline=True,
            )
            embed.add_field(name="", value="​", inline=False)
            embed.add_field(
                name=t('spymode.blue_team_result'),
                value="\n".join([u.display_name for u in self.blue_team if u in self.spies]),
                inline=True,
            )
            embed.add_field(
                name=t('spymode.red_team_result'),
                value="\n".join([u.display_name for u in self.red_team if u in self.spies]),
                inline=True,
            )
            embed.set_footer(text=t('spymode.spymode_embed_footer'))
            await interaction.message.edit(embed=embed, view=None)
            self.stop()

    async def update_embed(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title=t('spymode.spymode_embed_title', game_id=self.game_id),
            color=discord.Color.blue(),
        )
        game_info = t(
            'spymode.spymode_gameinfo',
            name=self.command_user.mention,
            team_size=self.team_size,
            spy=self.spy,
        )
        embed.add_field(name="", value=game_info, inline=False)
        embed.add_field(
            name=t('spymode.blue_team_name', team_size=self.team_size),
            value="\n".join([u.display_name for u in self.blue_team]),
            inline=True,
        )
        embed.add_field(
            name=t('spymode.red_team_name', team_size=self.team_size),
            value="\n".join([u.display_name for u in self.red_team]),
            inline=True,
        )
        embed.set_footer(text=t('spymode.spymode_embed_footer'))
        await interaction.message.edit(embed=embed, view=self)

    async def randomize_spies(self):
        if not self.spies:
            self.spies = random.sample(self.blue_team, self.spy) + random.sample(self.red_team, self.spy)

        embed = discord.Embed(
            title=t('spymode.spymode_embed_saved_title', game_id=self.game_id),
            color=discord.Color.green(),
        )
        game_info = t(
            'spymode.spymode_gameinfo',
            name=self.command_user.display_name,
            team_size=self.team_size,
            spy=self.spy,
        )
        embed.add_field(name="", value=game_info, inline=False)
        embed.add_field(
            name=t('spymode.blue_team_name', team_size=self.team_size),
            value="\n".join([u.display_name for u in self.blue_team]),
            inline=True,
        )
        embed.add_field(
            name=t('spymode.red_team_name', team_size=self.team_size),
            value="\n".join([u.display_name for u in self.red_team]),
            inline=True,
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
