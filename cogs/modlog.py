"""Logs deleted/edited messages, joins/leaves, bans and timeouts to a moderator channel."""
import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from utils import guild_settings
from utils.timeutil import discord_ts

logger = logging.getLogger("gpbot.modlog")

# Message ids the bot deleted itself (e.g. word filter) and already logged with more context.
IGNORED_DELETES: set[int] = set()


async def send_log(bot: commands.Bot, guild: discord.Guild, embed: discord.Embed) -> None:
    channel_id = await guild_settings.get(guild.id, "modlog_channel_id")
    channel = guild.get_channel(channel_id) if channel_id else None
    if channel is None:
        return
    embed.timestamp = datetime.now(timezone.utc)
    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        logger.warning("Couldn't write to mod log in guild %s", guild.id)


def _clip(text: str, limit: int = 1000) -> str:
    if not text:
        return "*(no text)*"
    return text if len(text) <= limit else text[:limit] + "…"


@app_commands.default_permissions(manage_guild=True)
class ModLog(
    commands.GroupCog,
    group_name="modlog",
    group_description="Moderator log channel",
):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="set", description="Log deletes, edits, joins, leaves, bans and timeouts to a channel")
    async def set_channel(self, interaction: discord.Interaction, channel: discord.TextChannel):
        await guild_settings.set(interaction.guild_id, "modlog_channel_id", channel.id)
        note = ""
        if not (self.bot.intents.members and self.bot.intents.message_content):
            note = ("\n⚠️ Without the **Server Members** and **Message Content** intents I can't log joins/leaves "
                    "or show what deleted messages said. Enable them in the Developer Portal and restart me.")
        await interaction.response.send_message(f"Mod log set to {channel.mention}. Make it private to moderators!{note}",
                                                ephemeral=True)

    @app_commands.command(name="disable", description="Turn off the mod log")
    async def disable(self, interaction: discord.Interaction):
        await guild_settings.set(interaction.guild_id, "modlog_channel_id", None)
        await interaction.response.send_message("Mod log turned off.", ephemeral=True)

    # --- listeners ---

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        if payload.guild_id is None:
            return
        if payload.message_id in IGNORED_DELETES:
            IGNORED_DELETES.discard(payload.message_id)
            return
        guild = self.bot.get_guild(payload.guild_id)
        msg = payload.cached_message
        if guild is None or (msg and msg.author.bot):
            return
        embed = discord.Embed(title="🗑️ Message deleted", color=discord.Color.red())
        embed.add_field(name="Channel", value=f"<#{payload.channel_id}>")
        if msg:
            embed.add_field(name="Author", value=f"{msg.author.mention} ({msg.author})")
            embed.add_field(name="Content", value=_clip(msg.content), inline=False)
            if msg.attachments:
                embed.add_field(name="Attachments", value="\n".join(a.filename for a in msg.attachments)[:1000], inline=False)
        else:
            embed.description = "The message was sent before I started, so I don't know what it said."
        await send_log(self.bot, guild, embed)

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent):
        guild = self.bot.get_guild(payload.guild_id) if payload.guild_id else None
        if guild is None:
            return
        embed = discord.Embed(
            title="🧹 Messages bulk-deleted",
            description=f"{len(payload.message_ids)} messages in <#{payload.channel_id}>",
            color=discord.Color.dark_red(),
        )
        await send_log(self.bot, guild, embed)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if after.guild is None or after.author.bot or before.content == after.content:
            return
        embed = discord.Embed(title="✏️ Message edited", color=discord.Color.orange(),
                              description=f"[Jump to message]({after.jump_url})")
        embed.add_field(name="Author", value=f"{after.author.mention} ({after.author})")
        embed.add_field(name="Channel", value=after.channel.mention)
        embed.add_field(name="Before", value=_clip(before.content), inline=False)
        embed.add_field(name="After", value=_clip(after.content), inline=False)
        await send_log(self.bot, after.guild, embed)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        embed = discord.Embed(title="📥 Member joined", color=discord.Color.green(),
                              description=f"{member.mention} ({member})")
        embed.add_field(name="Account created", value=f"{discord_ts(member.created_at, 'R')}")
        embed.set_thumbnail(url=member.display_avatar.url)
        await send_log(self.bot, member.guild, embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        embed = discord.Embed(title="📤 Member left", color=discord.Color.dark_grey(),
                              description=f"{member.mention} ({member})")
        if member.joined_at:
            embed.add_field(name="Joined", value=discord_ts(member.joined_at, "R"))
        embed.set_thumbnail(url=member.display_avatar.url)
        await send_log(self.bot, member.guild, embed)

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User):
        await send_log(self.bot, guild, discord.Embed(title="🔨 Member banned", color=discord.Color.dark_red(),
                                                      description=f"{user.mention} ({user})"))

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User):
        await send_log(self.bot, guild, discord.Embed(title="🕊️ Member unbanned", color=discord.Color.green(),
                                                      description=f"{user.mention} ({user})"))

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.timed_out_until == after.timed_out_until:
            return
        if after.is_timed_out():
            embed = discord.Embed(title="🔇 Member timed out", color=discord.Color.orange(),
                                  description=f"{after.mention} ({after}) until {discord_ts(after.timed_out_until, 'f')}")
        else:
            embed = discord.Embed(title="🔊 Timeout removed", color=discord.Color.green(),
                                  description=f"{after.mention} ({after})")
        await send_log(self.bot, after.guild, embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(ModLog(bot))
