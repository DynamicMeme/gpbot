from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands


class Polls(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="poll", description="Start a Discord poll")
    @app_commands.describe(
        question="The question to ask",
        options="Answers separated by | or commas, e.g. 'Pizza | Tacos | Burgers' (2-10)",
        hours="How long the poll stays open (1-768 hours, default 24)",
        multiple="Allow picking more than one answer",
    )
    async def poll(
        self,
        interaction: discord.Interaction,
        question: app_commands.Range[str, 1, 300],
        options: str,
        hours: app_commands.Range[int, 1, 768] = 24,
        multiple: bool = False,
    ):
        sep = "|" if "|" in options else ","
        answers = [a.strip() for a in options.split(sep) if a.strip()]
        if not 2 <= len(answers) <= 10:
            await interaction.response.send_message(
                "A poll needs 2-10 answers, separated by `|` or commas.", ephemeral=True
            )
            return
        if any(len(a) > 55 for a in answers):
            await interaction.response.send_message("Each answer can be at most 55 characters.", ephemeral=True)
            return

        poll = discord.Poll(question=question, duration=timedelta(hours=hours), multiple=multiple)
        for a in answers:
            poll.add_answer(text=a)
        await interaction.response.send_message(poll=poll)


async def setup(bot: commands.Bot):
    await bot.add_cog(Polls(bot))
