import re
import uuid

import discord
from discord import app_commands
from discord.ext import commands

from utils import guild_settings, storage
from utils.actions import send_scheduled_post

TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DAY_CHOICES = [
    app_commands.Choice(name=day, value=i)
    for i, day in enumerate(
        ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    )
]
DAY_NAMES = [c.name for c in DAY_CHOICES]

post_group = app_commands.Group(
    name="schedule-post",
    description="Manage recurring scheduled posts",
    default_permissions=discord.Permissions(manage_guild=True),
)


def _describe(post: dict) -> str:
    when = f"{post['time']} {post.get('tz') or 'UTC'}"
    if post["frequency"] == "weekly":
        when = f"{DAY_NAMES[post['day_of_week']]}s at {when}"
    else:
        when = f"daily at {when}"
    return f"<#{post['channel_id']}> — {when}\n> {post['message'][:200]}"


@post_group.command(name="add", description="Schedule a recurring post")
@app_commands.describe(
    name="A short unique name for this schedule",
    channel="Channel to post in",
    message="Message content to post (can include a link/URL)",
    frequency="How often to post",
    time="Time of day in 24h, server time zone (see /settings), e.g. 15:00",
    day="Day of week (required for weekly)",
)
@app_commands.choices(
    frequency=[
        app_commands.Choice(name="Daily", value="daily"),
        app_commands.Choice(name="Weekly", value="weekly"),
    ],
    day=DAY_CHOICES,
)
async def add(
    interaction: discord.Interaction,
    name: str,
    channel: discord.TextChannel,
    message: str,
    frequency: app_commands.Choice[str],
    time: str,
    day: app_commands.Choice[int] | None = None,
):
    tz_name = await guild_settings.timezone_name(interaction.guild_id)
    if not TIME_RE.match(time):
        await interaction.response.send_message(
            f"Invalid time format. Use 24h `HH:MM` ({tz_name}), e.g. `15:00`.", ephemeral=True
        )
        return

    if frequency.value == "weekly" and day is None:
        await interaction.response.send_message(
            "Weekly schedules need a `day` argument.", ephemeral=True
        )
        return

    if await storage.name_exists(interaction.guild_id, "posts", name):
        await interaction.response.send_message(
            f"A post schedule named `{name}` already exists.", ephemeral=True
        )
        return

    item = {
        "id": uuid.uuid4().hex,
        "name": name,
        "channel_id": channel.id,
        "message": message,
        "frequency": frequency.value,
        "day_of_week": day.value if day else None,
        "time": time,
        "tz": tz_name,
        "last_run_date": None,
    }
    await storage.add_item(interaction.guild_id, "posts", item)

    when = f"{DAY_NAMES[day.value]}s at {time} {tz_name}" if day else f"daily at {time} {tz_name}"
    await interaction.response.send_message(
        f"Scheduled post **{name}** in {channel.mention} — {when}."
    )


@post_group.command(name="remove", description="Remove a scheduled post")
@app_commands.describe(name="Name of the schedule to remove")
async def remove(interaction: discord.Interaction, name: str):
    removed = await storage.remove_item(interaction.guild_id, "posts", name)
    if removed:
        await interaction.response.send_message(f"Removed scheduled post **{name}**.")
    else:
        await interaction.response.send_message(f"No post schedule named `{name}`.", ephemeral=True)


@remove.autocomplete("name")
async def remove_autocomplete(interaction: discord.Interaction, current: str):
    items = await storage.list_items(interaction.guild_id, "posts")
    return [
        app_commands.Choice(name=i["name"], value=i["name"])
        for i in items
        if current.lower() in i["name"].lower()
    ][:25]


@post_group.command(name="list", description="List all scheduled posts")
async def list_posts(interaction: discord.Interaction):
    items = await storage.list_items(interaction.guild_id, "posts")
    if not items:
        await interaction.response.send_message("No scheduled posts configured.", ephemeral=True)
        return

    embed = discord.Embed(title="Scheduled Posts", color=discord.Color.blurple())
    for post in items:
        embed.add_field(name=post["name"], value=_describe(post), inline=False)
    await interaction.response.send_message(embed=embed)


@post_group.command(name="run-now", description="Immediately fire a scheduled post (for testing)")
@app_commands.describe(name="Name of the schedule to run")
async def run_now(interaction: discord.Interaction, name: str):
    items = await storage.list_items(interaction.guild_id, "posts")
    post = next((i for i in items if i["name"] == name), None)
    if post is None:
        await interaction.response.send_message(f"No post schedule named `{name}`.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    ok, error = await send_scheduled_post(interaction.client, interaction.guild, post)
    if ok:
        await interaction.followup.send(f"Posted **{name}**.", ephemeral=True)
    else:
        await interaction.followup.send(f"Failed to post **{name}**: {error}", ephemeral=True)


@run_now.autocomplete("name")
async def run_now_autocomplete(interaction: discord.Interaction, current: str):
    return await remove_autocomplete(interaction, current)


class PostSchedule(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.tree.add_command(post_group)


async def setup(bot: commands.Bot):
    await bot.add_cog(PostSchedule(bot))
