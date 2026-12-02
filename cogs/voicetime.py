"""Tracks how long members spend in voice channels (AFK channel excluded)."""
import logging
import time
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils.db import guild_bucket, store
from utils.timeutil import format_duration

logger = logging.getLogger("gpbot.voicetime")

# {guild_id: {user_id: {"total": seconds, "months": {"2026-12": seconds}}}}
_voice = store("voicetime")


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _counts(state: discord.VoiceState | None, guild: discord.Guild) -> bool:
    return bool(state and state.channel and state.channel != guild.afk_channel)


class VoiceTime(commands.GroupCog, group_name="voicetime", group_description="Voice channel hangout stats"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.sessions: dict[tuple[int, int], float] = {}  # (guild_id, user_id) -> monotonic start
        self.flush_loop.start()

    async def cog_unload(self):
        self.flush_loop.cancel()
        await self._flush(close_all=True)

    async def _sync_with_current_voice(self):
        """Start sessions for people already in voice; close ones for people who left while we were offline."""
        now = time.monotonic()
        present = set()
        for guild in self.bot.guilds:
            for vc in guild.voice_channels + guild.stage_channels:
                if vc == guild.afk_channel:
                    continue
                present.update((guild.id, m.id) for m in vc.members if not m.bot)
        for key in [k for k in self.sessions if k not in present]:
            await self._flush(only=key)
        for key in present:
            self.sessions.setdefault(key, now)

    async def _flush(self, close_all: bool = False, only: tuple[int, int] | None = None):
        """Add elapsed time for active sessions to the totals."""
        now = time.monotonic()
        keys = [k for k in ([only] if only else list(self.sessions)) if k in self.sessions]
        if not keys:
            return
        month = _month()
        async with _voice.edit() as data:
            for key in keys:
                start = self.sessions.get(key)
                if start is None:
                    continue
                gid, uid = key
                entry = guild_bucket(data, gid).setdefault(str(uid), {"total": 0, "months": {}})
                elapsed = int(now - start)
                entry["total"] += elapsed
                entry["months"][month] = entry["months"].get(month, 0) + elapsed
                if close_all or only:
                    self.sessions.pop(key, None)
                else:
                    self.sessions[key] = start + elapsed

    @commands.Cog.listener()
    async def on_ready(self):
        await self._sync_with_current_voice()

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if member.bot:
            return
        key = (member.guild.id, member.id)
        now = _counts(after, member.guild)
        if now and key not in self.sessions:
            self.sessions[key] = time.monotonic()
        elif not now and key in self.sessions:
            await self._flush(only=key)

    @tasks.loop(minutes=5)
    async def flush_loop(self):
        try:
            await self._flush()
        except Exception:
            logger.exception("Voice time flush failed")

    @flush_loop.before_loop
    async def before_loop(self):
        await self.bot.wait_until_ready()

    async def _stats(self, guild_id: int, user_id: int) -> tuple[int, int]:
        data = await _voice.read()
        entry = data.get(str(guild_id), {}).get(str(user_id), {"total": 0, "months": {}})
        live = 0
        start = self.sessions.get((guild_id, user_id))
        if start is not None:
            live = int(time.monotonic() - start)
        return entry["total"] + live, entry["months"].get(_month(), 0) + live

    @app_commands.command(name="me", description="How much time you (or someone) have spent in voice")
    async def me(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        total, month = await self._stats(interaction.guild_id, user.id)
        await interaction.response.send_message(
            f"🎙️ {user.mention} has spent **{format_duration(total)}** in voice "
            f"({format_duration(month)} this month).",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="leaderboard", description="Who spends the most time in voice")
    @app_commands.choices(period=[
        app_commands.Choice(name="This month", value="month"),
        app_commands.Choice(name="All time", value="all"),
    ])
    async def leaderboard(self, interaction: discord.Interaction, period: app_commands.Choice[str] | None = None):
        period_value = period.value if period else "month"
        data = await _voice.read()
        users = set(data.get(str(interaction.guild_id), {})) | {
            str(uid) for gid, uid in self.sessions if gid == interaction.guild_id
        }
        rows = []
        for uid in users:
            total, month = await self._stats(interaction.guild_id, int(uid))
            value = month if period_value == "month" else total
            if value > 0:
                rows.append((value, uid))
        rows.sort(reverse=True)
        if not rows:
            await interaction.response.send_message("No voice time recorded yet.", ephemeral=True)
            return
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{uid}> — {format_duration(v)}" for i, (v, uid) in enumerate(rows[:15])]
        title = "This month" if period_value == "month" else "All time"
        embed = discord.Embed(title=f"🎙️ Voice leaderboard — {title}", description="\n".join(lines), color=discord.Color.teal())
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot: commands.Bot):
    await bot.add_cog(VoiceTime(bot))
