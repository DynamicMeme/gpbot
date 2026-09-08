import hmac
import logging
import os
from datetime import datetime, timezone

import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands

from utils import storage
from utils.geocoding import reverse_geocode

logger = logging.getLogger("gpbot.location")

SHARED_SECRET = os.getenv("LOCATION_SHARED_SECRET")
SERVER_PORT = int(os.getenv("LOCATION_SERVER_PORT", "8787"))
STALE_AFTER_MINUTES = 30


class Location(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._runner: web.AppRunner | None = None

    async def cog_load(self):
        if not SHARED_SECRET:
            logger.warning(
                "LOCATION_SHARED_SECRET is not set; the /location ingest endpoint is disabled "
                "(the slash command will still work once a location has been reported some other way)."
            )
            return

        app = web.Application()
        app.router.add_post("/location", self._handle_location)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "0.0.0.0", SERVER_PORT)
        await site.start()
        logger.info("Location ingest server listening on :%s", SERVER_PORT)

    async def cog_unload(self):
        if self._runner:
            await self._runner.cleanup()

    async def _handle_location(self, request: web.Request) -> web.Response:
        expected = f"Bearer {SHARED_SECRET}"
        if not hmac.compare_digest(request.headers.get("Authorization", ""), expected):
            return web.json_response({"error": "unauthorized"}, status=401)

        try:
            payload = await request.json()
            lat = float(payload["lat"])
            lon = float(payload["lon"])
            accuracy = float(payload["accuracy"]) if payload.get("accuracy") is not None else None
        except (KeyError, TypeError, ValueError):
            return web.json_response({"error": "invalid payload"}, status=400)

        if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
            return web.json_response({"error": "invalid coordinates"}, status=400)

        await storage.set_last_location(lat, lon, accuracy)
        logger.info("Received location update: %.5f, %.5f (accuracy=%s)", lat, lon, accuracy)
        return web.json_response({"status": "ok"})

    @staticmethod
    def _format_age(received_at: datetime) -> tuple[str, int]:
        minutes = int((datetime.now(timezone.utc) - received_at).total_seconds() // 60)
        if minutes < 1:
            return "just now", minutes
        if minutes < 60:
            return f"{minutes} minute{'s' if minutes != 1 else ''} ago", minutes
        hours = minutes // 60
        return f"{hours} hour{'s' if hours != 1 else ''} ago", minutes

    @app_commands.command(
        name="whereisdynamicmeme", description="Show DynamicMeme's last reported location"
    )
    async def where_is(self, interaction: discord.Interaction):
        await interaction.response.defer()

        loc = await storage.get_last_location()
        if loc is None:
            await interaction.followup.send("No location has been reported yet.")
            return

        received_at = datetime.fromisoformat(loc["received_at"])
        age_str, age_minutes = self._format_age(received_at)
        place = await reverse_geocode(loc["lat"], loc["lon"])
        maps_url = f"https://maps.google.com/?q={loc['lat']},{loc['lon']}"

        embed = discord.Embed(
            title="📍 DynamicMeme's last known location",
            description=place or f"{loc['lat']:.5f}, {loc['lon']:.5f}",
            color=discord.Color.red(),
        )
        embed.add_field(name="Reported", value=age_str, inline=True)
        if loc.get("accuracy") is not None:
            embed.add_field(name="Accuracy", value=f"~{int(loc['accuracy'])}m", inline=True)
        embed.add_field(name="Map", value=f"[Open in Google Maps]({maps_url})", inline=False)

        if age_minutes > STALE_AFTER_MINUTES:
            embed.set_footer(text="This location may be stale.")

        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Location(bot))
