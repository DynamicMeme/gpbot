"""Self-assign role panels: a message with buttons that toggle roles.

Buttons use custom_ids "gpbot:role:<role_id>" and are handled in on_interaction,
so panels keep working after restarts.
"""
import logging

import discord
from discord import app_commands
from discord.ext import commands

from utils.db import guild_bucket, store

logger = logging.getLogger("gpbot.roles")

# {guild_id: {panel_name: {channel_id, message_id, title, description, buttons: [{role_id, label, emoji}]}}}
_panels = store("role_panels")
PREFIX = "gpbot:role:"


def build_embed(panel: dict) -> discord.Embed:
    desc = panel.get("description") or "Click a button to add or remove a role."
    if panel["buttons"]:
        desc += "\n\n" + "\n".join(
            f"{b.get('emoji') or '•'} <@&{b['role_id']}>" for b in panel["buttons"]
        )
    return discord.Embed(title=panel["title"], description=desc, color=discord.Color.blurple())


def build_view(panel: dict) -> discord.ui.View | None:
    if not panel["buttons"]:
        return None
    view = discord.ui.View(timeout=None)
    for b in panel["buttons"]:
        view.add_item(discord.ui.Button(
            label=b["label"], emoji=b.get("emoji") or None,
            style=discord.ButtonStyle.secondary, custom_id=f"{PREFIX}{b['role_id']}",
        ))
    return view


def _assignable(guild: discord.Guild, role: discord.Role) -> str | None:
    """Return an error message if the bot can't hand out this role."""
    if role.is_default() or role.managed:
        return f"{role.mention} is managed by Discord or an integration and can't be self-assigned."
    if role >= guild.me.top_role:
        return f"{role.mention} is above my highest role. Move my role higher in Server Settings → Roles."
    if role.permissions.administrator or role.permissions.manage_guild or role.permissions.ban_members:
        return f"{role.mention} has moderator/admin permissions; I won't make that self-assignable."
    return None


@app_commands.default_permissions(manage_roles=True)
class Roles(
    commands.GroupCog,
    group_name="roles",
    group_description="Self-assign role button panels",
):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _render(self, panel: dict) -> bool:
        channel = self.bot.get_channel(panel["channel_id"])
        if channel is None:
            return False
        try:
            await channel.get_partial_message(panel["message_id"]).edit(embed=build_embed(panel), view=build_view(panel))
            return True
        except discord.HTTPException:
            logger.exception("Couldn't update role panel")
            return False

    @app_commands.command(name="create-panel", description="Post a new role panel")
    @app_commands.describe(name="Short name to refer to this panel", channel="Where to post it",
                           title="Panel title", description="Optional text above the buttons")
    async def create_panel(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 50],
                           channel: discord.TextChannel, title: app_commands.Range[str, 1, 200] = "Pick your roles",
                           description: app_commands.Range[str, 0, 1000] | None = None):
        data = await _panels.read()
        if name in data.get(str(interaction.guild_id), {}):
            await interaction.response.send_message(f"A panel named `{name}` already exists.", ephemeral=True)
            return
        panel = {"channel_id": channel.id, "message_id": None, "title": title, "description": description, "buttons": []}
        try:
            msg = await channel.send(embed=build_embed(panel))
        except discord.HTTPException:
            await interaction.response.send_message(f"I can't post in {channel.mention}.", ephemeral=True)
            return
        panel["message_id"] = msg.id
        async with _panels.edit() as data:
            guild_bucket(data, interaction.guild_id)[name] = panel
        await interaction.response.send_message(
            f"Panel `{name}` posted in {channel.mention}. Add roles with `/roles add`.", ephemeral=True
        )

    @app_commands.command(name="add", description="Add a role button to a panel")
    @app_commands.describe(panel="Panel name", role="Role the button toggles",
                           label="Button text (defaults to the role name)", emoji="Optional emoji for the button")
    async def add(self, interaction: discord.Interaction, panel: str, role: discord.Role,
                  label: app_commands.Range[str, 1, 80] | None = None, emoji: str | None = None):
        problem = _assignable(interaction.guild, role)
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return
        if emoji:
            emoji = emoji.strip()
            try:
                discord.PartialEmoji.from_str(emoji)
            except Exception:
                emoji = None
        async with _panels.edit() as data:
            p = guild_bucket(data, interaction.guild_id).get(panel)
            error = None
            if p is None:
                error = f"No panel named `{panel}`."
            elif any(b["role_id"] == role.id for b in p["buttons"]):
                error = f"{role.mention} is already on that panel."
            elif len(p["buttons"]) >= 25:
                error = "A panel can have at most 25 buttons."
            else:
                p["buttons"].append({"role_id": role.id, "label": label or role.name, "emoji": emoji})
                snapshot = dict(p)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        if await self._render(snapshot):
            await interaction.followup.send(f"Added {role.mention} to `{panel}`.", ephemeral=True)
        else:
            # Most likely a bad emoji; undo so the panel doesn't break.
            async with _panels.edit() as data:
                p = guild_bucket(data, interaction.guild_id)[panel]
                p["buttons"] = [b for b in p["buttons"] if b["role_id"] != role.id]
            await interaction.followup.send(
                "Couldn't update the panel (invalid emoji, or the panel message was deleted).", ephemeral=True
            )

    @app_commands.command(name="remove", description="Remove a role button from a panel")
    async def remove(self, interaction: discord.Interaction, panel: str, role: discord.Role):
        async with _panels.edit() as data:
            p = guild_bucket(data, interaction.guild_id).get(panel)
            before = len(p["buttons"]) if p else 0
            if p:
                p["buttons"] = [b for b in p["buttons"] if b["role_id"] != role.id]
        if not p or len(p["buttons"]) == before:
            await interaction.response.send_message("That role isn't on that panel.", ephemeral=True)
            return
        await self._render(p)
        await interaction.response.send_message(f"Removed {role.mention} from `{panel}`.", ephemeral=True)

    @app_commands.command(name="delete-panel", description="Delete a role panel and its message")
    async def delete_panel(self, interaction: discord.Interaction, panel: str):
        async with _panels.edit() as data:
            p = guild_bucket(data, interaction.guild_id).pop(panel, None)
        if not p:
            await interaction.response.send_message(f"No panel named `{panel}`.", ephemeral=True)
            return
        channel = self.bot.get_channel(p["channel_id"])
        if channel:
            try:
                await channel.get_partial_message(p["message_id"]).delete()
            except discord.HTTPException:
                pass
        await interaction.response.send_message(f"Deleted panel `{panel}`.", ephemeral=True)

    @app_commands.command(name="list", description="List role panels")
    async def list_panels(self, interaction: discord.Interaction):
        data = await _panels.read()
        panels = data.get(str(interaction.guild_id), {})
        if not panels:
            await interaction.response.send_message("No role panels yet. Create one with `/roles create-panel`.", ephemeral=True)
            return
        lines = [
            f"**{name}** in <#{p['channel_id']}> — " + (", ".join(f"<@&{b['role_id']}>" for b in p["buttons"]) or "no roles")
            for name, p in panels.items()
        ]
        await interaction.response.send_message("\n".join(lines)[:2000], ephemeral=True)

    @add.autocomplete("panel")
    @remove.autocomplete("panel")
    @delete_panel.autocomplete("panel")
    async def panel_autocomplete(self, interaction: discord.Interaction, current: str):
        data = await _panels.read()
        return [
            app_commands.Choice(name=n, value=n)
            for n in data.get(str(interaction.guild_id), {})
            if current.lower() in n.lower()
        ][:25]

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = (interaction.data or {}).get("custom_id", "")
        if not custom_id.startswith(PREFIX) or interaction.guild is None:
            return
        try:
            role = interaction.guild.get_role(int(custom_id[len(PREFIX):]))
        except ValueError:
            return
        if role is None:
            await interaction.response.send_message("That role no longer exists.", ephemeral=True)
            return
        problem = _assignable(interaction.guild, role)
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return
        member = interaction.user
        try:
            if role in member.roles:
                await member.remove_roles(role, reason="Self-assign role panel")
                msg = f"Removed {role.mention}."
            else:
                await member.add_roles(role, reason="Self-assign role panel")
                msg = f"Gave you {role.mention}."
        except discord.Forbidden:
            msg = "I don't have permission to manage that role (I need **Manage Roles** and a higher role)."
        await interaction.response.send_message(msg, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Roles(bot))
