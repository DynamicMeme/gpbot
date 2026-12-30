"""Loads every cog into a bot (without connecting to Discord) and validates the command tree."""
import asyncio

import discord

import bot as botmod


def test_all_cogs_load_and_commands_serialize():
    async def run():
        b = botmod.GPBot(botmod.build_intents(True))

        async def no_sync(*a, **k):
            return []
        b.tree.sync = no_sync
        b.loop = asyncio.get_running_loop()  # discord.py normally sets this in login()
        await b.setup_hook()

        names = set()
        for cmd in b.tree.get_commands():
            payload = cmd.to_dict(b.tree)
            assert payload["name"] not in names, payload["name"]
            names.add(payload["name"])
        for ext in list(b.extensions):
            await b.unload_extension(ext)
        return names

    names = asyncio.run(run())
    for expected in ["remindme", "reminders", "event", "poll", "birthday", "roles", "quote", "Save quote",
                     "roll", "trivia", "welcome", "voicetime", "modlog", "purge", "timeout", "filter",
                     "status", "servers", "gameserver", "alerts", "settings", "help", "ebay", "places", "flyers", "backup", "typingwatch", "archive",
                     "schedule-post", "schedule-audio", "whereisdynamicmeme"]:
        assert expected in names, expected
    assert len(names) <= 100
