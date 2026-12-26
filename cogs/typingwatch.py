"""Call out people who type, stop, type again... and never send anything.

Discord sends a typing event about every 10 seconds while someone keeps typing, so events close
together are one burst. When a watched person starts yet another burst after a minute or more of
on-and-off typing with nothing sent, the bot posts their message right then, while they're typing.
A cooldown keeps it from getting old.
"""
import logging
import time
from dataclasses import dataclass, field

import discord
from discord import app_commands
from discord.ext import commands

from utils.db import guild_bucket, store

logger = logging.getLogger("gpbot.typingwatch")

# {guild_id: {user_id: {"message": str}}}
_watch = store("typingwatch")

BURST_GAP = 15        # seconds between typing events that still count as one burst
MIN_BURSTS = 3        # separate bursts of typing...
MIN_SPAN = 60         # ...spread over at least this long...
WINDOW = 300          # ...within this long (older activity is forgotten)
COOLDOWN = 2 * 3600   # per person per server


@dataclass
class Session:
    bursts: list = field(default_factory=list)  # [start, last] per burst, monotonic seconds

    def typing(self, now: float) -> None:
        if self.bursts and now - self.bursts[-1][1] > WINDOW:
            self.bursts.clear()
        if self.bursts and now - self.bursts[-1][1] <= BURST_GAP:
            self.bursts[-1][1] = now
        else:
            self.bursts.append([now, now])
        while self.bursts and now - self.bursts[0][0] > WINDOW:
            self.bursts.pop(0)

    def qualifies(self) -> bool:
        """Enough on-and-off typing with nothing sent."""
        return len(self.bursts) >= MIN_BURSTS and self.bursts[-1][1] - self.bursts[0][0] >= MIN_SPAN


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class TypingWatch(commands.GroupCog, group_name="typingwatch",
                  group_description="Call out people who type for ages and never send"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.sessions: dict[tuple[int, int, int], Session] = {}  # (guild, channel, user)
        self.last_called: dict[tuple[int, int], float] = {}     # (guild, user) -> monotonic
        self.watched: dict[int, dict] = {}                       # cache of the store

    async def cog_load(self):
        self.watched = {int(g): v for g, v in (await _watch.read()).items()}

    @commands.Cog.listener()
    async def on_typing(self, channel, user, when):
        guild = getattr(channel, "guild", None)
        entry = self.watched.get(guild.id, {}).get(str(user.id)) if guild else None
        if not entry:
            return
        key = (guild.id, channel.id, user.id)
        session = self.sessions.setdefault(key, Session())
        now = time.monotonic()
        session.typing(now)
        if not session.qualifies():
            return
        self.sessions.pop(key, None)
        last = self.last_called.get((guild.id, user.id))
        if last is not None and now - last < COOLDOWN:
            return
        self.last_called[(guild.id, user.id)] = now
        try:
            await channel.send(entry["message"], allowed_mentions=discord.AllowedMentions.none())
            logger.info("Typing callout posted in channel %s", channel.id)
        except discord.HTTPException as e:
            logger.warning("Couldn't post typing callout: %s", e)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is not None:
            self.sessions.pop((message.guild.id, message.channel.id, message.author.id), None)

    @app_commands.command(name="add", description="Watch someone who types and never sends")
    @app_commands.describe(user="Who to watch", message="What the bot says when they give up")
    async def add(self, interaction: discord.Interaction, user: discord.Member,
                  message: app_commands.Range[str, 1, 500]):
        async with _watch.edit() as data:
            guild_bucket(data, interaction.guild_id)[str(user.id)] = {"message": message}
        self.watched = {int(g): v for g, v in (await _watch.read()).items()}
        await interaction.response.send_message(
            f"Watching {user.mention}. After {MIN_BURSTS}+ bursts of typing over a minute or more with nothing sent, "
            f"the bot says “{message}” (at most every {COOLDOWN // 3600} hours).",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="remove", description="Stop watching someone")
    async def remove(self, interaction: discord.Interaction, user: discord.Member):
        async with _watch.edit() as data:
            removed = guild_bucket(data, interaction.guild_id).pop(str(user.id), None)
        self.watched = {int(g): v for g, v in (await _watch.read()).items()}
        await interaction.response.send_message(
            f"Stopped watching {user.mention}." if removed else f"{user.mention} isn't being watched.",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="list", description="Who's being watched")
    async def list_watched(self, interaction: discord.Interaction):
        entries = self.watched.get(interaction.guild_id, {})
        text = "\n".join(f"<@{uid}> — “{e['message']}”" for uid, e in entries.items()) or "Nobody is being watched."
        await interaction.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot: commands.Bot):
    await bot.add_cog(TypingWatch(bot))
