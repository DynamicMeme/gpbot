import uuid
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from utils import guild_settings, storage
from utils.actions import play_scheduled_audio
from cogs.post_schedule import (
    DAY_CHOICES, DAY_NAMES, FREQUENCY_CHOICES, TIME_RE, build_schedule_changes, describe_when, find_item,
)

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


@audio_group.command(name="edit", description="Change a scheduled audio playback (only the options you fill in change)")
@app_commands.describe(
    name="The schedule to edit",
    new_name="Rename the schedule",
    file="Replace the audio file (mp3/wav/ogg/m4a)",
    frequency="New frequency",
    time="New time of day in 24h, server time zone (see /settings), e.g. 00:00",
    day="New day of week (for weekly)",
)
@app_commands.choices(frequency=FREQUENCY_CHOICES, day=DAY_CHOICES)
async def edit(
    interaction: discord.Interaction,
    name: str,
    new_name: str | None = None,
    file: discord.Attachment | None = None,
    frequency: app_commands.Choice[str] | None = None,
    time: str | None = None,
    day: app_commands.Choice[int] | None = None,
):
    audio = await find_item(interaction, "audio", name)
    if audio is None:
        await interaction.response.send_message(f"No audio schedule named `{name}`.", ephemeral=True)
        return
    if not any(v is not None for v in (new_name, file, frequency, time, day)):
        await interaction.response.send_message("Nothing to change. Fill in at least one option.", ephemeral=True)
        return

    changes, error = await build_schedule_changes(interaction, audio, frequency, time, day)
    if error:
        await interaction.response.send_message(error, ephemeral=True)
        return
    if new_name:
        if new_name != name and await storage.name_exists(interaction.guild_id, "audio", new_name):
            await interaction.response.send_message(f"Another schedule is already named `{new_name}`.", ephemeral=True)
            return
        changes["name"] = new_name

    if file is not None:
        ext = Path(file.filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            await interaction.response.send_message(
                f"Unsupported file type `{ext}`. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
                ephemeral=True,
            )
            return

    await interaction.response.defer()

    old_path = Path(audio["file_path"])
    new_path = None
    if file is not None:
        guild_dir = AUDIO_DIR / str(interaction.guild_id)
        guild_dir.mkdir(parents=True, exist_ok=True)
        new_path = guild_dir / f"{new_name or name}{ext}"
        # Download to a temp file first so a failed upload doesn't destroy the current file.
        tmp = new_path.with_name(new_path.name + ".part")
        try:
            await file.save(tmp)
        except discord.HTTPException:
            tmp.unlink(missing_ok=True)
            await interaction.followup.send("Couldn't download that file from Discord. Try again.")
            return
        tmp.replace(new_path)
        changes["file_path"] = str(new_path)

    updated, error = await storage.update_item(interaction.guild_id, "audio", audio["id"], changes)
    if error:
        if new_path and new_path != old_path:
            new_path.unlink(missing_ok=True)
        await interaction.followup.send(error)
        return
    if new_path and new_path != old_path:
        old_path.unlink(missing_ok=True)

    await interaction.followup.send(
        f"Updated scheduled audio **{updated['name']}**: `{Path(updated['file_path']).name}` — {describe_when(updated)}."
    )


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
@edit.autocomplete("name")
async def run_now_autocomplete(interaction: discord.Interaction, current: str):
    return await remove_autocomplete(interaction, current)


class AudioSchedule(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.tree.add_command(audio_group)


async def setup(bot: commands.Bot):
    await bot.add_cog(AudioSchedule(bot))
