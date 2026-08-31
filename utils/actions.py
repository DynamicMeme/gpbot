"""Shared logic for firing a scheduled post or scheduled audio playback.

Used by both the background scheduler loop and the /run-now slash commands
so behavior is identical whether triggered automatically or manually.
"""
import asyncio
import logging

import discord

logger = logging.getLogger("gpbot.actions")


async def send_scheduled_post(bot: discord.Client, guild: discord.Guild, post: dict) -> tuple[bool, str | None]:
    channel = guild.get_channel(post["channel_id"])
    if channel is None:
        msg = f"Channel {post['channel_id']} not found (deleted or bot lost access)."
        logger.warning("Post '%s' in guild %s: %s", post["name"], guild.id, msg)
        return False, msg

    try:
        await channel.send(post["message"])
        return True, None
    except discord.Forbidden:
        msg = f"Missing permission to send messages in #{channel}."
        logger.warning("Post '%s' in guild %s: %s", post["name"], guild.id, msg)
        return False, msg
    except discord.HTTPException as e:
        logger.exception("Post '%s' in guild %s failed to send", post["name"], guild.id)
        return False, str(e)


def most_populated_voice_channel(guild: discord.Guild) -> discord.VoiceChannel | None:
    best = None
    best_count = 0
    for vc in guild.voice_channels:
        human_count = sum(1 for m in vc.members if not m.bot)
        if human_count > best_count:
            best = vc
            best_count = human_count
    return best


async def play_scheduled_audio(bot: discord.Client, guild: discord.Guild, audio: dict) -> tuple[bool, str | None]:
    channel = most_populated_voice_channel(guild)
    if channel is None:
        msg = "No voice channel currently has any members."
        logger.info("Audio '%s' in guild %s: %s", audio["name"], guild.id, msg)
        return False, msg

    file_path = audio["file_path"]

    try:
        voice_client = guild.voice_client
        if voice_client and voice_client.is_connected():
            if voice_client.channel.id != channel.id:
                await voice_client.move_to(channel)
        else:
            voice_client = await channel.connect()

        source = discord.FFmpegPCMAudio(file_path)
        done = asyncio.Event()

        def _after(error):
            if error:
                logger.error("Playback error for '%s' in guild %s: %s", audio["name"], guild.id, error)
            bot.loop.call_soon_threadsafe(done.set)

        voice_client.play(source, after=_after)
        await done.wait()
        await voice_client.disconnect()
        return True, None
    except discord.ClientException as e:
        logger.exception("Audio '%s' in guild %s failed", audio["name"], guild.id)
        return False, str(e)
