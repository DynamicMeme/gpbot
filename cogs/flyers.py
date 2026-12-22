"""Weekly flyers: check store websites and post each store's flyer when it changes (ported from FlyerBot).

Scrapers live in the flyers/ package. A flyer counts as new when its list of image URLs changes.
"""
import asyncio
import io
import logging
from datetime import datetime, timezone

import discord
import httpx
from discord import app_commands
from discord.ext import commands, tasks
from PIL import Image

from flyers import SCRAPERS, FlyerResult, FlyerScraper
from utils.db import store
from utils.timeutil import discord_ts

logger = logging.getLogger("gpbot.flyers")

# {"channel_id", "ping_role_id", "interval_minutes", "disabled": [keys],
#  "stores": {key: {"hash", "last_checked", "last_error"}}}
_flyers = store("flyers")
DEFAULT_INTERVAL = 360
MIN_INTERVAL = 15  # don't hammer store sites
MAX_FILE_BYTES = 8 * 1024 * 1024
IMAGES_PER_MESSAGE = 4


def find_scraper(key: str) -> type[FlyerScraper] | None:
    return next((cls for cls in SCRAPERS if cls.store_key == key), None)


def compress_image(data: bytes) -> bytes:
    """Re-encode as JPEG, stepping down quality until it fits Discord's upload limit."""
    img = Image.open(io.BytesIO(data))
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    buf = io.BytesIO()
    for quality in (85, 70, 55, 40):
        buf.seek(0)
        buf.truncate()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        if buf.tell() <= MAX_FILE_BYTES:
            break
    return buf.getvalue()


def image_name(url: str, index: int) -> str:
    ext = url.split("?")[0].rsplit("/", 1)[-1].rsplit(".", 1)
    ext = ext[1].lower() if len(ext) == 2 and ext[1].isalnum() and len(ext[1]) <= 4 else "jpg"
    return f"flyer_{index}.{ext}"


def header_for(result: FlyerResult, ping_role_id: int | None) -> str:
    header = f"**{result.store_name}** — new weekly flyer"
    if result.date_range:
        header += f" ({result.date_range})"
    if ping_role_id:
        header = f"<@&{ping_role_id}> {header}"
    return header


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


async def mark(key: str, *, error: str | None = None, content_hash: str | None = None) -> None:
    async with _flyers.edit() as data:
        s = data.setdefault("stores", {}).setdefault(key, {})
        s["last_checked"] = now_iso()
        s["last_error"] = error
        if content_hash is not None:
            s["hash"] = content_hash


@app_commands.guild_only()
class Flyers(commands.GroupCog, group_name="flyers", group_description="Weekly store flyers"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.lock = asyncio.Lock()  # one sweep at a time; scrapers can start a browser

    async def cog_load(self):
        data = await _flyers.read()
        self.sweep.change_interval(minutes=data.get("interval_minutes") or DEFAULT_INTERVAL)
        self.sweep.start()

    async def cog_unload(self):
        self.sweep.cancel()

    # --- posting -------------------------------------------------------------------------------

    def channel(self, data: dict) -> discord.abc.Messageable | None:
        ch = self.bot.get_channel(data.get("channel_id") or 0)
        return ch if isinstance(ch, (discord.TextChannel, discord.Thread)) else None

    async def post(self, channel: discord.abc.Messageable, result: FlyerResult, ping_role_id: int | None) -> int:
        """Post a store's flyer, up to 4 images per message. Returns how many images were posted."""
        images: list[tuple[str, bytes]] = []
        async with httpx.AsyncClient(follow_redirects=True, timeout=30) as http:
            for i, url in enumerate(result.image_urls, 1):
                try:
                    resp = await http.get(url)
                    resp.raise_for_status()
                    data, name = resp.content, image_name(url, i)
                    if len(data) > MAX_FILE_BYTES:
                        data = await asyncio.to_thread(compress_image, data)
                        name = f"flyer_{i}.jpg"
                    images.append((name, data))
                except Exception as exc:
                    logger.warning("Couldn't download %s image %s: %s", result.store_name, url, exc)

        header = header_for(result, ping_role_id)
        mentions = discord.AllowedMentions(roles=True)
        if not images:
            await channel.send(f"{header}\n{result.source_url}", allowed_mentions=mentions)
            return 0
        for start in range(0, len(images), IMAGES_PER_MESSAGE):
            files = [discord.File(io.BytesIO(b), filename=n) for n, b in images[start:start + IMAGES_PER_MESSAGE]]
            await channel.send(header if start == 0 else None, files=files, allowed_mentions=mentions)
        return len(images)

    async def check_store(self, cls: type[FlyerScraper], *, force: bool = False) -> str:
        """Check one store and post its flyer if it's new (or forced). Returns a short outcome."""
        data = await _flyers.read()
        channel = self.channel(data)
        if channel is None:
            return "no flyer channel set"
        try:
            result = await cls().fetch()
        except Exception as exc:
            logger.exception("Flyer scraper failed: %s", cls.store_name)
            await mark(cls.store_key, error=f"Scraper failed: {exc}"[:300])
            return f"failed: {exc}"[:200]
        if not result or not result.image_urls:
            await mark(cls.store_key, error="No flyer found")
            return "no flyer found"
        old = data.get("stores", {}).get(cls.store_key, {}).get("hash")
        if not force and old == result.content_hash:
            await mark(cls.store_key, content_hash=old)
            return "no change"
        try:
            await self.post(channel, result, data.get("ping_role_id"))
        except discord.DiscordException as exc:
            logger.exception("Couldn't post flyer for %s", cls.store_name)
            await mark(cls.store_key, error=f"Couldn't post: {exc}"[:300])
            return f"couldn't post: {exc}"[:200]
        await mark(cls.store_key, content_hash=result.content_hash)
        return "posted"

    async def check_all(self) -> dict[str, str]:
        async with self.lock:
            data = await _flyers.read()
            disabled = set(data.get("disabled", []))
            outcomes = {}
            for cls in SCRAPERS:
                if cls.store_key in disabled:
                    continue
                outcomes[cls.store_name] = await self.check_store(cls)
                logger.info("Flyers: %s — %s", cls.store_name, outcomes[cls.store_name])
            return outcomes

    @tasks.loop(minutes=DEFAULT_INTERVAL)
    async def sweep(self):
        try:
            await self.check_all()
        except Exception:
            logger.exception("Flyer sweep failed")

    @sweep.before_loop
    async def before_sweep(self):
        await self.bot.wait_until_ready()

    # --- commands ------------------------------------------------------------------------------

    async def store_autocomplete(self, interaction: discord.Interaction, current: str):
        cur = current.lower()
        return [app_commands.Choice(name=cls.store_name, value=cls.store_key) for cls in SCRAPERS
                if cur in cls.store_key.lower() or cur in cls.store_name.lower()][:25]

    async def _scraper_or_reply(self, interaction: discord.Interaction, key: str):
        cls = find_scraper(key)
        if cls is None:
            names = ", ".join(c.store_name for c in SCRAPERS)
            await interaction.response.send_message(f"Unknown store. Pick one of: {names}", ephemeral=True)
        return cls

    @app_commands.command(name="check", description="Check every enabled store for a new flyer now")
    async def check(self, interaction: discord.Interaction):
        if self.lock.locked():
            return await interaction.response.send_message("A check is already running — give it a minute.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        outcomes = await self.check_all()
        if not outcomes:
            return await interaction.followup.send("Every store is disabled.", ephemeral=True)
        lines = [f"**{name}** — {outcome}" for name, outcome in outcomes.items()]
        await interaction.followup.send("\n".join(lines), ephemeral=True)

    @app_commands.command(name="force", description="Post a store's current flyer even if it hasn't changed")
    @app_commands.describe(store="Store to post")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def force(self, interaction: discord.Interaction, store: str):
        cls = await self._scraper_or_reply(interaction, store)
        if cls is None:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.lock:
            outcome = await self.check_store(cls, force=True)
        await interaction.followup.send(f"**{cls.store_name}** — {outcome}", ephemeral=True)

    @app_commands.command(name="status", description="Show the flyer channel, check interval and each store's last check")
    async def status(self, interaction: discord.Interaction):
        data = await _flyers.read()
        disabled = set(data.get("disabled", []))
        ch = data.get("channel_id")
        lines = [f"**Channel:** {f'<#{ch}>' if ch else 'not set — use `/flyers channel`'}",
                 f"**Checks:** every {data.get('interval_minutes') or DEFAULT_INTERVAL} minutes"]
        if data.get("ping_role_id"):
            lines.append(f"**Pings:** <@&{data['ping_role_id']}>")
        if self.sweep.next_iteration:
            lines.append(f"**Next check:** {discord_ts(self.sweep.next_iteration, 'R')}")
        lines.append("")
        for cls in SCRAPERS:
            s = data.get("stores", {}).get(cls.store_key, {})
            mark_ = "⚪ (disabled)" if cls.store_key in disabled else "🟢"
            when = "never"
            if s.get("last_checked"):
                when = discord_ts(datetime.fromisoformat(s["last_checked"]), "R")
            line = f"{mark_} **{cls.store_name}** — last checked {when}"
            if s.get("last_error"):
                line += f"\n  ⚠️ {s['last_error']}"
            lines.append(line)
        await interaction.response.send_message("\n".join(lines), ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="channel", description="Choose where flyers are posted, and optionally a role to ping")
    @app_commands.describe(channel="Channel for flyers (defaults to this one)", ping="Role to ping with each new flyer",
                           no_ping="Stop pinging a role")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def set_channel(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None,
                          ping: discord.Role | None = None, no_ping: bool = False):
        target = channel or interaction.channel
        if not isinstance(target, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message("Pick a text channel.", ephemeral=True)
        async with _flyers.edit() as data:
            data["channel_id"] = target.id
            if ping:
                data["ping_role_id"] = ping.id
            elif no_ping:
                data.pop("ping_role_id", None)
            role = data.get("ping_role_id")
        msg = f"Flyers will be posted in {target.mention}"
        msg += f", pinging <@&{role}>." if role else "."
        await interaction.response.send_message(msg, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    async def _toggle(self, interaction: discord.Interaction, key: str, enable: bool):
        cls = await self._scraper_or_reply(interaction, key)
        if cls is None:
            return
        async with _flyers.edit() as data:
            disabled = set(data.get("disabled", []))
            (disabled.discard if enable else disabled.add)(cls.store_key)
            data["disabled"] = sorted(disabled)
        if enable:
            msg = f"Enabled **{cls.store_name}** — it'll be checked on the next sweep."
        else:
            msg = f"Disabled **{cls.store_name}**. `/flyers force` still works on it."
        await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(name="enable", description="Start checking a store again")
    @app_commands.describe(store="Store to enable")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def enable(self, interaction: discord.Interaction, store: str):
        await self._toggle(interaction, store, True)

    @app_commands.command(name="disable", description="Stop checking a store")
    @app_commands.describe(store="Store to disable")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def disable(self, interaction: discord.Interaction, store: str):
        await self._toggle(interaction, store, False)

    @app_commands.command(name="interval", description="Change how often stores are checked")
    @app_commands.describe(minutes=f"Minutes between checks (at least {MIN_INTERVAL})")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def interval(self, interaction: discord.Interaction, minutes: app_commands.Range[int, MIN_INTERVAL, 10080]):
        async with _flyers.edit() as data:
            data["interval_minutes"] = minutes
        self.sweep.change_interval(minutes=minutes)
        await interaction.response.send_message(f"Checking every {minutes} minutes from now on.", ephemeral=True)

    force.autocomplete("store")(store_autocomplete)
    enable.autocomplete("store")(store_autocomplete)
    disable.autocomplete("store")(store_autocomplete)


async def setup(bot: commands.Bot):
    await bot.add_cog(Flyers(bot))
