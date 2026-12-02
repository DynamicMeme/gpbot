import logging

import discord
from discord import app_commands
from discord.ext import commands

from utils import guild_settings

logger = logging.getLogger("gpbot.welcome")

PLACEHOLDERS = "Placeholders: {user} (mention), {name}, {server}, {count} (member count)"
DEFAULT_WELCOME = "👋 Welcome to **{server}**, {user}! You're member #{count}."
DEFAULT_GOODBYE = "👋 **{name}** has left the server."


def render(template: str, member: discord.Member) -> str:
    return (
        template.replace("{user}", member.mention)
        .replace("{name}", member.display_name)
        .replace("{server}", member.guild.name)
        .replace("{count}", str(member.guild.member_count or "?"))
    )


@app_commands.default_permissions(manage_guild=True)
class Welcome(
    commands.GroupCog,
    group_name="welcome",
    group_description="Welcome/goodbye messages and auto-role",
):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _intent_note(self) -> str:
        if self.bot.intents.members:
            return ""
        return ("\n⚠️ The **Server Members** intent is off, so I can't see people join or leave yet. "
                "Enable it in the Developer Portal (Bot → Privileged Gateway Intents) and restart me.")

    @app_commands.command(name="set-welcome", description="Post a message when someone joins")
    @app_commands.describe(channel="Where to post", message=PLACEHOLDERS)
    async def set_welcome(self, interaction: discord.Interaction, channel: discord.TextChannel,
                          message: app_commands.Range[str, 1, 1500] | None = None):
        await guild_settings.set(interaction.guild_id, "welcome_channel_id", channel.id)
        await guild_settings.set(interaction.guild_id, "welcome_message", message or DEFAULT_WELCOME)
        await interaction.response.send_message(
            f"Welcome messages will go to {channel.mention}. Preview:\n"
            + render(message or DEFAULT_WELCOME, interaction.user) + self._intent_note(),
            ephemeral=True,
        )

    @app_commands.command(name="set-goodbye", description="Post a message when someone leaves")
    @app_commands.describe(channel="Where to post", message=PLACEHOLDERS)
    async def set_goodbye(self, interaction: discord.Interaction, channel: discord.TextChannel,
                          message: app_commands.Range[str, 1, 1500] | None = None):
        await guild_settings.set(interaction.guild_id, "goodbye_channel_id", channel.id)
        await guild_settings.set(interaction.guild_id, "goodbye_message", message or DEFAULT_GOODBYE)
        await interaction.response.send_message(
            f"Goodbye messages will go to {channel.mention}. Preview:\n"
            + render(message or DEFAULT_GOODBYE, interaction.user) + self._intent_note(),
            ephemeral=True,
        )

    @app_commands.command(name="autorole", description="Give new members a role automatically (leave empty to turn off)")
    async def autorole(self, interaction: discord.Interaction, role: discord.Role | None = None):
        if role is None:
            await guild_settings.set(interaction.guild_id, "autorole_id", None)
            await interaction.response.send_message("Auto-role turned off.", ephemeral=True)
            return
        if role.managed or role.is_default() or role >= interaction.guild.me.top_role:
            await interaction.response.send_message(
                f"I can't assign {role.mention}. It must be a normal role below my highest role.", ephemeral=True
            )
            return
        await guild_settings.set(interaction.guild_id, "autorole_id", role.id)
        await interaction.response.send_message(
            f"New members will get {role.mention}." + self._intent_note(), ephemeral=True
        )

    @app_commands.command(name="disable", description="Turn off welcome or goodbye messages")
    @app_commands.choices(which=[
        app_commands.Choice(name="Welcome messages", value="welcome"),
        app_commands.Choice(name="Goodbye messages", value="goodbye"),
    ])
    async def disable(self, interaction: discord.Interaction, which: app_commands.Choice[str]):
        await guild_settings.set(interaction.guild_id, f"{which.value}_channel_id", None)
        await interaction.response.send_message(f"{which.name} turned off.", ephemeral=True)

    @app_commands.command(name="test", description="Send the welcome message for yourself as a test")
    async def test(self, interaction: discord.Interaction):
        if not await guild_settings.get(interaction.guild_id, "welcome_channel_id"):
            await interaction.response.send_message("Set one up first with `/welcome set-welcome`.", ephemeral=True)
            return
        await self._send(interaction.user, "welcome")
        await interaction.response.send_message("Sent!", ephemeral=True)

    async def _send(self, member: discord.Member, kind: str) -> None:
        s = await guild_settings.all_for(member.guild.id)
        channel = member.guild.get_channel(s.get(f"{kind}_channel_id") or 0)
        if channel is None:
            return
        template = s.get(f"{kind}_message") or (DEFAULT_WELCOME if kind == "welcome" else DEFAULT_GOODBYE)
        try:
            await channel.send(
                render(template, member),
                allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
            )
        except discord.HTTPException:
            logger.warning("Couldn't send %s message in guild %s", kind, member.guild.id)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        await self._send(member, "welcome")
        role_id = await guild_settings.get(member.guild.id, "autorole_id")
        role = member.guild.get_role(role_id) if role_id else None
        if role and not member.bot:
            try:
                await member.add_roles(role, reason="Auto-role for new members")
            except discord.HTTPException:
                logger.warning("Couldn't give auto-role %s in guild %s", role_id, member.guild.id)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        await self._send(member, "goodbye")


async def setup(bot: commands.Bot):
    await bot.add_cog(Welcome(bot))
