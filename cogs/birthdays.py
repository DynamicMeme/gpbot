import calendar
import logging
from datetime import date, datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils import guild_settings
from utils.db import guild_bucket, store

logger = logging.getLogger("gpbot.birthdays")

# {guild_id: {"users": {user_id: {"month": m, "day": d, "message"?: str}}, "last_posted": {user_id: "YYYY"}}}
_birthdays = store("birthdays")
MONTH_CHOICES = [app_commands.Choice(name=calendar.month_name[i], value=i) for i in range(1, 13)]


def _occurs_on(month: int, day: int, today: date) -> bool:
    if (month, day) == (today.month, today.day):
        return True
    # Feb 29 birthdays are celebrated on Feb 28 in non-leap years.
    return (month, day) == (2, 29) and not calendar.isleap(today.year) and (today.month, today.day) == (2, 28)


def _next_occurrence(month: int, day: int, today: date) -> date:
    for year in (today.year, today.year + 1, today.year + 2):
        d = min(day, calendar.monthrange(year, month)[1])
        candidate = date(year, month, d)
        if candidate >= today:
            return candidate
    raise AssertionError("unreachable")


DEFAULT_SHOUTOUT = "🎉🎂 Happy birthday {user}! 🎂🎉"


def shoutout(user_ids: list, message: str | None = None) -> str:
    """The birthday post. A custom message gets {user} replaced, or the mention put in front."""
    mentions = ", ".join(f"<@{u}>" for u in user_ids)
    template = message or DEFAULT_SHOUTOUT
    if "{user}" in template:
        return template.replace("{user}", mentions)
    return f"{mentions} {template}"


def shoutouts(users: dict, todays: list) -> list[str]:
    """One post for everyone with the normal message, then one per custom message."""
    plain = [u for u in todays if not users[u].get("message")]
    posts = [shoutout(plain)] if plain else []
    posts += [shoutout([u], users[u]["message"]) for u in todays if users[u].get("message")]
    return posts


class Birthdays(commands.GroupCog, group_name="birthday", group_description="Birthday shout-outs"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.check_loop.start()

    def cog_unload(self):
        self.check_loop.cancel()

    def _target(self, interaction: discord.Interaction, user: discord.Member | None) -> tuple[discord.abc.User | None, str | None]:
        """Who the command is about, or an error. Setting someone else's needs Manage Server."""
        if user is None or user.id == interaction.user.id:
            return interaction.user, None
        if not interaction.permissions.manage_guild:
            return None, "You need **Manage Server** to change someone else's birthday."
        if user.bot:
            return None, "Bots don't have birthdays."
        return user, None

    @app_commands.command(name="set", description="Save your birthday, or someone else's (no year needed)")
    @app_commands.describe(user="Whose birthday (admins only; defaults to you)")
    @app_commands.choices(month=MONTH_CHOICES)
    async def set_birthday(self, interaction: discord.Interaction, month: app_commands.Choice[int],
                           day: app_commands.Range[int, 1, 31], user: discord.Member | None = None):
        target, error = self._target(interaction, user)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        if day > calendar.monthrange(2024, month.value)[1]:  # 2024 is a leap year, so Feb 29 is allowed
            await interaction.response.send_message(f"{month.name} doesn't have {day} days.", ephemeral=True)
            return
        async with _birthdays.edit() as data:
            entry = guild_bucket(data, interaction.guild_id).setdefault("users", {}).setdefault(str(target.id), {})
            entry.update(month=month.value, day=day)  # keeps a custom message
        note = ""
        if not await guild_settings.get(interaction.guild_id, "birthday_channel_id"):
            note = "\n(An admin still needs to run `/birthday setup` to pick the channel for shout-outs.)"
        whose = "your birthday" if target.id == interaction.user.id else f"{target.mention}'s birthday"
        await interaction.response.send_message(f"🎂 Saved {whose} as **{month.name} {day}**.{note}", ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="remove", description="Remove your saved birthday, or someone else's")
    @app_commands.describe(user="Whose birthday (admins only; defaults to you)")
    async def remove(self, interaction: discord.Interaction, user: discord.Member | None = None):
        target, error = self._target(interaction, user)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        async with _birthdays.edit() as data:
            removed = guild_bucket(data, interaction.guild_id).setdefault("users", {}).pop(str(target.id), None)
        mine = target.id == interaction.user.id
        if removed:
            msg = "Removed your birthday." if mine else f"Removed {target.mention}'s birthday."
        else:
            msg = "You don't have a birthday saved." if mine else f"{target.mention} doesn't have a birthday saved."
        await interaction.response.send_message(msg, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="message", description="Set a custom shout-out for a birthday (leave text empty to reset)")
    @app_commands.describe(text="The message. Use {user} where the mention should go; otherwise it goes in front",
                           user="Whose birthday (admins only; defaults to you)")
    async def message(self, interaction: discord.Interaction, text: app_commands.Range[str, 1, 1500] | None = None,
                      user: discord.Member | None = None):
        target, error = self._target(interaction, user)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        async with _birthdays.edit() as data:
            entry = guild_bucket(data, interaction.guild_id).setdefault("users", {}).get(str(target.id))
            if entry is not None:
                if text:
                    entry["message"] = text.replace("\\n", "\n")
                else:
                    entry.pop("message", None)
        whose = "your" if target.id == interaction.user.id else f"{target.mention}'s"
        if entry is None:
            msg = f"Save {whose} birthday first with `/birthday set`."
        elif text:
            msg = f"Saved. On {whose} birthday the bot will post:\n>>> {shoutout([target.id], entry['message'])}"
        else:
            msg = f"{whose[0].upper() + whose[1:]} birthday will use the normal shout-out."
        await interaction.response.send_message(msg, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="list", description="Show upcoming birthdays")
    async def list_birthdays(self, interaction: discord.Interaction):
        data = await _birthdays.read()
        users = data.get(str(interaction.guild_id), {}).get("users", {})
        if not users:
            await interaction.response.send_message("No birthdays saved yet. Add yours with `/birthday set`.", ephemeral=True)
            return
        tz = await guild_settings.timezone(interaction.guild_id)
        today = datetime.now(timezone.utc).astimezone(tz).date()
        upcoming = sorted(((_next_occurrence(b["month"], b["day"], today), uid) for uid, b in users.items()))
        lines = []
        for when, uid in upcoming[:20]:
            days = (when - today).days
            rel = "today! 🎉" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
            lines.append(f"<@{uid}> — {calendar.month_abbr[when.month]} {when.day} ({rel})")
        embed = discord.Embed(title="🎂 Upcoming birthdays", description="\n".join(lines), color=discord.Color.pink())
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="setup", description="Choose where and when birthday shout-outs are posted")
    @app_commands.describe(channel="Channel for birthday messages", hour="Hour of day to post (0-23, server time zone)")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def setup_cmd(self, interaction: discord.Interaction, channel: discord.TextChannel,
                        hour: app_commands.Range[int, 0, 23] = 9):
        await guild_settings.set(interaction.guild_id, "birthday_channel_id", channel.id)
        await guild_settings.set(interaction.guild_id, "birthday_hour", hour)
        tz = await guild_settings.timezone_name(interaction.guild_id)
        await interaction.response.send_message(f"Birthday shout-outs will go to {channel.mention} at {hour:02d}:00 {tz}.")

    @tasks.loop(minutes=1)
    async def check_loop(self):
        try:
            data = await _birthdays.read()
            for gid, bucket in data.items():
                guild = self.bot.get_guild(int(gid))
                channel_id = await guild_settings.get(int(gid), "birthday_channel_id")
                if guild is None or not channel_id:
                    continue
                tz = await guild_settings.timezone(int(gid))
                now = datetime.now(timezone.utc).astimezone(tz)
                if now.hour < await guild_settings.get(int(gid), "birthday_hour", 9):
                    continue
                year = str(now.year)
                todays = [
                    uid for uid, b in bucket.get("users", {}).items()
                    if _occurs_on(b["month"], b["day"], now.date()) and bucket.get("last_posted", {}).get(uid) != year
                    # Skip people who left the server (only knowable with the Server Members intent).
                    and (not self.bot.intents.members or guild.get_member(int(uid)) is not None)
                ]
                if not todays:
                    continue
                async with _birthdays.edit() as live:
                    posted = guild_bucket(live, int(gid)).setdefault("last_posted", {})
                    for uid in todays:
                        posted[uid] = year
                channel = guild.get_channel(channel_id)
                if channel is None:
                    continue
                for post in shoutouts(bucket["users"], todays):
                    try:
                        await channel.send(
                            post, allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
                        )
                    except discord.HTTPException:
                        logger.warning("Couldn't post birthday message in guild %s", gid)
        except Exception:
            logger.exception("Birthday loop error")

    @check_loop.before_loop
    async def before_loop(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Birthdays(bot))
