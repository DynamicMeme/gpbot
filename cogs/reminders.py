import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils import guild_settings
from utils.db import store
from utils.timeutil import discord_ts, parse_when

logger = logging.getLogger("gpbot.reminders")

MAX_PER_USER = 25
NO_PINGS_BUT_USERS = discord.AllowedMentions(everyone=False, roles=False, users=True)

_reminders = store("reminders")  # {"next_id": int, "items": [ {...} ]}


class Reminders(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.check_loop.start()

    def cog_unload(self):
        self.check_loop.cancel()

    @app_commands.command(name="remindme", description="Set a reminder, e.g. 'in 2h', 'tomorrow 9am', 'friday 8:30pm'")
    @app_commands.describe(
        when="When to remind you: 'in 30m', '2h', 'tomorrow 9am', 'friday 8pm', '12/25 6pm'",
        message="What to remind you about",
        private="DM the reminder to you instead of posting it here",
    )
    async def remindme(self, interaction: discord.Interaction, when: str, message: str, private: bool = False):
        tz = await guild_settings.timezone(interaction.guild_id)
        try:
            due = parse_when(when, tz)
        except ValueError as e:
            await interaction.response.send_message(str(e), ephemeral=True)
            return
        now = datetime.now(timezone.utc)
        if due <= now:
            await interaction.response.send_message("That time is in the past.", ephemeral=True)
            return
        if (due - now).days > 366 * 2:
            await interaction.response.send_message("Reminders can be at most 2 years out.", ephemeral=True)
            return

        async with _reminders.edit() as data:
            items = data.setdefault("items", [])
            if sum(1 for r in items if r["user_id"] == interaction.user.id) >= MAX_PER_USER:
                await interaction.response.send_message(
                    f"You already have {MAX_PER_USER} reminders. Cancel some with `/reminders cancel`.",
                    ephemeral=True,
                )
                return
            rid = data.get("next_id", 1)
            data["next_id"] = rid + 1
            items.append({
                "id": rid,
                "user_id": interaction.user.id,
                "guild_id": interaction.guild_id,
                "channel_id": interaction.channel_id,
                "message": message[:1500],
                "due": due.isoformat(),
                "created": now.isoformat(),
                "dm": private,
            })

        await interaction.response.send_message(
            f"⏰ Reminder #{rid} set for {discord_ts(due)} ({discord_ts(due, 'R')}): {message[:200]}",
            ephemeral=private,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    reminders_group = app_commands.Group(name="reminders", description="Manage your reminders")

    @reminders_group.command(name="list", description="List your pending reminders")
    async def list_reminders(self, interaction: discord.Interaction):
        data = await _reminders.read()
        mine = sorted(
            (r for r in data.get("items", []) if r["user_id"] == interaction.user.id),
            key=lambda r: r["due"],
        )
        if not mine:
            await interaction.response.send_message("You have no pending reminders.", ephemeral=True)
            return
        lines = [
            f"**#{r['id']}** {discord_ts(datetime.fromisoformat(r['due']), 'f')}"
            f"{' (DM)' if r['dm'] else ''} — {r['message'][:80]}"
            for r in mine
        ]
        await interaction.response.send_message("\n".join(lines)[:2000], ephemeral=True)

    @reminders_group.command(name="cancel", description="Cancel one of your reminders")
    @app_commands.describe(reminder="The reminder to cancel")
    async def cancel(self, interaction: discord.Interaction, reminder: int):
        async with _reminders.edit() as data:
            items = data.setdefault("items", [])
            match = next((r for r in items if r["id"] == reminder and r["user_id"] == interaction.user.id), None)
            if match:
                items.remove(match)
        if match:
            await interaction.response.send_message(f"Cancelled reminder #{reminder}.", ephemeral=True)
        else:
            await interaction.response.send_message("You don't have a reminder with that number.", ephemeral=True)

    @cancel.autocomplete("reminder")
    async def cancel_autocomplete(self, interaction: discord.Interaction, current: str):
        data = await _reminders.read()
        mine = [r for r in data.get("items", []) if r["user_id"] == interaction.user.id]
        choices = []
        for r in sorted(mine, key=lambda r: r["due"]):
            label = f"#{r['id']} {r['due'][:16].replace('T', ' ')} UTC — {r['message']}"[:100]
            if current.lower() in label.lower():
                choices.append(app_commands.Choice(name=label, value=r["id"]))
        return choices[:25]

    async def _deliver(self, r: dict) -> None:
        created = datetime.fromisoformat(r["created"])
        text = f"⏰ <@{r['user_id']}> reminder from {discord_ts(created, 'R')}: {r['message']}"

        if not r["dm"]:
            channel = self.bot.get_channel(r["channel_id"])
            if channel is not None:
                try:
                    await channel.send(text, allowed_mentions=NO_PINGS_BUT_USERS)
                    return
                except discord.HTTPException:
                    logger.info("Couldn't post reminder #%s in channel; falling back to DM", r["id"])
        try:
            user = self.bot.get_user(r["user_id"]) or await self.bot.fetch_user(r["user_id"])
            await user.send(text)
        except discord.HTTPException:
            logger.warning("Couldn't deliver reminder #%s to user %s", r["id"], r["user_id"])

    @tasks.loop(seconds=15)
    async def check_loop(self):
        now = datetime.now(timezone.utc)
        try:
            async with _reminders.edit() as data:
                items = data.setdefault("items", [])
                due = [r for r in items if datetime.fromisoformat(r["due"]) <= now]
                for r in due:
                    items.remove(r)
            for r in due:
                await self._deliver(r)
        except Exception:
            logger.exception("Reminder loop error")

    @check_loop.before_loop
    async def before_loop(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Reminders(bot))
