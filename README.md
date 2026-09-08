# GPBot

A Discord bot that:

1. Posts recurring messages (e.g. "post a video every Monday") in a channel, on a schedule configured via slash commands.
2. Plays an audio file in whichever voice channel currently has the most people, on a schedule configured via slash commands (e.g. "play an mp3 every day at midnight").
3. Reports your phone's last known location via `/whereisdynamicmeme`, fed by a phone-side automation (Tasker/MacroDroid) over Tailscale. Optional — see [Live location](#live-location-whereisdynamicmeme) below.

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

### Location

- `/whereisdynamicmeme` — anyone in the server can run this; posts your phone's last reported location publicly. See [Live location](#live-location-whereisdynamicmeme) for setup — no permission restriction, unlike the scheduling commands above.

## Live location (/whereisdynamicmeme)

`/whereisdynamicmeme` posts your phone's last reported location publicly in the channel (human-readable place name, how long ago it was reported, and a Google Maps link). It does **not** actively fetch your location on demand — it reports the most recent update your phone has pushed to the bot. This is entirely optional: if you never set it up, the command just replies "No location has been reported yet."

**How it works:** the bot runs a small HTTP endpoint (`POST /location`) that only accepts a request if it includes the right `Authorization: Bearer <secret>` header. Your phone runs a periodic automation that grabs its GPS coordinates and POSTs them to that endpoint. The endpoint is only reachable over a private [Tailscale](https://tailscale.com) network (a free VPN mesh) between your phone and the Unraid box — it is never exposed to the LAN or the public internet.

⚠️ This broadcasts your real-time-ish location publicly in a Discord channel. Anyone who can see that channel can see roughly where you are. Reconsider the visibility/permissions of the command if that's more exposure than you want.

### 1. Set up the Tailscale sidecar

The `docker-compose.yml` in this repo already includes a `ts-gpbot` Tailscale sidecar container, wired up via the [official sidecar pattern](https://tailscale.com/blog/docker-tailscale-guide) (`network_mode: service:ts-gpbot`) — the bot container shares the sidecar's network namespace, so it gets a private tailnet IP with zero ports published anywhere else.

1. Generate an auth key at [login.tailscale.com/admin/settings/keys](https://login.tailscale.com/admin/settings/keys) — **uncheck "Ephemeral"** since this node should persist.
2. Put it in `.env` as `TS_AUTHKEY=tskey-...` and set `LOCATION_SHARED_SECRET` to a long random value (e.g. `openssl rand -hex 32`).
3. `docker compose up -d --build` (or `docker compose up -d --pull always` if using the published GHCR image).
4. In the [Tailscale admin console](https://login.tailscale.com/admin/machines), confirm a new machine named `gpbot` shows up. Note its tailnet IP (`100.x.y.z`) or MagicDNS name (`gpbot.<your-tailnet>.ts.net`).
5. Install the [Tailscale Android app](https://play.google.com/store/apps/details?id=com.tailscale.ipn) on your phone and log into the same tailnet.

**Using the Add Container tab instead of Compose?** Add the sidecar as its own container first (Repository `tailscale/tailscale:latest`, Extra Parameters: `--cap-add=NET_ADMIN --cap-add=NET_RAW --device=/dev/net/tun -e TS_AUTHKEY=<your key> -e TS_STATE_DIR=/var/lib/tailscale -v /mnt/user/appdata/gpbot/tailscale-state:/var/lib/tailscale --hostname=gpbot`), then when adding the `gpbot` container itself, set **Network Type** to `Container: ts-gpbot` instead of `bridge`, and add `LOCATION_SHARED_SECRET` as a variable.

### 2. Set up the phone-side automation

You need an Android automation app that can read GPS location and make an HTTP POST — no custom app to build or install from source. **[Tasker](https://play.google.com/store/apps/details?id=net.dinglisch.android.taskerm)** (~$3.49, one-time) is the most reliable, well-documented option; **[MacroDroid](https://play.google.com/store/apps/details?id=com.arlosoft.macrodroid)** works too and has a usable free tier.

In Tasker:

1. **Profile**: new **Time** profile, repeating every 15–30 minutes (whatever balances freshness vs. battery for you).
2. **Task**, three actions in order:
   1. `Get Location` (source: GPS, timeout ~15–20s) — populates `%LOC` (as `"lat,lon"`) and `%LOCACC` (accuracy in meters).
   2. `Variable Split` on `%LOC` with separator `,` — produces `%LOC1` (lat) and `%LOC2` (lon).
   3. `HTTP Request` — method `POST`, URL `http://gpbot.<your-tailnet>.ts.net:8787/location` (or the tailnet IP), headers `Authorization: Bearer <your LOCATION_SHARED_SECRET>` and `Content-Type: application/json`, body:
      ```json
      {"lat": %LOC1, "lon": %LOC2, "accuracy": %LOCACC}
      ```
3. Grant Tasker location permission (Android will ask; choose "Allow all the time" so it still fires with the app closed), and exempt it from battery optimization so the periodic profile isn't killed in the background.

Once it's running, `/whereisdynamicmeme` in Discord will start returning real results after the first successful ping.

## How scheduling works

A background loop checks every 30 seconds for any schedule whose configured time matches the current UTC minute (and day, for weekly schedules) and that hasn't already run today. If the bot is offline at the exact scheduled minute, that occurrence is skipped — it will fire again next time the schedule is due.

## Project layout

```
bot.py                  entry point
cogs/post_schedule.py   /schedule-post slash commands
cogs/audio_schedule.py  /schedule-audio slash commands
cogs/scheduler.py       background loop that fires due schedules
cogs/location.py        location ingest HTTP endpoint + /whereisdynamicmeme
utils/storage.py        JSON persistence
utils/actions.py        shared "send a post" / "play audio" logic
utils/geocoding.py      reverse geocoding via OpenStreetMap Nominatim
data/schedules.json     persisted schedule data (auto-created)
data/location.json      last reported location (auto-created)
audio_files/            uploaded audio files (auto-created)
Dockerfile              container image (Python + FFmpeg)
docker-compose.yml      compose stack, includes Tailscale sidecar (for local Docker or Unraid Compose Manager)
```
