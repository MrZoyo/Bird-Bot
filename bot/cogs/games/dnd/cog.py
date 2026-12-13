import random
import re

import discord
from discord.ext import commands

from bot.utils.i18n import t


_TERM = r"(?:[0-9]*d[0-9]+|[0-9]+)"


class DnDCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @discord.app_commands.command(name="dnd_roll")
    @discord.app_commands.describe(expression="Expression to roll, e.g., '3+4d6' or '2d04' for 0-4 range.",
                                   x="Number of times to repeat the roll.")
    async def dnd_roll(self, interaction: discord.Interaction, expression: str, x: int = 1):
        try:
            if len(expression) > 200:
                raise ValueError
            if '#' in expression:
                prefix, expression = expression.split('#', 1)
                if not re.fullmatch(r"[0-9]+", prefix):
                    raise ValueError
                x = int(prefix)
            expression = re.sub(r"\s*([+-])\s*", r"\1", expression.strip())
            if not 1 <= x <= 100 or not re.fullmatch(rf"[+-]?{_TERM}(?:[+-]{_TERM})*", expression):
                raise ValueError
            terms = re.findall(rf"[+-]?{_TERM}", expression)
            dice = sum(int(term.lstrip('+-').split('d')[0] or 1) for term in terms if 'd' in term)
            if dice * x > 100:
                raise ValueError
            table = "**Results**:\n```\nRoll|Result|Details\n----|------|-------\n"
            for index in range(1, x + 1):
                result, details = self._roll(terms)
                table += f"{index:3} |{result:5} |{details}\n"
                if len(table) + 4 > 2000:
                    raise ValueError
        except ValueError:
            await interaction.response.send_message(t("dnd.invalid"), ephemeral=True)
            return
        await interaction.response.send_message(table + "\n```")

    @staticmethod
    def _roll(terms):
        total = 0
        details = []
        for term in terms:
            if 'd' not in term:
                total += int(term)
                details.append(term)
                continue
            count, sides = term.lstrip('+-').split('d')
            count = int(count or 1)
            high = int(sides)
            if count < 1 or not 1 <= high <= 1000:
                raise ValueError
            low = 0 if sides.startswith('0') else 1
            sign = -1 if term.startswith('-') else 1
            rolls = [sign * random.randint(low, high) for _ in range(count)]
            total += sum(rolls)
            details.append(f"{'+' if sign > 0 else '-'}{count}d{sides}:" + "+".join(map(str, rolls)) + f"={sum(rolls)}")
        return total, ",".join(details)
