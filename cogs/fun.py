import asyncio
import html
import logging
import random
import re

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger("gpbot.fun")

DICE_RE = re.compile(r"^\s*(\d*)\s*d\s*(\d+)\s*(?:([+-])\s*(\d+))?\s*$", re.I)
EIGHT_BALL = [
    "It is certain.", "Without a doubt.", "Yes, definitely.", "You may rely on it.", "As I see it, yes.",
    "Most likely.", "Outlook good.", "Yes.", "Signs point to yes.", "Reply hazy, try again.",
    "Ask again later.", "Better not tell you now.", "Cannot predict now.", "Concentrate and ask again.",
    "Don't count on it.", "My reply is no.", "My sources say no.", "Outlook not so good.", "Very doubtful.",
]
TRIVIA_URL = "https://opentdb.com/api.php"
TRIVIA_SECONDS = 20
LETTERS = "🇦🇧🇨🇩"


class TriviaView(discord.ui.View):
    def __init__(self, answers: list[str], correct: int):
        super().__init__(timeout=TRIVIA_SECONDS)
        self.answers = answers
        self.correct = correct
        self.picks: dict[int, tuple[str, int]] = {}  # user id -> (name, answer index)
        for i, a in enumerate(answers):
            button = discord.ui.Button(label=a[:80], emoji=LETTERS[i], style=discord.ButtonStyle.secondary)
            button.callback = self._make_callback(i)
            self.add_item(button)

    def _make_callback(self, index: int):
        async def callback(interaction: discord.Interaction):
            if interaction.user.id in self.picks:
                await interaction.response.send_message("You already answered!", ephemeral=True)
                return
            self.picks[interaction.user.id] = (interaction.user.display_name, index)
            await interaction.response.send_message(f"Locked in {LETTERS[index]}.", ephemeral=True)
        return callback


class Fun(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="roll", description="Roll dice, e.g. d20, 2d6, 3d8+2")
    @app_commands.describe(dice="Dice notation like d20, 2d6 or 4d6+3 (default d6)")
    async def roll(self, interaction: discord.Interaction, dice: str = "d6"):
        m = DICE_RE.match(dice)
        if not m:
            await interaction.response.send_message("Use dice notation like `d20`, `2d6` or `3d8+2`.", ephemeral=True)
            return
        count = int(m.group(1) or 1)
        sides = int(m.group(2))
        mod = int(m.group(4) or 0) * (-1 if m.group(3) == "-" else 1)
        if not (1 <= count <= 100 and 2 <= sides <= 1000):
            await interaction.response.send_message("1-100 dice with 2-1000 sides, please.", ephemeral=True)
            return
        rolls = [random.randint(1, sides) for _ in range(count)]
        total = sum(rolls) + mod
        detail = ""
        if count > 1 or mod:
            shown = ", ".join(map(str, rolls[:50])) + (", …" if count > 50 else "")
            detail = f" ({shown}{f' {m.group(3)} {abs(mod)}' if mod else ''})"
        await interaction.response.send_message(f"🎲 **{dice.strip()}** → **{total}**{detail}")

    @app_commands.command(name="coinflip", description="Flip a coin")
    async def coinflip(self, interaction: discord.Interaction):
        await interaction.response.send_message(f"🪙 **{random.choice(['Heads', 'Tails'])}**!")

    @app_commands.command(name="8ball", description="Ask the magic 8-ball a question")
    async def eight_ball(self, interaction: discord.Interaction, question: app_commands.Range[str, 1, 300]):
        await interaction.response.send_message(
            f"❓ {question}\n🎱 **{random.choice(EIGHT_BALL)}**", allowed_mentions=discord.AllowedMentions.none()
        )

    @app_commands.command(name="choose", description="Let the bot pick for you")
    @app_commands.describe(options="Choices separated by | or commas, e.g. 'pizza, tacos, sushi'")
    async def choose(self, interaction: discord.Interaction, options: str):
        sep = "|" if "|" in options else ","
        choices = [c.strip() for c in options.split(sep) if c.strip()]
        if len(choices) < 2:
            await interaction.response.send_message("Give me at least two options.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"🤔 I choose… **{random.choice(choices)}**", allowed_mentions=discord.AllowedMentions.none()
        )

    @app_commands.command(name="trivia", description="Answer a trivia question; everyone in the channel can play")
    @app_commands.describe(difficulty="Question difficulty")
    @app_commands.choices(difficulty=[
        app_commands.Choice(name="Easy", value="easy"),
        app_commands.Choice(name="Medium", value="medium"),
        app_commands.Choice(name="Hard", value="hard"),
    ])
    @app_commands.checks.cooldown(1, 15, key=lambda i: i.channel_id)
    async def trivia(self, interaction: discord.Interaction, difficulty: app_commands.Choice[str] | None = None):
        await interaction.response.defer()
        params = {"amount": 1, "type": "multiple"}
        if difficulty:
            params["difficulty"] = difficulty.value
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(TRIVIA_URL, params=params, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                    data = await resp.json(content_type=None)
            q = data["results"][0]
        except Exception:
            logger.exception("Trivia fetch failed")
            await interaction.followup.send("Couldn't reach the trivia service. Try again in a bit.")
            return

        question = html.unescape(q["question"])
        correct_text = html.unescape(q["correct_answer"])
        answers = [html.unescape(a) for a in q["incorrect_answers"]] + [correct_text]
        random.shuffle(answers)
        correct = answers.index(correct_text)

        embed = discord.Embed(title="🧠 Trivia", description=f"**{question}**", color=discord.Color.orange())
        embed.add_field(name="​", value="\n".join(f"{LETTERS[i]} {a}" for i, a in enumerate(answers)), inline=False)
        embed.set_footer(text=f"{html.unescape(q['category'])} · {q['difficulty'].title()} · {TRIVIA_SECONDS}s to answer")
        view = TriviaView(answers, correct)
        msg = await interaction.followup.send(embed=embed, view=view, wait=True)

        await asyncio.sleep(TRIVIA_SECONDS)
        view.stop()
        for i, item in enumerate(view.children):
            item.disabled = True
            if i == correct:
                item.style = discord.ButtonStyle.success
        winners = [name for name, pick in view.picks.values() if pick == correct]
        losers = [name for name, pick in view.picks.values() if pick != correct]
        result = f"✅ Answer: {LETTERS[correct]} **{correct_text}**\n"
        if not view.picks:
            result += "Nobody answered!"
        else:
            result += f"🏆 Got it: {', '.join(winners) or 'nobody'}"
            if losers:
                result += f"\n❌ Missed: {', '.join(losers)}"
        embed.add_field(name="Results", value=result[:1024], inline=False)
        try:
            await msg.edit(embed=embed, view=view)
        except discord.HTTPException:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(Fun(bot))
