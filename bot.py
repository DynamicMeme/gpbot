import asyncio
import logging
import os

import discord
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
DEV_GUILD_ID = os.getenv("DEV_GUILD_ID")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("gpbot")

EXTENSIONS = (
    "cogs.post_schedule",
    "cogs.audio_schedule",
    "cogs.scheduler",
    "cogs.location",
    "cogs.settings",
    "cogs.help",
    "cogs.reminders",
    "cogs.events",
    "cogs.polls",
    "cogs.birthdays",
    "cogs.roles",
    "cogs.quotes",
    "cogs.fun",
    "cogs.welcome",
    "cogs.voicetime",
    "cogs.modlog",
    "cogs.moderation",
    "cogs.homelab",
    "cogs.ebay",
    "cogs.places",
    "cogs.flyers",
    "cogs.backup",
    "cogs.typingwatch",
    "cogs.archive",
)


def build_intents(privileged: bool) -> discord.Intents:
    intents = discord.Intents.default()
    intents.voice_states = True
    intents.guilds = True
    # Privileged intents (toggle on in the Developer Portal -> Bot page):
    #  - Server Members: welcome/goodbye messages, auto-role, join/leave logging
    #  - Message Content: word filter, and showing message text in the mod log
    intents.members = privileged
    intents.message_content = privileged
    return intents


class GPBot(commands.Bot):
    def __init__(self, intents: discord.Intents):
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
        )

    async def setup_hook(self):
        self.tree.on_error = self.on_app_command_error
        for ext in EXTENSIONS:
            await self.load_extension(ext)
        # Everything here is per-server; hide the commands in DMs.
        for cmd in self.tree.get_commands():
            cmd.guild_only = True

        if DEV_GUILD_ID:
            guild = discord.Object(id=int(DEV_GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            logger.info("Synced commands to dev guild %s", DEV_GUILD_ID)
        else:
            await self.tree.sync()
            logger.info("Synced global commands (may take up to an hour to propagate)")

    async def on_app_command_error(
        self, interaction: discord.Interaction, error: discord.app_commands.AppCommandError
    ):
        if isinstance(error, discord.app_commands.MissingPermissions):
            perms = ", ".join(p.replace("_", " ").title() for p in error.missing_permissions)
            msg = f"You need the **{perms}** permission to use this."
        elif isinstance(error, discord.app_commands.BotMissingPermissions):
            perms = ", ".join(p.replace("_", " ").title() for p in error.missing_permissions)
            msg = f"I need the **{perms}** permission for that."
        elif isinstance(error, discord.app_commands.NoPrivateMessage):
            msg = "That command only works in a server."
        elif isinstance(error, discord.app_commands.CommandOnCooldown):
            msg = f"Slow down! Try again in {error.retry_after:.0f}s."
        elif isinstance(error, discord.app_commands.CheckFailure):
            msg = "You can't use that command."
        else:
            logger.exception("Error in /%s", interaction.command.qualified_name if interaction.command else "?",
                             exc_info=error)
            msg = "Something went wrong running that command. The error has been logged."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except discord.HTTPException:
            pass

    async def on_ready(self):
        logger.info("Logged in as %s (%s)", self.user, self.user.id)
        if not self.intents.members or not self.intents.message_content:
            logger.warning(
                "Running WITHOUT the Server Members / Message Content intents. Welcome messages, "
                "auto-role, the word filter and parts of the mod log are disabled. Turn both on under "
                "Developer Portal -> your app -> Bot -> Privileged Gateway Intents, then restart."
            )


async def main():
    for privileged in (True, False):
        bot = GPBot(build_intents(privileged))
        try:
            async with bot:
                await bot.start(TOKEN)
            return
        except discord.PrivilegedIntentsRequired:
            if not privileged:
                raise
            # Unload cogs so background loops stop and the location server frees its port.
            for ext in list(bot.extensions):
                await bot.unload_extension(ext)
            logger.warning(
                "Discord refused the privileged intents (Server Members / Message Content are not "
                "enabled for this bot). Starting again without them."
            )


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("DISCORD_TOKEN is not set. Copy .env.example to .env and fill it in.")
    asyncio.run(main())
