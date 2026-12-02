import random
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from utils.db import guild_bucket, store

# {guild_id: {"next_id": n, "quotes": [{id, content, image, author_id, author_name, channel_id, message_id, saved_by, saved_at, said_at}]}}
_quotes = store("quotes")


def quote_embed(guild_id: int, q: dict) -> discord.Embed:
    embed = discord.Embed(description=q["content"] or None, color=discord.Color.gold(),
                          timestamp=datetime.fromisoformat(q["said_at"]))
    embed.set_author(name=q["author_name"])
    if q.get("image"):
        embed.set_image(url=q["image"])
    link = f"https://discord.com/channels/{guild_id}/{q['channel_id']}/{q['message_id']}"
    embed.add_field(name="​", value=f"— <@{q['author_id']}> · [jump to message]({link})", inline=False)
    embed.set_footer(text=f"Quote #{q['id']}")
    return embed


class Quotes(commands.GroupCog, group_name="quote", group_description="The server quote book"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.ctx_menu = app_commands.ContextMenu(name="Save quote", callback=self.save_quote)
        bot.tree.add_command(self.ctx_menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.ctx_menu.name, type=self.ctx_menu.type)

    async def save_quote(self, interaction: discord.Interaction, message: discord.Message):
        if interaction.guild_id is None:
            await interaction.response.send_message("Quotes only work in a server.", ephemeral=True)
            return
        image = next((a.url for a in message.attachments if (a.content_type or "").startswith("image/")), None)
        if not message.content and not image:
            await interaction.response.send_message("That message has no text or image to quote.", ephemeral=True)
            return
        if message.author.bot:
            await interaction.response.send_message("Bots aren't quotable. 🤖", ephemeral=True)
            return
        async with _quotes.edit() as data:
            bucket = guild_bucket(data, interaction.guild_id)
            quotes = bucket.setdefault("quotes", [])
            existing = next((q for q in quotes if q["message_id"] == message.id), None)
            if existing is None:
                qid = bucket.get("next_id", 1)
                bucket["next_id"] = qid + 1
                q = {
                    "id": qid,
                    "content": message.content[:3000],
                    "image": image,
                    "author_id": message.author.id,
                    "author_name": message.author.display_name,
                    "channel_id": message.channel.id,
                    "message_id": message.id,
                    "saved_by": interaction.user.id,
                    "saved_at": datetime.now(timezone.utc).isoformat(),
                    "said_at": message.created_at.isoformat(),
                }
                quotes.append(q)
        if existing:
            await interaction.response.send_message(f"That's already quote #{existing['id']}.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"📜 Saved to the quote book by {interaction.user.mention}:",
            embed=quote_embed(interaction.guild_id, q),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _all(self, guild_id: int) -> list[dict]:
        data = await _quotes.read()
        return data.get(str(guild_id), {}).get("quotes", [])

    @app_commands.command(name="random", description="Show a random quote")
    @app_commands.describe(user="Only quotes from this person")
    async def random_quote(self, interaction: discord.Interaction, user: discord.User | None = None):
        quotes = [q for q in await self._all(interaction.guild_id) if not user or q["author_id"] == user.id]
        if not quotes:
            await interaction.response.send_message(
                "No quotes yet. Right-click a message → Apps → **Save quote** to add one.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            embed=quote_embed(interaction.guild_id, random.choice(quotes)),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="get", description="Show a quote by number")
    async def get(self, interaction: discord.Interaction, number: int):
        q = next((q for q in await self._all(interaction.guild_id) if q["id"] == number), None)
        if q is None:
            await interaction.response.send_message(f"No quote #{number}.", ephemeral=True)
            return
        await interaction.response.send_message(embed=quote_embed(interaction.guild_id, q),
                                                allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="search", description="Find quotes containing some text")
    async def search(self, interaction: discord.Interaction, text: app_commands.Range[str, 2, 100]):
        hits = [q for q in await self._all(interaction.guild_id) if text.lower() in q["content"].lower()]
        if not hits:
            await interaction.response.send_message("No matching quotes.", ephemeral=True)
            return
        lines = [f"**#{q['id']}** {q['author_name']}: {q['content'][:120]}" for q in hits[-15:]]
        more = f"\n…and {len(hits) - 15} more" if len(hits) > 15 else ""
        await interaction.response.send_message("\n".join(lines)[:1900] + more, ephemeral=True)

    @app_commands.command(name="delete", description="Delete a quote (who saved it, who said it, or a moderator)")
    async def delete(self, interaction: discord.Interaction, number: int):
        is_mod = interaction.user.guild_permissions.manage_messages
        async with _quotes.edit() as data:
            quotes = guild_bucket(data, interaction.guild_id).setdefault("quotes", [])
            q = next((q for q in quotes if q["id"] == number), None)
            allowed = q and (is_mod or interaction.user.id in (q["saved_by"], q["author_id"]))
            if allowed:
                quotes.remove(q)
        if not q:
            await interaction.response.send_message(f"No quote #{number}.", ephemeral=True)
        elif not allowed:
            await interaction.response.send_message("Only the person quoted, whoever saved it, or a moderator can delete it.", ephemeral=True)
        else:
            await interaction.response.send_message(f"Deleted quote #{number}.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Quotes(bot))
