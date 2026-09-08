"""Reverse geocoding via OpenStreetMap's Nominatim (free, no API key).

Usage is on-demand only (a user running /whereisdynamicmeme), which stays
well within Nominatim's usage policy of max 1 request/second and a
descriptive User-Agent: https://operations.osmfoundation.org/policies/nominatim/
"""
import logging

import aiohttp

logger = logging.getLogger("gpbot.geocoding")

NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
USER_AGENT = "GPBot-DiscordBot/1.0 (personal use; https://github.com/DynamicMeme/gpbot)"


async def reverse_geocode(lat: float, lon: float) -> str | None:
    params = {"format": "jsonv2", "lat": lat, "lon": lon, "zoom": 14}
    headers = {"User-Agent": USER_AGENT}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                NOMINATIM_URL, params=params, headers=headers, timeout=aiohttp.ClientTimeout(total=5)
            ) as resp:
                if resp.status != 200:
                    logger.warning("Nominatim returned status %s", resp.status)
                    return None
                data = await resp.json()
    except Exception:
        logger.exception("Reverse geocoding request failed")
        return None

    address = data.get("address", {})
    parts = [
        address.get("neighbourhood") or address.get("suburb"),
        address.get("city") or address.get("town") or address.get("village"),
        address.get("state"),
    ]
    parts = [p for p in parts if p]
    return ", ".join(parts) if parts else data.get("display_name")
