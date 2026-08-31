# GPBot

A Discord bot that:

1. Posts recurring messages (e.g. "post a video every Monday") in a channel, on a schedule configured via slash commands.
2. Plays an audio file in whichever voice channel currently has the most people, on a schedule configured via slash commands (e.g. "play an mp3 every day at midnight").

Schedules are stored per-server in `data/schedules.json` and survive restarts.

## Requirements

- Python 3.10+
- [FFmpeg](https://ffmpeg.org/download.html) installed and on your `PATH` (required for voice playback)
- A Discord bot application ([discord.com/developers/applications](https://discord.com/developers/applications)) with:
  - **Privileged Gateway Intents**: none required beyond default, but make sure the bot has permission to view channels/send messages/connect+speak in voice where you want it to post/play.
  - Invite it with the `bot` and `applications.commands` scopes, and at least: `Send Messages`, `View Channel`, `Connect`, `Speak`.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env
# edit .env and set DISCORD_TOKEN (and optionally DEV_GUILD_ID for instant command sync while testing)
python bot.py
```

All times you configure are **UTC**, 24-hour `HH:MM` format.

## Running with Docker

```bash
cp .env.example .env
# edit .env and set DISCORD_TOKEN
docker compose up -d --build
```

This builds an image with FFmpeg baked in and mounts `./data` and `./audio_files` as volumes so schedules and audio files survive container recreation. Logs: `docker compose logs -f`.

### Unraid

The included `docker-compose.yml` works with Unraid's **Compose Manager** plugin (Community Applications): create a new stack, point it at this repo (or paste the compose file), put your `DISCORD_TOKEN` in a `.env` file alongside it, and start the stack.

If you'd rather add it as a plain Docker container from the Unraid **Docker** tab instead of Compose:

1. Build the image once (on the Unraid host, from this repo): `docker build -t gpbot .`
2. Add container:
   - Repository: `gpbot`
   - Path mappings: container `/app/data` → host `/mnt/user/appdata/gpbot/data`; container `/app/audio_files` → host `/mnt/user/appdata/gpbot/audio_files`
   - Environment variable: `DISCORD_TOKEN` = your token (and optionally `DEV_GUILD_ID`)

The container needs no exposed ports — it only makes outbound connections to Discord.

## Commands

All commands require the **Manage Server** permission.

### Scheduled posts

- `/schedule-post add name channel message frequency time [day]` — create a schedule. `frequency` is `daily` or `weekly`; `day` is required for `weekly`.
- `/schedule-post list` — show all configured post schedules.
- `/schedule-post remove name` — delete a schedule.
- `/schedule-post run-now name` — fire it immediately, useful for testing.

Example: post a message with a video link in `#announcements` every Monday at 15:00 UTC:

```
/schedule-post add name:weekly-video channel:#announcements message:"New video is up! https://youtu.be/..." frequency:Weekly time:15:00 day:Monday
```

### Scheduled audio

- `/schedule-audio add name file frequency time [day]` — upload an audio file (mp3/wav/ogg/m4a) as a Discord attachment and schedule it. When due, the bot joins whichever voice channel currently has the most non-bot members, plays the file, then leaves.
- `/schedule-audio list` — show all configured audio schedules.
- `/schedule-audio remove name` — delete a schedule (also deletes the stored file).
- `/schedule-audio run-now name` — play it immediately, useful for testing.

Example: play `midnight.mp3` every day at 00:00 UTC:

```
/schedule-audio add name:midnight file:[attach midnight.mp3] frequency:Daily time:00:00
```

Note: Discord attachment uploads are capped by your server's upload limit (typically 25MB/10MB depending on boost level). For larger files, drop the file directly into `audio_files/<guild_id>/` on the host and adjust `data/schedules.json`'s `file_path` accordingly.

## How scheduling works

A background loop checks every 30 seconds for any schedule whose configured time matches the current UTC minute (and day, for weekly schedules) and that hasn't already run today. If the bot is offline at the exact scheduled minute, that occurrence is skipped — it will fire again next time the schedule is due.

## Project layout

```
bot.py                  entry point
cogs/post_schedule.py   /schedule-post slash commands
cogs/audio_schedule.py  /schedule-audio slash commands
cogs/scheduler.py       background loop that fires due schedules
utils/storage.py        JSON persistence
utils/actions.py        shared "send a post" / "play audio" logic
data/schedules.json     persisted schedule data (auto-created)
audio_files/            uploaded audio files (auto-created)
Dockerfile              container image (Python + FFmpeg)
docker-compose.yml      compose stack (for local Docker or Unraid Compose Manager)
```
