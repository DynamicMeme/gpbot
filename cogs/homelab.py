"""/status (Unraid containers, disks, host), game server status, and alerts."""
import asyncio
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils import guild_settings, hoststats
from utils.db import guild_bucket, store
from utils.gameserver import check as check_server
from utils.timeutil import format_duration

logger = logging.getLogger("gpbot.homelab")

# {guild_id: {"servers": {name: {"type", "host", "port", "alert"}}}}
_homelab = store("homelab")
DOWN_CHECKS_BEFORE_ALERT = 2  # require ~2 minutes of being down to avoid alerts during quick restarts
GAME_TYPES = [
    app_commands.Choice(name="Minecraft (Java)", value="minecraft"),
    app_commands.Choice(name="Steam / Source query (Valheim, CS2, Rust, ARK, 7DTD…)", value="source"),
    app_commands.Choice(name="Other (TCP port check only)", value="tcp"),
]
DOCKER_HELP = ("Docker isn't connected. Mount `/var/run/docker.sock` into the bot's container, or set "
               "`DOCKER_HOST` to a docker-socket-proxy (see the README).")


def _bar(percent: float, width: int = 12) -> str:
    filled = round(percent / 100 * width)
    return "█" * filled + "░" * (width - filled)


async def _servers(guild_id: int) -> dict:
    data = await _homelab.read()
    return data.get(str(guild_id), {}).get("servers", {})


async def _check_all(servers: dict) -> list[tuple[str, dict, object]]:
    results = await asyncio.gather(*(check_server(s["type"], s["host"], s["port"]) for s in servers.values()))
    return list(zip(servers.keys(), servers.values(), results))


def _server_line(name: str, cfg: dict, st) -> str:
    if not st.online:
        return f"🔴 **{name}** — offline ({st.error})"
    parts = []
    if st.players is not None:
        parts.append(f"{st.players}/{st.max_players} players")
    if st.detail:
        parts.append(st.detail)
    if st.latency_ms is not None:
        parts.append(f"{st.latency_ms} ms")
    return f"🟢 **{name}** — " + " · ".join(parts) if parts else f"🟢 **{name}** — online"


class Homelab(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.started = time.monotonic()
        # alert state
        self._container_seen: dict[str, hoststats.Container] = {}
        self._container_down: dict[str, int] = {}
        self._container_alerted: set[str] = set()
        self._unhealthy_alerted: set[str] = set()
        self._disk_alerted: set[str] = set()
        self._server_down: dict[tuple[int, str], int] = {}
        self._server_alerted: set[tuple[int, str]] = set()
        self.alert_loop.start()

    def cog_unload(self):
        self.alert_loop.cancel()

    # --- /status ---

    @app_commands.command(name="status", description="Unraid server status: containers, disks, uptime")
    @app_commands.default_permissions(manage_guild=True)
    async def status(self, interaction: discord.Interaction):
        await interaction.response.defer()
        embed = discord.Embed(title="🖥️ Server status", color=discord.Color.dark_teal())

        host_lines = []
        up = hoststats.host_uptime_seconds()
        if up is not None:
            host_lines.append(f"**Uptime:** {format_duration(up)}")
        load = hoststats.load_average()
        if load:
            host_lines.append(f"**Load:** {load[0]:.2f} / {load[1]:.2f} / {load[2]:.2f}")
        mem = hoststats.memory()
        if mem:
            used, total = mem
            host_lines.append(f"**Memory:** {hoststats.human_bytes(used)} / {hoststats.human_bytes(total)} ({100 * used / total:.0f}%)")
        host_lines.append(f"**Bot uptime:** {format_duration(time.monotonic() - self.started)}")
        embed.add_field(name="Host", value="\n".join(host_lines), inline=False)

        disks = hoststats.disk_usage()
        if disks:
            embed.add_field(name="Disks", value="\n".join(
                f"`{_bar(d.percent)}` **{d.label}** {d.percent:.0f}% — "
                f"{hoststats.human_bytes(d.total - d.used)} free of {hoststats.human_bytes(d.total)}"
                for d in disks
            ), inline=False)

        try:
            containers = await hoststats.list_containers()
        except hoststats.DockerUnavailable as e:
            embed.add_field(name="Containers", value=DOCKER_HELP if not hoststats.docker_configured() else f"Couldn't reach Docker: {e}", inline=False)
        else:
            running = [c for c in containers if c.running]
            stopped = [c for c in containers if not c.running]
            embed.add_field(
                name=f"Containers — {len(running)}/{len(containers)} running",
                value=(" · ".join(("🟠 " if c.unhealthy else "") + c.name for c in running) or "none")[:1024],
                inline=False,
            )
            if stopped:
                embed.add_field(name="Stopped", value=" · ".join(c.name for c in stopped)[:1024], inline=False)

        servers = await _servers(interaction.guild_id)
        if servers:
            results = await _check_all(servers)
            embed.add_field(name="Game servers", value="\n".join(_server_line(*r) for r in results)[:1024], inline=False)

        await interaction.followup.send(embed=embed)

    # --- game servers ---

    @app_commands.command(name="servers", description="Show game server status")
    async def servers(self, interaction: discord.Interaction):
        servers = await _servers(interaction.guild_id)
        if not servers:
            await interaction.response.send_message("No game servers configured. An admin can add one with `/gameserver add`.", ephemeral=True)
            return
        await interaction.response.defer()
        results = await _check_all(servers)
        embed = discord.Embed(title="🎮 Game servers", description="\n".join(_server_line(*r) for r in results)[:4000],
                              color=discord.Color.green() if all(r[2].online for r in results) else discord.Color.orange())
        await interaction.followup.send(embed=embed)

    gameserver = app_commands.Group(name="gameserver", description="Configure game servers for /servers",
                                    default_permissions=discord.Permissions(manage_guild=True))

    @gameserver.command(name="add", description="Add (or replace) a game server to monitor")
    @app_commands.describe(name="Display name, e.g. 'Minecraft SMP'", type="How to check it",
                           host="IP or hostname", port="Game/query port",
                           alert="Post in the alerts channel when it goes down or comes back")
    @app_commands.choices(type=GAME_TYPES)
    async def gs_add(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 50],
                     type: app_commands.Choice[str], host: app_commands.Range[str, 1, 253],
                     port: app_commands.Range[int, 1, 65535], alert: bool = False):
        await interaction.response.defer(ephemeral=True)
        st = await check_server(type.value, host, port)
        async with _homelab.edit() as data:
            guild_bucket(data, interaction.guild_id).setdefault("servers", {})[name] = {
                "type": type.value, "host": host, "port": port, "alert": alert,
            }
        await interaction.followup.send(
            f"Saved **{name}**. Current status:\n{_server_line(name, {}, st)}"
            + ("" if st.online else "\n(If this server is on a custom Docker network like br0, the bot may need "
                                     "Unraid's *Host access to custom networks* setting, or use a different address.)"),
            ephemeral=True,
        )

    @gameserver.command(name="remove", description="Stop monitoring a game server")
    async def gs_remove(self, interaction: discord.Interaction, name: str):
        async with _homelab.edit() as data:
            removed = guild_bucket(data, interaction.guild_id).setdefault("servers", {}).pop(name, None)
        await interaction.response.send_message(f"Removed **{name}**." if removed else f"No server named `{name}`.", ephemeral=True)

    @gs_remove.autocomplete("name")
    async def gs_autocomplete(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=n, value=n) for n in await _servers(interaction.guild_id)
                if current.lower() in n.lower()][:25]

    @gameserver.command(name="list", description="List configured game servers")
    async def gs_list(self, interaction: discord.Interaction):
        servers = await _servers(interaction.guild_id)
        lines = [f"**{n}** — {s['type']} `{s['host']}:{s['port']}`{' · alerts on' if s.get('alert') else ''}" for n, s in servers.items()]
        await interaction.response.send_message("\n".join(lines) or "No game servers configured.", ephemeral=True)

    # --- alerts config ---

    alerts = app_commands.Group(name="alerts", description="Homelab alerts: stopped containers, full disks, game servers",
                                default_permissions=discord.Permissions(manage_guild=True))

    @alerts.command(name="set-channel", description="Post alerts in this channel")
    @app_commands.describe(disk_threshold="Alert when a disk is at least this full (percent, default 90)")
    async def alerts_set(self, interaction: discord.Interaction, channel: discord.TextChannel,
                         disk_threshold: app_commands.Range[int, 50, 100] = 90):
        await guild_settings.set(interaction.guild_id, "alerts_channel_id", channel.id)
        await guild_settings.set(interaction.guild_id, "alerts_disk_threshold", disk_threshold)
        notes = []
        if not hoststats.docker_configured():
            notes.append("⚠️ " + DOCKER_HELP)
        if not hoststats.configured_disks():
            notes.append("ℹ️ No disks configured for monitoring (set `STATUS_DISKS`, see the README).")
        await interaction.response.send_message(
            f"Alerts will be posted in {channel.mention} (disk threshold {disk_threshold}%)." + "".join("\n" + n for n in notes),
            ephemeral=True,
        )

    @alerts.command(name="disable", description="Stop posting alerts")
    async def alerts_disable(self, interaction: discord.Interaction):
        await guild_settings.set(interaction.guild_id, "alerts_channel_id", None)
        await interaction.response.send_message("Alerts turned off.", ephemeral=True)

    @alerts.command(name="ignore", description="Don't alert about this container")
    async def alerts_ignore(self, interaction: discord.Interaction, container: str):
        ignored = set(await guild_settings.get(interaction.guild_id, "alerts_ignore", []))
        ignored.add(container)
        await guild_settings.set(interaction.guild_id, "alerts_ignore", sorted(ignored))
        await interaction.response.send_message(f"Ignoring `{container}`.", ephemeral=True)

    @alerts.command(name="unignore", description="Alert about this container again")
    async def alerts_unignore(self, interaction: discord.Interaction, container: str):
        ignored = set(await guild_settings.get(interaction.guild_id, "alerts_ignore", []))
        ignored.discard(container)
        await guild_settings.set(interaction.guild_id, "alerts_ignore", sorted(ignored))
        await interaction.response.send_message(f"No longer ignoring `{container}`.", ephemeral=True)

    @alerts_ignore.autocomplete("container")
    async def container_autocomplete(self, interaction: discord.Interaction, current: str):
        try:
            names = [c.name for c in await hoststats.list_containers()]
        except hoststats.DockerUnavailable:
            names = []
        return [app_commands.Choice(name=n, value=n) for n in names if current.lower() in n.lower()][:25]

    @alerts_unignore.autocomplete("container")
    async def ignored_autocomplete(self, interaction: discord.Interaction, current: str):
        ignored = await guild_settings.get(interaction.guild_id, "alerts_ignore", [])
        return [app_commands.Choice(name=n, value=n) for n in ignored if current.lower() in n.lower()][:25]

    # --- alert loop ---

    async def _alert_channels(self) -> list[tuple[discord.Guild, discord.abc.Messageable, dict]]:
        out = []
        for guild in self.bot.guilds:
            s = await guild_settings.all_for(guild.id)
            channel = guild.get_channel(s.get("alerts_channel_id") or 0)
            if channel:
                out.append((guild, channel, s))
        return out

    async def _post(self, channel, text: str):
        try:
            await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            logger.warning("Couldn't post alert in channel %s", channel.id)

    async def _container_alerts(self, targets):
        try:
            containers = {c.name: c for c in await hoststats.list_containers()}
        except hoststats.DockerUnavailable:
            return
        first_run = not self._container_seen
        messages = []
        for name, c in containers.items():
            if c.running:
                self._container_down.pop(name, None)
                if name in self._container_alerted:
                    self._container_alerted.discard(name)
                    messages.append((name, f"🟢 Container **{name}** is running again."))
                if c.unhealthy and name not in self._unhealthy_alerted:
                    self._unhealthy_alerted.add(name)
                    messages.append((name, f"🟠 Container **{name}** is unhealthy ({c.status})."))
                elif not c.unhealthy:
                    self._unhealthy_alerted.discard(name)
            else:
                prev = self._container_seen.get(name)
                # Only alert for containers that were running (not ones that are normally stopped).
                if first_run or prev is None or (not prev.running and name not in self._container_down):
                    continue
                self._container_down[name] = self._container_down.get(name, 0) + 1
                if self._container_down[name] == DOWN_CHECKS_BEFORE_ALERT:
                    self._container_alerted.add(name)
                    messages.append((name, f"🔴 Container **{name}** stopped ({c.status})."))
        self._container_seen = containers
        for name, text in messages:
            for _guild, channel, s in targets:
                if name not in s.get("alerts_ignore", []):
                    await self._post(channel, text)

    async def _disk_alerts(self, targets):
        for d in hoststats.disk_usage():
            for guild, channel, s in targets:
                key = f"{guild.id}:{d.label}"
                threshold = s.get("alerts_disk_threshold", 90)
                if d.percent >= threshold and key not in self._disk_alerted:
                    self._disk_alerted.add(key)
                    await self._post(channel, f"💾 **{d.label}** is {d.percent:.0f}% full "
                                              f"({hoststats.human_bytes(d.total - d.used)} free).")
                elif d.percent < threshold - 2:
                    self._disk_alerted.discard(key)

    async def _server_alerts(self, targets):
        for guild, channel, _s in targets:
            servers = {n: s for n, s in (await _servers(guild.id)).items() if s.get("alert")}
            if not servers:
                continue
            for name, _cfg, st in await _check_all(servers):
                key = (guild.id, name)
                if st.online:
                    self._server_down.pop(key, None)
                    if key in self._server_alerted:
                        self._server_alerted.discard(key)
                        await self._post(channel, f"🟢 Game server **{name}** is back online.")
                else:
                    self._server_down[key] = self._server_down.get(key, 0) + 1
                    if self._server_down[key] == DOWN_CHECKS_BEFORE_ALERT:
                        self._server_alerted.add(key)
                        await self._post(channel, f"🔴 Game server **{name}** is offline ({st.error}).")

    @tasks.loop(minutes=1)
    async def alert_loop(self):
        try:
            targets = await self._alert_channels()
            if not targets:
                return
            await self._container_alerts(targets)
            await self._disk_alerts(targets)
            await self._server_alerts(targets)
        except Exception:
            logger.exception("Alert loop error")

    @alert_loop.before_loop
    async def before_loop(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Homelab(bot))
