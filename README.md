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

### Unraid — Add Container tab

Every push to `main` runs a [GitHub Action](.github/workflows/docker-publish.yml) that builds this image and publishes it to GitHub Container Registry at `ghcr.io/dynamicmeme/gpbot:latest`. The Unraid **Docker → Add Container** UI pulls that image directly — no build step needed on the Unraid box.

**One-time setup after the first push:** on GitHub, go to the repo → **Packages** (right sidebar) → the `gpbot` package → **Package settings** → change visibility to **Public**. Without this, Unraid can't pull it anonymously.

Then in Unraid:

1. **Docker** tab → **Add Container**.
2. Fill in:
   - **Name**: `gpbot`
   - **Repository**: `ghcr.io/dynamicmeme/gpbot:latest`
   - **Network Type**: `bridge` (no ports need to be exposed — the bot only makes outbound connections to Discord)
3. **Add Path** (click twice, once per mapping):
   - Container Path `/app/data` → Host Path `/mnt/user/appdata/gpbot/data`
   - Container Path `/app/audio_files` → Host Path `/mnt/user/appdata/gpbot/audio_files`
4. **Add Variable**:
   - Key `DISCORD_TOKEN` → Value: your bot token
   - (optional) Key `DEV_GUILD_ID` → Value: your test server's ID, for instant slash-command sync
5. Click **Apply**. Unraid pulls the image and starts the container.
6. Check the container's **Logs** (click its icon → Logs) for `Logged in as <YourBot#1234>`.

**Updating later:** after pushing new code, the image rebuilds automatically on GHCR. On the Docker tab, click the gpbot container's icon → **Force Update** (or install the **Watchtower** Community App to do this automatically on a schedule).

### Unraid — Compose Manager (alternative)

If you'd rather manage it as a compose stack instead: install the **Compose Manager** plugin, create a stack, and either point `docker-compose.yml`'s `build: .` at a local clone of this repo, or replace `build: .` with `image: ghcr.io/dynamicmeme/gpbot:latest` to use the same published image as above.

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
