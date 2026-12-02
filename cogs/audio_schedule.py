import uuid
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from utils import guild_settings, storage
from utils.actions import play_scheduled_audio
from cogs.post_schedule import TIME_RE, DAY_CHOICES, DAY_NAMES

AUDIO_DIR = Path(__file__).resolve().parent.parent / "audio_files"
ALLOWED_EXTENSIONS = {".mp3", ".wav", ".ogg", ".m4a"}

audio_group = app_commands.Group(
    name="schedule-audio",
    description="Manage recurring scheduled voice-channel audio playback",
    default_permissions=discord.Permissions(manage_guild=True),
)


def _describe(audio: dict) -> str:
    when = f"{audio['time']} {audio.get('tz') or 'UTC'}"
    if audio["frequency"] == "weekly":
        when = f"{DAY_NAMES[audio['day_of_week']]}s at {when}"
    else:
        when = f"daily at {when}"
    return f"`{Path(audio['file_path']).name}` — {when}"


@audio_group.command(name="add", description="Schedule recurring audio playback in the most populated voice channel")
@app_commands.describe(
    name="A short unique name for this schedule",
    file="Audio file to play (mp3/wav/ogg/m4a)",
    frequency="How often to play",
    time="Time of day in 24h, server time zone (see /settings), e.g. 00:00",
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
    file: discord.Attachment,
    frequency: app_commands.Choice[str],
    time: str,
    day: app_commands.Choice[int] | None = None,
):
    tz_name = await guild_settings.timezone_name(interaction.guild_id)
    if not TIME_RE.match(time):
        await interaction.response.send_message(
            f"Invalid time format. Use 24h `HH:MM` ({tz_name}), e.g. `00:00`.", ephemeral=True
        )
        return

    if frequency.value == "weekly" and day is None:
        await interaction.response.send_message(
            "Weekly schedules need a `day` argument.", ephemeral=True
        )
        return

    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        await interaction.response.send_message(
            f"Unsupported file type `{ext}`. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
            ephemeral=True,
        )
        return

    if await storage.name_exists(interaction.guild_id, "audio", name):
        await interaction.response.send_message(
            f"An audio schedule named `{name}` already exists.", ephemeral=True
        )
        return

    await interaction.response.defer()

    guild_dir = AUDIO_DIR / str(interaction.guild_id)
    guild_dir.mkdir(parents=True, exist_ok=True)
    dest = guild_dir / f"{name}{ext}"
    await file.save(dest)

    item = {
        "id": uuid.uuid4().hex,
        "name": name,
        "file_path": str(dest),
        "frequency": frequency.value,
        "day_of_week": day.value if day else None,
        "time": time,
        "tz": tz_name,
        "last_run_date": None,
    }
    await storage.add_item(interaction.guild_id, "audio", item)

    when = f"{DAY_NAMES[day.value]}s at {time} {tz_name}" if day else f"daily at {time} {tz_name}"
    await interaction.followup.send(f"Scheduled audio **{name}** — {when}.")


@audio_group.command(name="remove", description="Remove a scheduled audio playback")
@app_commands.describe(name="Name of the schedule to remove")
async def remove(interaction: discord.Interaction, name: str):
    items = await storage.list_items(interaction.guild_id, "audio")
    item = next((i for i in items if i["name"] == name), None)
    removed = await storage.remove_item(interaction.guild_id, "audio", name)
    if removed:
        if item:
            Path(item["file_path"]).unlink(missing_ok=True)
        await interaction.response.send_message(f"Removed scheduled audio **{name}**.")
    else:
        await interaction.response.send_message(f"No audio schedule named `{name}`.", ephemeral=True)


@remove.autocomplete("name")
async def remove_autocomplete(interaction: discord.Interaction, current: str):
    items = await storage.list_items(interaction.guild_id, "audio")
    return [
        app_commands.Choice(name=i["name"], value=i["name"])
        for i in items
        if current.lower() in i["name"].lower()
    ][:25]


@audio_group.command(name="list", description="List all scheduled audio playbacks")
async def list_audio(interaction: discord.Interaction):
    items = await storage.list_items(interaction.guild_id, "audio")
    if not items:
        await interaction.response.send_message("No scheduled audio configured.", ephemeral=True)
        return

    embed = discord.Embed(title="Scheduled Audio", color=discord.Color.green())
    for audio in items:
        embed.add_field(name=audio["name"], value=_describe(audio), inline=False)
    await interaction.response.send_message(embed=embed)


@audio_group.command(name="run-now", description="Immediately play a scheduled audio track (for testing)")
@app_commands.describe(name="Name of the schedule to run")
async def run_now(interaction: discord.Interaction, name: str):
    items = await storage.list_items(interaction.guild_id, "audio")
    audio = next((i for i in items if i["name"] == name), None)
    if audio is None:
        await interaction.response.send_message(f"No audio schedule named `{name}`.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    ok, error = await play_scheduled_audio(interaction.client, interaction.guild, audio)
    if ok:
        await interaction.followup.send(f"Played **{name}**.", ephemeral=True)
    else:
        await interaction.followup.send(f"Failed to play **{name}**: {error}", ephemeral=True)


@run_now.autocomplete("name")
async def run_now_autocomplete(interaction: discord.Interaction, current: str):
    return await remove_autocomplete(interaction, current)


class AudioSchedule(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.tree.add_command(audio_group)


async def setup(bot: commands.Bot):
    await bot.add_cog(AudioSchedule(bot))
