import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from discord.ext import commands, tasks

from utils import storage
from utils.actions import send_scheduled_post, play_scheduled_audio

logger = logging.getLogger("gpbot.scheduler")


def _local_now(item: dict, now_utc: datetime) -> datetime:
    # Schedules created before time zone support have no "tz" and stay in UTC.
    return now_utc.astimezone(ZoneInfo(item.get("tz") or "UTC"))


def _is_due(item: dict, now_utc: datetime) -> bool:
    now = _local_now(item, now_utc)
    if item["last_run_date"] == now.date().isoformat():
        return False
    if item["time"] != now.strftime("%H:%M"):
        return False
    if item["frequency"] == "weekly" and item["day_of_week"] != now.weekday():
        return False
    return True


class Scheduler(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.check_loop.start()

    def cog_unload(self):
        self.check_loop.cancel()

    @tasks.loop(seconds=30)
    async def check_loop(self):
        now = datetime.now(timezone.utc)

        data = await storage.load_all()
        for guild_id_str, bucket in data.items():
            guild = self.bot.get_guild(int(guild_id_str))
            if guild is None:
                continue

            for post in bucket.get("posts", []):
                if _is_due(post, now):
                    today = _local_now(post, now).date().isoformat()
                    logger.info("Firing post '%s' in guild %s", post["name"], guild_id_str)
                    ok, error = await send_scheduled_post(self.bot, guild, post)
                    if not ok:
                        logger.warning("Post '%s' failed: %s", post["name"], error)
                    await storage.mark_last_run(guild.id, "posts", post["id"], today)

            for audio in bucket.get("audio", []):
                if _is_due(audio, now):
                    today = _local_now(audio, now).date().isoformat()
                    logger.info("Firing audio '%s' in guild %s", audio["name"], guild_id_str)
                    ok, error = await play_scheduled_audio(self.bot, guild, audio)
                    if not ok:
                        logger.info("Audio '%s' skipped: %s", audio["name"], error)
                    await storage.mark_last_run(guild.id, "audio", audio["id"], today)

    @check_loop.before_loop
    async def before_check_loop(self):
        await self.bot.wait_until_ready()

    @check_loop.error
    async def on_check_loop_error(self, error: Exception):
        logger.exception("Scheduler loop crashed, restarting: %s", error)
        if self.check_loop.is_running():
            self.check_loop.restart()


async def setup(bot: commands.Bot):
    await bot.add_cog(Scheduler(bot))
