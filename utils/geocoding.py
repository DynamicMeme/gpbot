"""Reverse geocoding via OpenStreetMap's Nominatim (free, no API key).

Usage is on-demand only (a user running /whereisdynamicmeme), which stays
well within Nominatim's usage policy of max 1 request/second and a
descriptive User-Agent: https://operations.osmfoundation.org/policies/nominatim/
"""
import logging
import re

import aiohttp

logger = logging.getLogger("gpbot.geocoding")

NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
USER_AGENT = "GPBot-DiscordBot/1.0 (personal use; https://github.com/DynamicMeme/gpbot)"

# Above this GPS accuracy (meters) the nearest business may not be where the phone really is,
# so only the street is named.
PLACE_NAME_MAX_ACCURACY_M = 75

_LOCALITY_KEYS = ("city", "town", "village", "hamlet", "suburb", "neighbourhood")
# Keys Nominatim uses for the name of the thing at the point (a shop, restaurant, park...).
_FEATURE_KEYS = ("amenity", "shop", "tourism", "leisure", "building", "office", "craft",
                 "historic", "aeroway", "railway", "healthcare", "club", "man_made")


def _clean_municipality(name: str) -> str:
    return re.sub(r"^(Town|City|Village|Township|Borough) of ", "", name)


def describe_place(data: dict, accuracy: float | None) -> str | None:
    """Turn a Nominatim reverse result into e.g.
    "**McDonald's**\\n6035 South Park Avenue, Hamburg, NY"."""
    address = data.get("address") or {}

    locality = next((address[k] for k in _LOCALITY_KEYS if address.get(k)), None)
    municipality = address.get("municipality")
    town = _clean_municipality(municipality) if municipality else locality
    if address.get("country_code") == "us" and address.get("ISO3166-2-lvl4", "").startswith("US-"):
        state = address["ISO3166-2-lvl4"][3:]
    else:
        state = address.get("state") or address.get("country")
    area = ", ".join(p for p in (town, state) if p)

    road = address.get("road") or address.get("pedestrian") or address.get("footway")
    precise = accuracy is None or accuracy <= PLACE_NAME_MAX_ACCURACY_M
    street = None
    if road:
        number = address.get("house_number")
        street = f"{number} {road}" if number and precise else road
        if not precise:
            street = f"near {street}"

    feature = None
    if precise and data.get("category") not in ("highway", "place", "boundary"):
        feature = data.get("name") or next((address[k] for k in _FEATURE_KEYS if address.get(k)), None)
        if feature and road and feature == road:
            feature = None

    line = ", ".join(p for p in (street, area) if p)
    if feature:
        return f"**{feature}**\n{line}" if line else f"**{feature}**"
    return line or data.get("display_name")


async def reverse_geocode(lat: float, lon: float, accuracy: float | None = None) -> str | None:
    params = {"format": "jsonv2", "lat": lat, "lon": lon, "zoom": 18, "addressdetails": 1}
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
    return describe_place(data, accuracy)


async def forward_geocode(query: str) -> tuple[float, float, str] | None:
    """Address or place name -> (lat, lon, display name), or None if nothing matched."""
    params = {"format": "jsonv2", "q": query, "limit": 1}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                NOMINATIM_URL.replace("/reverse", "/search"), params=params,
                headers={"User-Agent": USER_AGENT}, timeout=aiohttp.ClientTimeout(total=8),
            ) as resp:
                if resp.status != 200:
                    logger.warning("Nominatim search returned status %s", resp.status)
                    return None
                results = await resp.json()
    except Exception:
        logger.exception("Address lookup failed")
        return None
    if not results:
        return None
    top = results[0]
    return float(top["lat"]), float(top["lon"]), top.get("display_name", query)
