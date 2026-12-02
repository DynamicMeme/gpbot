"""Events with Going / Maybe / Can't go buttons and a reminder ping before they start.

Buttons use custom_ids "gpbot:rsvp:<event_id>:<status>" and are handled in on_interaction,
so they keep working after the bot restarts.
"""
import logging
import secrets
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils import guild_settings
from utils.db import guild_bucket, store
from utils.timeutil import discord_ts, parse_when

logger = logging.getLogger("gpbot.events")

_events = store("events")  # {guild_id: {event_id: {...}}}
PREFIX = "gpbot:rsvp:"
STATUSES = {
    "going": ("✅", "Going", discord.ButtonStyle.success),
    "maybe": ("❔", "Maybe", discord.ButtonStyle.secondary),
    "no": ("❌", "Can't go", discord.ButtonStyle.danger),
}
CLOSE_AFTER = timedelta(hours=3)
USER_PINGS = discord.AllowedMentions(everyone=False, roles=False, users=True)


def build_embed(ev: dict) -> discord.Embed:
    start = datetime.fromisoformat(ev["start"])
    state = ev.get("state", "open")
    color = {"open": discord.Color.green(), "cancelled": discord.Color.red()}.get(state, discord.Color.greyple())
    title = ev["title"] if state != "cancelled" else f"~~{ev['title']}~~ (cancelled)"
    embed = discord.Embed(title=f"📅 {title}", description=ev.get("description") or None, color=color)
    embed.add_field(name="When", value=f"{discord_ts(start)} ({discord_ts(start, 'R')})", inline=False)
    for key, (emoji, label, _) in STATUSES.items():
        people = [uid for uid, s in ev["rsvps"].items() if s == key]
        value = ", ".join(f"<@{uid}>" for uid in people) or "—"
        if len(value) > 1000:
            value = value[:990] + "…"
        embed.add_field(name=f"{emoji} {label} ({len(people)})", value=value, inline=True)
    embed.set_footer(text=f"Hosted by {ev['host_name']} · Event {ev['id']}")
    return embed


def build_view(ev: dict) -> discord.ui.View | None:
    if ev.get("state", "open") != "open":
        return None
    view = discord.ui.View(timeout=None)
    for key, (emoji, label, style) in STATUSES.items():
        view.add_item(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"{PREFIX}{ev['id']}:{key}"))
    return view


class Events(commands.GroupCog, group_name="event", group_description="Create and manage events with RSVPs"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.check_loop.start()

    def cog_unload(self):
        self.check_loop.cancel()

    @app_commands.command(name="create", description="Post an event people can RSVP to")
    @app_commands.describe(
        title="Event name, e.g. 'Game night'",
        when="Start time: 'friday 8pm', 'tomorrow 7:30pm', '12/31 10pm'",
        description="Optional details",
        channel="Channel to post in (defaults to this one)",
        remind_minutes="Ping Going/Maybe people this many minutes before (0 = no ping)",
    )
    async def create(
        self,
        interaction: discord.Interaction,
        title: app_commands.Range[str, 1, 200],
        when: str,
        description: app_commands.Range[str, 0, 2000] | None = None,
        channel: discord.TextChannel | None = None,
        remind_minutes: app_commands.Range[int, 0, 1440] = 30,
    ):
        tz = await guild_settings.timezone(interaction.guild_id)
        try:
            start = parse_when(when, tz)
        except ValueError as e:
            await interaction.response.send_message(str(e), ephemeral=True)
            return
        if start <= datetime.now(timezone.utc):
            await interaction.response.send_message("That time is in the past.", ephemeral=True)
            return

        channel = channel or interaction.channel
        ev = {
            "id": secrets.token_hex(3),
            "title": title,
            "description": description,
            "start": start.isoformat(),
            "channel_id": channel.id,
            "message_id": None,
            "host_id": interaction.user.id,
            "host_name": interaction.user.display_name,
            "remind_minutes": remind_minutes,
            "reminded": remind_minutes == 0,
            "state": "open",
            "rsvps": {str(interaction.user.id): "going"},
        }
        await interaction.response.defer(ephemeral=True)
        try:
            msg = await channel.send(embed=build_embed(ev), view=build_view(ev))
        except discord.HTTPException:
            await interaction.followup.send(f"I can't post in {channel.mention}.", ephemeral=True)
            return
        ev["message_id"] = msg.id
        async with _events.edit() as data:
            guild_bucket(data, interaction.guild_id)[ev["id"]] = ev
        await interaction.followup.send(f"Event posted: {msg.jump_url}", ephemeral=True)

    @app_commands.command(name="list", description="List upcoming events")
    async def list_events(self, interaction: discord.Interaction):
        data = await _events.read()
        evs = sorted(
            (e for e in data.get(str(interaction.guild_id), {}).values() if e["state"] == "open"),
            key=lambda e: e["start"],
        )
        if not evs:
            await interaction.response.send_message("No upcoming events.", ephemeral=True)
            return
        lines = []
        for e in evs:
            going = sum(1 for s in e["rsvps"].values() if s == "going")
            url = f"https://discord.com/channels/{interaction.guild_id}/{e['channel_id']}/{e['message_id']}"
            lines.append(f"**[{e['title']}]({url})** — {discord_ts(datetime.fromisoformat(e['start']), 'f')} · {going} going")
        await interaction.response.send_message("\n".join(lines)[:2000], ephemeral=True)

    @app_commands.command(name="cancel", description="Cancel an event (host or Manage Events only)")
    @app_commands.describe(event="The event to cancel")
    async def cancel(self, interaction: discord.Interaction, event: str):
        perms = interaction.user.guild_permissions
        async with _events.edit() as data:
            ev = guild_bucket(data, interaction.guild_id).get(event)
            allowed = ev and (ev["host_id"] == interaction.user.id or perms.manage_events or perms.manage_guild)
            if allowed:
                ev["state"] = "cancelled"
        if not ev:
            await interaction.response.send_message("No event with that ID.", ephemeral=True)
            return
        if not allowed:
            await interaction.response.send_message("Only the host or a moderator can cancel this event.", ephemeral=True)
            return
        await self._refresh_message(ev)
        channel = self.bot.get_channel(ev["channel_id"])
        attendees = [uid for uid, s in ev["rsvps"].items() if s in ("going", "maybe") and int(uid) != interaction.user.id]
        if channel and attendees:
            try:
                await channel.send(
                    f"❌ **{ev['title']}** has been cancelled. " + " ".join(f"<@{u}>" for u in attendees),
                    allowed_mentions=USER_PINGS,
                )
            except discord.HTTPException:
                pass
        await interaction.response.send_message(f"Cancelled **{ev['title']}**.", ephemeral=True)

    @cancel.autocomplete("event")
    async def event_autocomplete(self, interaction: discord.Interaction, current: str):
        data = await _events.read()
        evs = [e for e in data.get(str(interaction.guild_id), {}).values() if e["state"] == "open"]
        return [
            app_commands.Choice(name=f"{e['title']} ({e['start'][:10]})"[:100], value=e["id"])
            for e in sorted(evs, key=lambda e: e["start"])
            if current.lower() in e["title"].lower()
        ][:25]

    async def _refresh_message(self, ev: dict) -> None:
        channel = self.bot.get_channel(ev["channel_id"])
        if channel is None or not ev.get("message_id"):
            return
        try:
            await channel.get_partial_message(ev["message_id"]).edit(embed=build_embed(ev), view=build_view(ev))
        except discord.HTTPException:
            logger.info("Couldn't update event message %s", ev["message_id"])

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = (interaction.data or {}).get("custom_id", "")
        if not custom_id.startswith(PREFIX):
            return
        event_id, _, status = custom_id[len(PREFIX):].partition(":")
        if status not in STATUSES:
            return

        uid = str(interaction.user.id)
        async with _events.edit() as data:
            ev = data.get(str(interaction.guild_id), {}).get(event_id)
            if ev and ev["state"] == "open":
                if ev["rsvps"].get(uid) == status:
                    del ev["rsvps"][uid]  # clicking the same button again clears your RSVP
                else:
                    ev["rsvps"][uid] = status
        if not ev or ev["state"] != "open":
            await interaction.response.send_message("This event is closed.", ephemeral=True)
            return
        await interaction.response.edit_message(embed=build_embed(ev), view=build_view(ev))

    @tasks.loop(seconds=30)
    async def check_loop(self):
        now = datetime.now(timezone.utc)
        to_remind, to_close = [], []
        try:
            async with _events.edit() as data:
                for guild_events in data.values():
                    for eid, ev in list(guild_events.items()):
                        start = datetime.fromisoformat(ev["start"])
                        if ev["state"] != "open":
                            if now - start > timedelta(days=7):
                                del guild_events[eid]
                            continue
                        if not ev["reminded"] and now >= start - timedelta(minutes=ev["remind_minutes"]):
                            ev["reminded"] = True
                            if now < start + timedelta(minutes=5):
                                to_remind.append(dict(ev))
                        if now >= start + CLOSE_AFTER:
                            ev["state"] = "ended"
                            to_close.append(dict(ev))
            for ev in to_remind:
                channel = self.bot.get_channel(ev["channel_id"])
                people = [uid for uid, s in ev["rsvps"].items() if s in ("going", "maybe")]
                if channel and people:
                    start = datetime.fromisoformat(ev["start"])
                    try:
                        await channel.send(
                            f"📅 **{ev['title']}** starts {discord_ts(start, 'R')}! " + " ".join(f"<@{u}>" for u in people),
                            allowed_mentions=USER_PINGS,
                        )
                    except discord.HTTPException:
                        logger.info("Couldn't send reminder for event %s", ev["id"])
            for ev in to_close:
                await self._refresh_message(ev)
        except Exception:
            logger.exception("Event loop error")

    @check_loop.before_loop
    async def before_loop(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Events(bot))
