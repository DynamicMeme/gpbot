"""Daily backups: zip the bot's data folder (and audio files, when they fit) and post it to a channel."""
import asyncio
import io
import logging
import zipfile
from datetime import datetime, time
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils import guild_settings
from utils.db import DATA_DIR

logger = logging.getLogger("gpbot.backup")

AUDIO_DIR = DATA_DIR.parent / "audio_files"
BACKUP_TIME = time(4, 0)  # server time zone
EXCLUDE_SUFFIXES = {".tmp"}
EXCLUDE_NAMES = {"location.json"}  # where DynamicMeme is right now: not worth keeping, not worth posting
DEFAULT_LIMIT = 10 * 1024 * 1024


def _files(base: Path, prefix: str) -> list[tuple[Path, str]]:
    if not base.is_dir():
        return []
    return [(p, f"{prefix}/{p.relative_to(base).as_posix()}") for p in sorted(base.rglob("*"))
            if p.is_file() and p.suffix not in EXCLUDE_SUFFIXES and p.name not in EXCLUDE_NAMES]


def build_zip(limit: int, data_dir: Path = DATA_DIR, audio_dir: Path = AUDIO_DIR) -> tuple[bytes, list[str]]:
    """Zip data/ always, plus audio_files/ if the whole thing still fits under the limit.

    Returns the zip bytes and notes about anything left out.
    """
    def make(entries):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path, arc in entries:
                try:
                    zf.write(path, arc)
                except OSError as e:
                    logger.warning("Backup skipped %s: %s", path, e)
        return buf.getvalue()

    data = _files(data_dir, "data")
    audio = _files(audio_dir, "audio_files")
    if audio:
        full = make(data + audio)
        if len(full) <= limit:
            return full, []
        return make(data), [f"Audio files left out ({len(audio)} files) — they don't fit in one upload."]
    return make(data), []


async def run_backup(channel: discord.abc.Messageable, guild: discord.Guild) -> str:
    limit = getattr(guild, "filesize_limit", 0) or DEFAULT_LIMIT
    blob, notes = await asyncio.to_thread(build_zip, limit)
    tz = await guild_settings.timezone(guild.id)
    stamp = datetime.now(tz).strftime("%Y-%m-%d_%H-%M")
    if len(blob) > limit:
        msg = f"⚠️ Backup is {len(blob) / 1048576:.1f} MiB, over this server's {limit / 1048576:.0f} MiB upload limit. Not posted."
        await channel.send(msg)
        return msg
    text = "\n".join([f"🗄️ GPBot backup — **{stamp}**", *notes])
    await channel.send(text, file=discord.File(io.BytesIO(blob), filename=f"gpbot_backup_{stamp}.zip"))
    return f"Posted a {len(blob) / 1024:.0f} KiB backup."


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class Backup(commands.GroupCog, group_name="backup", group_description="Daily zip backups of the bot's data"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.daily.start()

    async def cog_unload(self):
        self.daily.cancel()

    def _channel(self, guild: discord.Guild, cid) -> discord.abc.Messageable | None:
        ch = guild.get_channel_or_thread(cid or 0)
        return ch if isinstance(ch, (discord.TextChannel, discord.Thread)) else None

    @tasks.loop(minutes=5)
    async def daily(self):
        for guild in self.bot.guilds:
            try:
                settings = await guild_settings.all_for(guild.id)
                channel = self._channel(guild, settings.get("backup_channel_id"))
                if channel is None:
                    continue
                now = datetime.now(await guild_settings.timezone(guild.id))
                today = now.date().isoformat()
                if now.time() < BACKUP_TIME or settings.get("backup_last_date") == today:
                    continue
                await guild_settings.set(guild.id, "backup_last_date", today)  # one try a day, even if it fails
                await run_backup(channel, guild)
            except Exception:
                logger.exception("Daily backup failed for guild %s", guild.id)

    @daily.before_loop
    async def before_daily(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="channel", description="Choose where the daily backup is posted (empty turns it off)")
    @app_commands.describe(channel="Channel for backups — make it one only admins can see")
    async def channel(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        await guild_settings.set(interaction.guild_id, "backup_channel_id", channel.id if channel else None)
        if channel is None:
            return await interaction.response.send_message("Daily backups turned off.", ephemeral=True)
        await interaction.response.send_message(
            f"Backups will be posted in {channel.mention} every day at {BACKUP_TIME.strftime('%-I:%M %p')} (server time). "
            "They include everything the bot stores (reminders, quotes, places, eBay alerts…), so keep that channel private.",
            ephemeral=True)

    @app_commands.command(name="now", description="Post a backup right now")
    async def now(self, interaction: discord.Interaction):
        cid = await guild_settings.get(interaction.guild_id, "backup_channel_id")
        channel = self._channel(interaction.guild, cid) or interaction.channel
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await run_backup(channel, interaction.guild)
        await interaction.followup.send(f"{result} ({channel.mention})", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Backup(bot))
