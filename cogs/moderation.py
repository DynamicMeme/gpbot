import logging
import re
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands

from cogs.modlog import IGNORED_DELETES, send_log
from utils.db import guild_bucket, store
from utils.timeutil import discord_ts, parse_duration

logger = logging.getLogger("gpbot.moderation")

_filters = store("word_filter")  # {guild_id: {"words": [..]}}
MAX_TIMEOUT = timedelta(days=28)


def _pattern(words: list[str]) -> re.Pattern | None:
    if not words:
        return None
    # Whole-word match, case-insensitive; phrases with spaces work too.
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")(?!\w)", re.I)


class Moderation(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._patterns: dict[int, re.Pattern | None] = {}

    async def cog_load(self):
        data = await _filters.read()
        self._patterns = {int(gid): _pattern(b.get("words", [])) for gid, b in data.items()}

    # --- purge / timeout ---

    @app_commands.command(name="purge", description="Bulk-delete recent messages in this channel")
    @app_commands.describe(amount="How many recent messages to check (1-100)", user="Only delete messages from this person")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.checks.bot_has_permissions(manage_messages=True, read_message_history=True)
    async def purge(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100],
                    user: discord.User | None = None):
        await interaction.response.defer(ephemeral=True)
        check = (lambda m: m.author.id == user.id) if user else (lambda m: True)
        deleted = await interaction.channel.purge(limit=amount, check=check, before=interaction.created_at,
                                                  reason=f"/purge by {interaction.user}")
        await interaction.followup.send(f"Deleted {len(deleted)} message(s).", ephemeral=True)
        embed = discord.Embed(title="🧹 Purge", color=discord.Color.dark_red(),
                              description=f"{interaction.user.mention} deleted {len(deleted)} message(s) in "
                                          f"{interaction.channel.mention}" + (f" from {user.mention}" if user else ""))
        await send_log(self.bot, interaction.guild, embed)

    @app_commands.command(name="timeout", description="Time someone out (they can't chat or talk)")
    @app_commands.describe(member="Who to time out", duration="How long, e.g. 10m, 1h, 1d (max 28d)", reason="Optional reason")
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.bot_has_permissions(moderate_members=True)
    async def timeout(self, interaction: discord.Interaction, member: discord.Member, duration: str,
                      reason: app_commands.Range[str, 0, 400] | None = None):
        delta = parse_duration(duration)
        if delta is None or delta > MAX_TIMEOUT:
            await interaction.response.send_message("Use a duration like `10m`, `2h` or `1d` (max 28 days).", ephemeral=True)
            return
        if member.top_role >= interaction.user.top_role and interaction.user != interaction.guild.owner:
            await interaction.response.send_message("You can't time out someone with an equal or higher role.", ephemeral=True)
            return
        try:
            await member.timeout(delta, reason=f"{interaction.user}: {reason or 'no reason given'}")
        except discord.Forbidden:
            await interaction.response.send_message("I can't time out that member (their role is higher than mine, or they're an admin).", ephemeral=True)
            return
        until = datetime.now(timezone.utc) + delta
        await interaction.response.send_message(
            f"🔇 {member.mention} is timed out until {discord_ts(until, 'f')}." + (f" Reason: {reason}" if reason else ""),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="untimeout", description="Remove someone's timeout")
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.bot_has_permissions(moderate_members=True)
    async def untimeout(self, interaction: discord.Interaction, member: discord.Member):
        try:
            await member.timeout(None, reason=f"Timeout removed by {interaction.user}")
        except discord.Forbidden:
            await interaction.response.send_message("I can't change that member's timeout.", ephemeral=True)
            return
        await interaction.response.send_message(f"🔊 Removed {member.mention}'s timeout.",
                                                allowed_mentions=discord.AllowedMentions.none())

    # --- word filter ---

    filter_group = app_commands.Group(
        name="filter", description="Automatically delete messages containing banned words",
        default_permissions=discord.Permissions(manage_messages=True),
    )

    async def _update_words(self, guild_id: int, fn) -> list[str]:
        async with _filters.edit() as data:
            bucket = guild_bucket(data, guild_id)
            bucket["words"] = fn(bucket.get("words", []))
            words = list(bucket["words"])
        self._patterns[guild_id] = _pattern(words)
        return words

    @filter_group.command(name="add", description="Add a word or phrase to the filter")
    async def filter_add(self, interaction: discord.Interaction, word: app_commands.Range[str, 1, 100]):
        word = word.strip().lower()
        await self._update_words(interaction.guild_id, lambda ws: sorted(set(ws) | {word}))
        note = "" if self.bot.intents.message_content else (
            "\n⚠️ The **Message Content** intent is off, so I can't read messages to filter them yet. "
            "Enable it in the Developer Portal (Bot → Privileged Gateway Intents) and restart me.")
        await interaction.response.send_message(f"Added ||{word}|| to the filter.{note}", ephemeral=True)

    @filter_group.command(name="remove", description="Remove a word or phrase from the filter")
    async def filter_remove(self, interaction: discord.Interaction, word: str):
        word = word.strip().lower()
        await self._update_words(interaction.guild_id, lambda ws: [w for w in ws if w != word])
        await interaction.response.send_message(f"Removed ||{word}|| from the filter.", ephemeral=True)

    @filter_remove.autocomplete("word")
    async def filter_autocomplete(self, interaction: discord.Interaction, current: str):
        data = await _filters.read()
        words = data.get(str(interaction.guild_id), {}).get("words", [])
        return [app_commands.Choice(name=w, value=w) for w in words if current.lower() in w][:25]

    @filter_group.command(name="list", description="Show the filtered words")
    async def filter_list(self, interaction: discord.Interaction):
        data = await _filters.read()
        words = data.get(str(interaction.guild_id), {}).get("words", [])
        await interaction.response.send_message(
            ("Filtered: " + ", ".join(f"||{w}||" for w in words))[:2000] if words else "The filter is empty.",
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.author.bot or not message.content:
            return
        pattern = self._patterns.get(message.guild.id)
        if pattern is None or not pattern.search(message.content):
            return
        if isinstance(message.author, discord.Member) and message.author.guild_permissions.manage_messages:
            return  # moderators are exempt
        IGNORED_DELETES.add(message.id)
        try:
            await message.delete()
        except discord.HTTPException:
            IGNORED_DELETES.discard(message.id)
            logger.warning("Word filter couldn't delete a message in guild %s (missing Manage Messages?)", message.guild.id)
            return
        try:
            await message.channel.send(
                f"{message.author.mention}, your message was removed because it contained a filtered word.",
                delete_after=8, allowed_mentions=discord.AllowedMentions(users=True),
            )
        except discord.HTTPException:
            pass
        embed = discord.Embed(title="🚫 Filtered message removed", color=discord.Color.red())
        embed.add_field(name="Author", value=f"{message.author.mention} ({message.author})")
        embed.add_field(name="Channel", value=message.channel.mention)
        embed.add_field(name="Content", value=message.content[:1000], inline=False)
        await send_log(self.bot, message.guild, embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Moderation(bot))
