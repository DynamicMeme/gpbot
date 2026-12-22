"""Arrival/departure posts: choose places, and the bot posts when the tracked phone enters or leaves them.

Fed by location updates from cogs/location.py (the "location_update" event).
"""
import logging
import math
import os
import re
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from utils import geocoding, guild_settings, storage
from utils.db import guild_bucket, store
from utils.timeutil import discord_ts

logger = logging.getLogger("gpbot.places")

# {guild_id: {name: {"lat", "lon", "radius", "notify", "inside", "outside_fixes"}}}
_places = store("places")
PERSON = os.getenv("LOCATION_PERSON_NAME", "DynamicMeme")
LEAVE_FIXES = 2         # fixes in a row outside a place before it counts as leaving
LATE_FIX_S = 300        # mention the fix time when the update arrives this late
MAX_PLACES = 25
NOTIFY = {"both": "arrivals and departures", "arrive": "arrivals only", "leave": "departures only"}
COORDS = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def leave_margin(radius: float) -> float:
    return max(50.0, radius * 0.25)


def evaluate(place: dict, lat: float, lon: float, accuracy: float | None) -> bool | None:
    """New inside/outside state for one fix, or None when the fix can't decide it.

    Arriving needs the fix inside the radius. Leaving needs it clearly outside (past an extra
    margin, even allowing for its accuracy), so GPS drift at the edge doesn't count. Very rough
    fixes are ignored.
    """
    acc = accuracy or 0.0
    if acc > max(500.0, place["radius"] * 2):
        return None
    d = distance_m(lat, lon, place["lat"], place["lon"])
    if d <= place["radius"]:
        return True
    if d - acc > place["radius"] + leave_margin(place["radius"]):
        return False
    return None


def transitions(places: dict, lat: float, lon: float, accuracy: float | None) -> list[tuple[str, bool]]:
    """Update each place's state; return (name, arrived) for changes worth announcing.

    Arriving takes one fix inside the place. Leaving takes LEAVE_FIXES fixes in a row clearly
    outside it, so a single stray GPS jump can't fake a departure.
    """
    out = []
    for name, p in places.items():
        state = evaluate(p, lat, lon, accuracy)
        if state is None:
            continue
        if p.get("inside") is None:
            p["inside"], p["outside_fixes"] = state, 0  # first decisive fix: learn, don't post
            continue
        if state:
            p["outside_fixes"] = 0
            if not p["inside"]:
                p["inside"] = True
                out.append((name, True))
        elif p["inside"]:
            p["outside_fixes"] = p.get("outside_fixes", 0) + 1
            if p["outside_fixes"] >= LEAVE_FIXES:
                p["inside"], p["outside_fixes"] = False, 0
                out.append((name, False))
    return [(n, arrived) for n, arrived in out
            if places[n]["notify"] in ("both", "arrive" if arrived else "leave")]


def announcement(name: str, arrived: bool, fix_time: datetime, now: datetime) -> str:
    text = f"📍 **{PERSON}** arrived at **{name}**" if arrived else f"👋 **{PERSON}** left **{name}**"
    if (now - fix_time).total_seconds() > LATE_FIX_S:
        text += f" ({discord_ts(fix_time, 't')})"
    return text


@app_commands.default_permissions(manage_guild=True)
class Places(commands.GroupCog, group_name="places", group_description=f"Post when {PERSON} arrives at or leaves places"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="add", description="Add or update a place (defaults to where the phone is now)")
    @app_commands.describe(
        name="What to call it in posts, e.g. 'Work'",
        address="An address, place name or 'lat, lon'. Leave empty to use the last reported location",
        radius="How close counts as being there, in meters (default 150)",
        notify="What to post (default: arrivals and departures)",
    )
    @app_commands.choices(notify=[app_commands.Choice(name=v.capitalize(), value=k) for k, v in NOTIFY.items()])
    async def add(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 50],
                  address: app_commands.Range[str, 3, 200] | None = None,
                  radius: app_commands.Range[int, 50, 5000] = 150,
                  notify: app_commands.Choice[str] | None = None):
        await interaction.response.defer(ephemeral=True)
        name = name.strip()
        if address is None:
            loc = await storage.get_last_location()
            if loc is None:
                await interaction.followup.send("No location has been reported yet, so give an `address`.")
                return
            lat, lon, where = loc["lat"], loc["lon"], "the last reported location"
            if loc.get("accuracy") and loc["accuracy"] > radius:
                where += f" (it was only accurate to ~{int(loc['accuracy'])} m, so check the map link)"
        elif m := COORDS.match(address):
            lat, lon, where = float(m.group(1)), float(m.group(2)), "those coordinates"
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                await interaction.followup.send("Those coordinates are out of range.")
                return
        else:
            found = await geocoding.forward_geocode(address)
            if found is None:
                await interaction.followup.send("I couldn't find that address. Try adding the town and state, or use `lat, lon`.")
                return
            lat, lon, where = found

        async with _places.edit() as data:
            places = guild_bucket(data, interaction.guild_id)
            updating = name in places
            if not updating and len(places) >= MAX_PLACES:
                await interaction.followup.send(f"You can have up to {MAX_PLACES} places.")
                return
            places[name] = {"lat": lat, "lon": lon, "radius": radius,
                            "notify": notify.value if notify else "both", "inside": None, "outside_fixes": 0}
            # Learn the current state now so adding a place doesn't trigger a post.
            loc = await storage.get_last_location()
            if loc:
                places[name]["inside"] = evaluate(places[name], loc["lat"], loc["lon"], loc.get("accuracy"))

        note = ""
        if not await guild_settings.get(interaction.guild_id, "places_channel_id"):
            note = "\nPick where posts go with `/places channel`."
        await interaction.followup.send(
            f"{'Updated' if updating else 'Added'} **{name}**: {where}, {radius} m radius, "
            f"{NOTIFY[places[name]['notify']]}. [Check it on the map](<https://maps.google.com/?q={lat},{lon}>).{note}"
        )

    @app_commands.command(name="remove", description="Remove a place")
    async def remove(self, interaction: discord.Interaction, name: str):
        async with _places.edit() as data:
            removed = guild_bucket(data, interaction.guild_id).pop(name, None)
        await interaction.response.send_message(f"Removed **{name}**." if removed else f"No place named `{name}`.", ephemeral=True)

    @remove.autocomplete("name")
    async def name_autocomplete(self, interaction: discord.Interaction, current: str):
        data = await _places.read()
        return [app_commands.Choice(name=n, value=n) for n in data.get(str(interaction.guild_id), {})
                if current.lower() in n.lower()][:25]

    @app_commands.command(name="list", description="List places (only you see the reply)")
    async def list_places(self, interaction: discord.Interaction):
        data = await _places.read()
        places = data.get(str(interaction.guild_id), {})
        channel_id = await guild_settings.get(interaction.guild_id, "places_channel_id")
        if not places:
            await interaction.response.send_message("No places yet. Add one with `/places add`.", ephemeral=True)
            return
        lines = []
        for name, p in places.items():
            state = {True: "🟢 there now", False: "away", None: "unknown"}[p.get("inside")]
            lines.append(f"**{name}** — {p['radius']} m · {NOTIFY[p['notify']]} · {state} · "
                         f"[map](<https://maps.google.com/?q={p['lat']},{p['lon']}>)")
        lines.append(f"\nPosts go to {f'<#{channel_id}>' if channel_id else 'nowhere yet (use `/places channel`)'}.")
        await interaction.response.send_message("\n".join(lines)[:2000], ephemeral=True)

    @app_commands.command(name="channel", description="Choose where arrival/departure posts go (leave empty to turn them off)")
    async def channel(self, interaction: discord.Interaction,
                      channel: discord.TextChannel | discord.Thread | None = None):
        await guild_settings.set(interaction.guild_id, "places_channel_id", channel.id if channel else None)
        await interaction.response.send_message(
            f"Arrival/departure posts will go to {channel.mention}." if channel else "Arrival/departure posts turned off.",
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_location_update(self, lat: float, lon: float, accuracy: float | None, fix_time: datetime):
        now = datetime.now(timezone.utc)
        try:
            posts = []
            async with _places.edit() as data:
                for gid, places in data.items():
                    for name, arrived in transitions(places, lat, lon, accuracy):
                        posts.append((int(gid), announcement(name, arrived, fix_time, now)))
            for gid, text in posts:
                channel_id = await guild_settings.get(gid, "places_channel_id")
                channel = self.bot.get_channel(channel_id) if channel_id else None
                if channel is None:
                    continue
                try:
                    await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    logger.warning("Couldn't post an arrival/departure in guild %s", gid)
        except Exception:
            logger.exception("Place check failed")


async def setup(bot: commands.Bot):
    await bot.add_cog(Places(bot))
