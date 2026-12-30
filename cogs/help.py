import discord
from discord import app_commands
from discord.ext import commands

SECTIONS = [
    ("⏰ Reminders & events", [
        "`/remindme` — remind you (or DM you) later, e.g. `in 2h` or `friday 8pm`",
        "`/reminders list|cancel` — manage your reminders",
        "`/event create` — post an event with Going / Maybe / Can't go buttons and a reminder ping",
        "`/poll` — start a native Discord poll",
        "`/birthday set|remove|list|message` — birthday shout-outs, with optional custom messages",
    ]),
    ("🎉 Fun", [
        "`/roll` `/coinflip` `/8ball` `/choose` `/trivia`",
        "`/quote random|get|search|delete` — right-click a message → Apps → **Save quote** to add one",
        "`/voicetime me|leaderboard` — who hangs out in voice the most",
    ]),
    ("🛒 eBay alerts", [
        "`/ebay watch` — new listings for a search, and auctions about to end",
        "`/ebay track` — follow one listing's price and ending",
        "`/ebay list|remove` — manage your alerts",
    ]),
    ("🗞️ Weekly flyers", [
        "`/flyers status` — which stores are checked and when",
        "`/flyers check` — check every store for a new flyer now",
        "`/flyers force|channel|enable|disable|interval` — admin (Manage Channels)",
    ]),
    ("🖥️ Server status", [
        "`/servers` — game server status",
        "`/status` — Unraid containers, disks and uptime (admins)",
    ]),
    ("🛠️ Admin setup", [
        "`/settings timezone|show`",
        "`/welcome` — welcome/goodbye messages and auto-role",
        "`/roles` — self-assign role buttons",
        "`/modlog` `/purge` `/timeout` `/untimeout` `/filter`",
        "`/gameserver` `/alerts` — game servers and homelab alerts",
        "`/places` — post when DynamicMeme arrives at or leaves chosen places",
        "`/backup channel|now` — daily zip of the bot's data posted to a channel",
        "`/typingwatch add|remove|list` — call out someone who types for ages and never sends",
        "`/archive start|status|cancel|download` — export every message to text files, and download it as zips",
        "`/birthday setup` — birthday channel and time",
        "`/schedule-post` `/schedule-audio` — recurring posts and voice audio",
    ]),
]


class Help(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="help", description="List what this bot can do")
    async def help(self, interaction: discord.Interaction):
        embed = discord.Embed(title=f"{self.bot.user.name} commands", color=discord.Color.blurple())
        for title, lines in SECTIONS:
            embed.add_field(name=title, value="\n".join(lines), inline=False)
        embed.set_footer(text="Admin commands are hidden from members without the right permissions.")
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Help(bot))
