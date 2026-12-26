"""Call out people who type, stop, type again... and never send anything.

Discord sends a typing event about every 10 seconds while someone keeps typing, so events close
together are one burst. Several bursts over a minute or more with no message in between, followed by
a quiet spell, earns the watched person their message. A cooldown keeps it from getting old.
"""
import asyncio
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
QUIET = 25            # and then this long without typing before posting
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

    def last(self) -> float | None:
        return self.bursts[-1][1] if self.bursts else None

    def qualifies(self, now: float) -> bool:
        """Enough on-and-off typing, and they've gone quiet."""
        if len(self.bursts) < MIN_BURSTS:
            return False
        span = self.bursts[-1][1] - self.bursts[0][0]  # the typing itself, not the silence after
        return span >= MIN_SPAN and QUIET <= now - self.bursts[-1][1] <= WINDOW


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class TypingWatch(commands.GroupCog, group_name="typingwatch",
                  group_description="Call out people who type for ages and never send"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.sessions: dict[tuple[int, int, int], Session] = {}  # (guild, channel, user)
        self.pending: dict[tuple[int, int, int], asyncio.Task] = {}
        self.last_called: dict[tuple[int, int], float] = {}     # (guild, user) -> monotonic
        self.watched: dict[int, dict] = {}                       # cache of the store

    async def cog_load(self):
        self.watched = {int(g): v for g, v in (await _watch.read()).items()}

    async def cog_unload(self):
        for task in self.pending.values():
            task.cancel()

    def _reset(self, key):
        self.sessions.pop(key, None)
        task = self.pending.pop(key, None)
        if task:
            task.cancel()

    @commands.Cog.listener()
    async def on_typing(self, channel, user, when):
        guild = getattr(channel, "guild", None)
        if guild is None or str(user.id) not in self.watched.get(guild.id, {}):
            return
        key = (guild.id, channel.id, user.id)
        session = self.sessions.setdefault(key, Session())
        session.typing(time.monotonic())
        if len(session.bursts) >= MIN_BURSTS:
            old = self.pending.pop(key, None)
            if old:
                old.cancel()
            self.pending[key] = asyncio.create_task(self._post_when_quiet(key, channel))

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is not None:
            self._reset((message.guild.id, message.channel.id, message.author.id))

    async def _post_when_quiet(self, key, channel):
        try:
            await asyncio.sleep(QUIET + 1)
            guild_id, _, user_id = key
            session = self.sessions.get(key)
            now = time.monotonic()
            if session is None or not session.qualifies(now):
                return
            if now - self.last_called.get((guild_id, user_id), -COOLDOWN) < COOLDOWN:
                self.sessions.pop(key, None)
                return
            entry = self.watched.get(guild_id, {}).get(str(user_id))
            if not entry:
                return
            self.last_called[(guild_id, user_id)] = now
            self.sessions.pop(key, None)
            await channel.send(entry["message"], allowed_mentions=discord.AllowedMentions.none())
            logger.info("Typing callout posted in channel %s", channel.id)
        except asyncio.CancelledError:
            pass
        except discord.HTTPException as e:
            logger.warning("Couldn't post typing callout: %s", e)
        finally:
            if self.pending.get(key) is asyncio.current_task():
                self.pending.pop(key, None)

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
