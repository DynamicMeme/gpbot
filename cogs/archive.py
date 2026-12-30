"""Export the whole server's chat history to text files on the host, for archiving.

/archive start walks every text channel, voice-channel chat, forum post and thread (active and
archived), oldest message first, and writes:

    archives/<server>_<date>/
        README.txt              what's in the export and how it was made
        all_messages.txt        every message from every channel, in time order, labelled by channel
        channels/<name>.txt     one file per channel or thread, in time order
        attachments/<name>/...  downloaded attachments (only when include_attachments is on)

It runs in the background; /archive status shows progress and the requester gets a DM when done.
"""
import asyncio
import heapq
import json
import logging
import os
import re
import shutil
import time
import uuid
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from utils import guild_settings

logger = logging.getLogger("gpbot.archive")

ARCHIVE_DIR = Path(os.getenv("ARCHIVE_DIR", Path(__file__).resolve().parent.parent / "archives"))
INDENT = "    "
NORMAL_TYPES = {discord.MessageType.default, discord.MessageType.reply,
                discord.MessageType.chat_input_command, discord.MessageType.context_menu_command,
                discord.MessageType.thread_starter_message}


def safe_name(text: str, limit: int = 80) -> str:
    text = re.sub(r"[^\w\-. ]+", "_", text, flags=re.UNICODE).strip(" ._")
    return (text or "unnamed")[:limit]


def author_label(name: str, username: str, bot: bool) -> str:
    label = name if name == username else f"{name} (@{username})"
    return f"{label} [BOT]" if bot else label


def record_for(message: discord.Message, label: str, attachments: list[str]) -> dict:
    """Everything needed to render one message, as plain JSON."""
    a = message.author
    rec = {
        "ts": message.created_at.astimezone(timezone.utc).isoformat(),
        "channel": label,
        "id": message.id,
        "author": author_label(getattr(a, "display_name", a.name), a.name, a.bot),
        "content": message.clean_content if message.type in NORMAL_TYPES else (message.system_content or ""),
        "system": message.type not in NORMAL_TYPES,
        "attachments": attachments,
    }
    if message.edited_at:
        rec["edited"] = True
    ref = message.reference.resolved if message.reference else None
    if isinstance(ref, discord.Message):
        snippet = " ".join(ref.clean_content.split())
        rec["reply_to"] = {"author": ref.author.display_name,
                           "text": snippet[:80] + ("…" if len(snippet) > 80 else "")}
    elif message.reference and message.type == discord.MessageType.reply:
        rec["reply_to"] = {"author": "?", "text": "(deleted message)"}
    extras = []
    for e in message.embeds:
        if e.type == "rich" and (e.title or e.description):
            extras.append(f"[embed: {' — '.join(x for x in (e.title, e.description) if x)}]")
    extras += [f"[sticker: {s.name}]" for s in message.stickers]
    if getattr(message, "poll", None):
        extras.append(f"[poll: {message.poll.question} — " + " / ".join(x.text for x in message.poll.answers) + "]")
    if extras:
        rec["extras"] = extras
    return rec


def render(rec: dict, tz, with_channel: bool) -> str:
    when = datetime.fromisoformat(rec["ts"]).astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")
    where = f"#{rec['channel']} | " if with_channel else ""
    edited = " (edited)" if rec.get("edited") else ""
    content_lines = rec["content"].splitlines() or [""]
    if rec.get("system"):
        lines = [f"[{when}] {where}* {content_lines[0]}".rstrip()]
    else:
        lines = [f"[{when}] {where}{rec['author']}{edited}: {content_lines[0]}".rstrip()]
    if rec.get("reply_to"):
        r = rec["reply_to"]
        lines.append(f"{INDENT}↳ replying to {r['author']}: {r['text']}")
    lines += [INDENT + line for line in content_lines[1:]]
    lines += [INDENT + x for x in rec.get("extras", [])]
    lines += [f"{INDENT}📎 {x}" for x in rec["attachments"]]
    return "\n".join(lines)


# --- zipping an export for download ------------------------------------------------------------

STORED_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4", ".mov", ".webm", ".mp3", ".ogg", ".m4a",
                   ".zip", ".7z", ".rar", ".gz", ".pdf"}  # already compressed: deflating gains nothing
ENTRY_OVERHEAD = 200   # zip headers per file, roughly
MAX_PARTS = 25


def list_exports() -> list[Path]:
    """Finished export folders, newest first."""
    if not ARCHIVE_DIR.is_dir():
        return []
    found = [d for d in ARCHIVE_DIR.iterdir() if d.is_dir() and not d.name.startswith(".") and (d / "README.txt").exists()]
    return sorted(found, key=lambda d: d.stat().st_mtime, reverse=True)


def _text_chunks(path: Path, arc: str, budget: int):
    """Yield (arcname, bytes) pieces of a text file, each compressing to under budget."""
    raw = path.read_bytes()
    packed = len(zlib.compress(raw, 6))
    if packed + ENTRY_OVERHEAD <= budget:
        yield arc, raw
        return
    target = max(1, int(len(raw) * (budget * 0.85) / packed))  # raw bytes per piece
    stem, _, ext = arc.rpartition(".")
    lines, piece, size, n = raw.splitlines(keepends=True), [], 0, 1
    for line in lines:
        if piece and size + len(line) > target:
            yield f"{stem}.part{n}.{ext}", b"".join(piece)
            piece, size, n = [], 0, n + 1
        piece.append(line)
        size += len(line)
    if piece:
        yield f"{stem}.part{n}.{ext}", b"".join(piece)


def plan_parts(folder: Path, budget: int, with_attachments: bool):
    """Group the export's files into zips that each fit under budget.

    Returns (parts, too_big): each part is a list of (arcname, source) where source is bytes (a text
    piece) or a Path (stored as-is); too_big lists attachments larger than one upload.
    """
    entries, too_big = [], []
    texts = [folder / "README.txt", folder / "all_messages.txt", *sorted((folder / "channels").glob("*.txt"))]
    for path in texts:
        if path.exists():
            for arc, data in _text_chunks(path, path.relative_to(folder).as_posix(), budget):
                entries.append((arc, data, len(zlib.compress(data, 6)) + ENTRY_OVERHEAD))
    if with_attachments and (folder / "attachments").is_dir():
        for path in sorted((folder / "attachments").rglob("*")):
            if not path.is_file():
                continue
            arc, size = path.relative_to(folder).as_posix(), path.stat().st_size + ENTRY_OVERHEAD
            if size > budget:
                too_big.append(arc)
            else:
                entries.append((arc, path, size))
    parts, current, used = [], [], 0
    for arc, source, size in entries:
        if current and used + size > budget:
            parts.append(current)
            current, used = [], 0
        current.append((arc, source))
        used += size
    if current:
        parts.append(current)
    return parts, too_big


def write_zip(dest: Path, entries) -> None:
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for arc, source in entries:
            if isinstance(source, bytes):
                zf.writestr(arc, source)
            else:
                stored = source.suffix.lower() in STORED_SUFFIXES
                zf.write(source, arc, compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)


@dataclass
class Job:
    guild_id: int
    requester_id: int
    include_attachments: bool
    folder: Path
    started: float = field(default_factory=time.monotonic)
    ended: float | None = None
    channels_total: int = 0
    channels_done: int = 0
    current: str = ""
    messages: int = 0
    attachments: int = 0
    attachment_bytes: int = 0
    skipped: list = field(default_factory=list)
    task: asyncio.Task | None = None


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class Archive(commands.GroupCog, group_name="archive", group_description="Export the server's chat history to files"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.jobs: dict[int, Job] = {}

    async def cog_unload(self):
        for job in self.jobs.values():
            if job.task and not job.task.done():
                job.task.cancel()

    # --- collecting ----------------------------------------------------------------------------

    async def _sources(self, guild: discord.Guild) -> list[tuple[str, discord.abc.Messageable]]:
        """Every place messages can live, as (label, channel), channels before their threads."""
        out = []
        try:
            active = await guild.active_threads()
        except discord.HTTPException:
            active = []
        chans = sorted(guild.channels, key=lambda c: (c.category.position if c.category else -1, c.position))
        for ch in chans:
            if isinstance(ch, discord.CategoryChannel):
                continue
            if isinstance(ch, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel)):
                out.append((ch.name, ch))
            if not isinstance(ch, (discord.TextChannel, discord.ForumChannel)):
                continue
            threads = {t.id: t for t in active if t.parent_id == ch.id}
            for private in (False, True):
                if private and not isinstance(ch, discord.TextChannel):
                    continue
                try:
                    async for t in ch.archived_threads(limit=None, private=private):
                        threads[t.id] = t
                except (discord.Forbidden, discord.HTTPException):
                    pass
            for t in sorted(threads.values(), key=lambda t: t.created_at or datetime.min.replace(tzinfo=timezone.utc)):
                out.append((f"{ch.name} › {t.name}", t))
        return out

    async def _save_attachments(self, job: Job, message: discord.Message, label: str) -> list[str]:
        names = []
        folder = job.folder / "attachments" / safe_name(label)
        for att in message.attachments:
            rel = Path("attachments") / safe_name(label) / f"{message.id}_{safe_name(att.filename, 120)}"
            if not job.include_attachments:
                names.append(f"{att.filename} (not included)")
                continue
            try:
                folder.mkdir(parents=True, exist_ok=True)
                await att.save(job.folder / rel)
                job.attachments += 1
                job.attachment_bytes += att.size
                names.append(rel.as_posix())
            except (discord.HTTPException, OSError) as e:
                names.append(f"{att.filename} (download failed: {e.__class__.__name__})")
        return names

    async def _run(self, job: Job, guild: discord.Guild):
        work = job.folder / ".work"
        work.mkdir(parents=True, exist_ok=True)
        tz = await guild_settings.timezone(guild.id)
        status, parts = "finished", []
        try:
            sources = await self._sources(guild)
            job.channels_total = len(sources)
            for i, (label, ch) in enumerate(sources):
                job.current = label
                path = work / f"{i:04d}.jsonl"
                count = 0
                try:
                    with path.open("w", encoding="utf-8") as f:
                        async for m in ch.history(limit=None, oldest_first=True):
                            atts = await self._save_attachments(job, m, label) if m.attachments else []
                            f.write(json.dumps(record_for(m, label, atts), ensure_ascii=False) + "\n")
                            count += 1
                            job.messages += 1
                except discord.Forbidden:
                    job.skipped.append(f"#{label} (no access)")
                except discord.HTTPException as e:
                    job.skipped.append(f"#{label} ({e.status} {e.text[:60]})")
                finally:
                    if count:
                        parts.append((label, path, count))
                job.channels_done += 1
        except asyncio.CancelledError:
            status = "cancelled (the files hold everything collected before that)"
        except Exception as e:
            status = f"failed ({e.__class__.__name__}: {e}); the files hold everything collected before that"
            logger.exception("Archive failed")
        try:
            job.current = "writing files"
            await asyncio.to_thread(self._write_outputs, job, guild, parts, tz, status)
        except Exception as e:
            status = f"failed while writing files ({e.__class__.__name__}: {e})"
            logger.exception("Archive write failed")
        finally:
            shutil.rmtree(work, ignore_errors=True)
            job.current = status
            job.ended = time.monotonic()
            await self._notify(job, status)

    def _write_outputs(self, job: Job, guild: discord.Guild, parts, tz, status: str):
        chan_dir = job.folder / "channels"
        chan_dir.mkdir(parents=True, exist_ok=True)
        used = set()
        for label, path, _ in parts:
            name = safe_name(label.replace(" › ", " - "))
            while name in used:
                name += "_"
            used.add(name)
            with path.open(encoding="utf-8") as src, (chan_dir / f"{name}.txt").open("w", encoding="utf-8") as out:
                out.write(f"#{label} — {guild.name}\n\n")
                for line in src:
                    out.write(render(json.loads(line), tz, False) + "\n")

        def stream(path):
            with path.open(encoding="utf-8") as f:
                for line in f:
                    rec = json.loads(line)
                    yield rec["id"], rec  # Discord ids grow with time, so they sort chronologically

        with (job.folder / "all_messages.txt").open("w", encoding="utf-8") as out:
            out.write(f"{guild.name} — every message, oldest first\n\n")
            for _, rec in heapq.merge(*(stream(p) for _, p, _ in parts), key=lambda x: x[0]):
                out.write(render(rec, tz, True) + "\n")

        now = datetime.now(tz)
        readme = [
            f"Discord server: {guild.name} (id {guild.id})",
            f"Exported: {now:%Y-%m-%d %H:%M %Z} by GPBot",
            f"Times are in {tz.key}.",
            f"Messages: {job.messages:,} in {len(parts)} channels and threads",
            *([] if status == "finished" else [f"Status: {status}"]),
            f"Attachments: {'included, ' + str(job.attachments) + ' files in attachments/' if job.include_attachments else 'not included (file names are listed)'}",
            "",
            "Files:",
            "  all_messages.txt  every message, oldest first, each labelled with its #channel",
            "  channels/         one file per channel or thread (thread files are named 'channel - thread')",
            *(["  attachments/      downloaded files, named <message id>_<file name>"] if job.include_attachments else []),
            "",
            "Line format: [date time] Display name (@username): message",
            "  Lines starting with '*' are Discord system messages (joins, pins, boosts).",
            "  Indented lines continue the message above, show what it replied to (↳), embeds, stickers, polls and attachments (📎).",
            "  Mentions are written as @name. Deleted messages and channels can't be exported.",
        ]
        if job.skipped:
            readme += ["", "Skipped:", *("  " + s for s in job.skipped)]
        (job.folder / "README.txt").write_text("\n".join(readme) + "\n", encoding="utf-8")

    async def _notify(self, job: Job, status: str):
        user = self.bot.get_user(job.requester_id)
        if user is None:
            return
        try:
            await user.send(f"🗃️ Server archive {status}.\n{self._summary(job)}")
        except Exception:
            logger.warning("Couldn't DM the archive result")

    def _summary(self, job: Job) -> str:
        host = os.getenv("ARCHIVE_HOST_DIR")
        where = f"{host.rstrip('/')}/{job.folder.name}" if host else str(job.folder)
        mins = ((job.ended or time.monotonic()) - job.started) / 60
        lines = [f"**Folder:** `{where}`",
                 f"**Progress:** {job.channels_done}/{job.channels_total or '?'} channels · {job.messages:,} messages · {mins:.0f} min",
                 f"**Now:** {job.current or 'starting'}"]
        if job.include_attachments:
            lines.append(f"**Attachments:** {job.attachments:,} files, {job.attachment_bytes / 1048576:,.0f} MiB")
        if job.skipped:
            lines.append(f"**Skipped:** {', '.join(job.skipped[:10])}")
        return "\n".join(lines)

    # --- commands ------------------------------------------------------------------------------

    @app_commands.command(name="start", description="Export every message in this server to text files on the bot's host")
    @app_commands.describe(include_attachments="Download images and files too (can be large and slow). Off lists file names only")
    @app_commands.checks.has_permissions(administrator=True)
    async def start(self, interaction: discord.Interaction, include_attachments: bool):
        job = self.jobs.get(interaction.guild_id)
        if job and job.task and not job.task.done():
            return await interaction.response.send_message("An archive is already running — see `/archive status`.", ephemeral=True)
        if not self.bot.intents.message_content:
            return await interaction.response.send_message(
                "The bot doesn't have the Message Content intent right now, so messages would come out empty.", ephemeral=True)
        guild = interaction.guild
        tz = await guild_settings.timezone(guild.id)
        folder = ARCHIVE_DIR / f"{safe_name(guild.name, 40)}_{datetime.now(tz):%Y-%m-%d_%H%M}"
        folder.mkdir(parents=True, exist_ok=True)
        job = Job(guild.id, interaction.user.id, include_attachments, folder)
        job.task = asyncio.create_task(self._run(job, guild))
        self.jobs[guild.id] = job
        await interaction.response.send_message(
            "🗃️ Archiving started. It runs in the background; Discord only hands out 100 messages per request, so a "
            "big server can take a while. `/archive status` shows progress, and I'll DM you when it's done.\n"
            + self._summary(job), ephemeral=True)

    @app_commands.command(name="status", description="Show the progress of the current or last archive")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def status(self, interaction: discord.Interaction):
        job = self.jobs.get(interaction.guild_id)
        if not job:
            return await interaction.response.send_message("No archive has been run since the bot started.", ephemeral=True)
        await interaction.response.send_message(self._summary(job), ephemeral=True)

    @app_commands.command(name="cancel", description="Stop the running archive (files written so far are kept)")
    @app_commands.checks.has_permissions(administrator=True)
    async def cancel(self, interaction: discord.Interaction):
        job = self.jobs.get(interaction.guild_id)
        if not job or not job.task or job.task.done():
            return await interaction.response.send_message("No archive is running.", ephemeral=True)
        job.task.cancel()
        await interaction.response.send_message("Cancelling the archive.", ephemeral=True)

    @app_commands.command(name="download", description="Get an export as zip files (only you can see them)")
    @app_commands.describe(export="Which export (newest by default)",
                           include_attachments="Include downloaded attachments, if the export has them")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def download(self, interaction: discord.Interaction, export: str | None = None,
                       include_attachments: bool = False):
        exports = list_exports()
        prefix = safe_name(interaction.guild.name, 40) + "_"
        exports = [d for d in exports if d.name.startswith(prefix)]  # this server's only
        folder = next((d for d in exports if d.name == export), None) if export else (exports[0] if exports else None)
        if folder is None:
            msg = "No finished exports yet — run `/archive start` first." if not export else "I can't find that export."
            return await interaction.response.send_message(msg, ephemeral=True)
        job = self.jobs.get(interaction.guild_id)
        if job and job.folder == folder and job.task and not job.task.done():
            return await interaction.response.send_message("That export is still running.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        limit = getattr(interaction.guild, "filesize_limit", 0) or 10 * 1024 * 1024
        budget = int(limit * 0.95) - 4096
        parts, too_big = await asyncio.to_thread(plan_parts, folder, budget, include_attachments)
        if not parts:
            return await interaction.followup.send("That export is empty.", ephemeral=True)
        if len(parts) > MAX_PARTS:
            host = os.getenv("ARCHIVE_HOST_DIR", str(ARCHIVE_DIR))
            return await interaction.followup.send(
                f"That would take {len(parts)} zip files of {limit // 1048576} MiB — too many to post. "
                f"Grab it from the server instead: `{host.rstrip('/')}/{folder.name}`", ephemeral=True)
        tmp = ARCHIVE_DIR / ".downloads" / uuid.uuid4().hex
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            total = len(parts)
            for n, entries in enumerate(parts, 1):
                name = f"{folder.name}.zip" if total == 1 else f"{folder.name}_part{n}of{total}.zip"
                path = tmp / name
                await asyncio.to_thread(write_zip, path, entries)
                note = f"🗃️ **{folder.name}**" + (f" — part {n} of {total}" if total > 1 else "")
                if n == total and too_big:
                    note += f"\n⚠️ {len(too_big)} attachment(s) are bigger than one upload and were left out; they're in the folder on the server."
                await interaction.followup.send(note, file=discord.File(path, filename=name), ephemeral=True)
                path.unlink(missing_ok=True)
        except discord.HTTPException as e:
            await interaction.followup.send(f"Couldn't upload the zip: {e.text or e}", ephemeral=True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    @download.autocomplete("export")
    async def export_autocomplete(self, interaction: discord.Interaction, current: str):
        prefix = safe_name(interaction.guild.name, 40) + "_"
        return [app_commands.Choice(name=d.name, value=d.name) for d in list_exports()
                if d.name.startswith(prefix) and current.lower() in d.name.lower()][:25]


async def setup(bot: commands.Bot):
    await bot.add_cog(Archive(bot))
