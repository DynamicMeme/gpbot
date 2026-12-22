from datetime import datetime, timezone
from zoneinfo import ZoneInfo, available_timezones

import discord
from discord import app_commands
from discord.ext import commands

from utils import guild_settings

_ALL_ZONES = sorted(available_timezones())
_COMMON = [
    "America/New_York", "America/Chicago", "America/Denver", "America/Phoenix",
    "America/Los_Angeles", "America/Anchorage", "Pacific/Honolulu", "Europe/London", "UTC",
]


class Settings(commands.GroupCog, group_name="settings", group_description="Server-wide bot settings"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="timezone", description="Set the time zone used for schedules, reminders, events and birthdays")
    @app_commands.describe(zone="An IANA time zone, e.g. America/New_York")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def set_timezone(self, interaction: discord.Interaction, zone: str):
        if zone not in _ALL_ZONES:
            await interaction.response.send_message(
                f"`{zone}` isn't a time zone I know. Pick one from the suggestions, e.g. `America/New_York`.",
                ephemeral=True,
            )
            return
        await guild_settings.set(interaction.guild_id, "timezone", zone)
        now = datetime.now(timezone.utc).astimezone(ZoneInfo(zone))
        await interaction.response.send_message(
            f"Server time zone set to **{zone}** (it's {now:%H:%M} there now). New schedules, reminders, "
            "events and birthdays will use it. Existing scheduled posts/audio keep the zone they were created in."
        )

    @set_timezone.autocomplete("zone")
    async def zone_autocomplete(self, interaction: discord.Interaction, current: str):
        cur = current.lower().replace(" ", "_")
        pool = _COMMON if not cur else [z for z in _ALL_ZONES if cur in z.lower()]
        return [app_commands.Choice(name=z, value=z) for z in pool[:25]]

    @app_commands.command(name="show", description="Show this server's bot settings")
    async def show(self, interaction: discord.Interaction):
        s = await guild_settings.all_for(interaction.guild_id)
        tz = await guild_settings.timezone_name(interaction.guild_id)

        def ch(key):
            return f"<#{s[key]}>" if s.get(key) else "not set"

        def role(key):
            return f"<@&{s[key]}>" if s.get(key) else "not set"

        intents = self.bot.intents
        embed = discord.Embed(title="Bot settings", color=discord.Color.blurple())
        embed.add_field(name="Time zone", value=tz + ("" if s.get("timezone") else " (default)"), inline=False)
        embed.add_field(name="Welcome channel", value=ch("welcome_channel_id"))
        embed.add_field(name="Goodbye channel", value=ch("goodbye_channel_id"))
        embed.add_field(name="Auto-role", value=role("autorole_id"))
        embed.add_field(name="Mod log", value=ch("modlog_channel_id"))
        embed.add_field(name="Birthday channel", value=ch("birthday_channel_id"))
        embed.add_field(name="Alerts channel", value=ch("alerts_channel_id"))
        embed.add_field(name="Arrivals/departures", value=ch("places_channel_id"))
        embed.add_field(name="Backups", value=ch("backup_channel_id"))
        embed.add_field(
            name="Privileged intents",
            value=f"Server Members: {'✅' if intents.members else '❌'}  ·  "
            f"Message Content: {'✅' if intents.message_content else '❌'}",
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Settings(bot))
