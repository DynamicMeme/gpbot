# GPBot

A general-purpose Discord bot for one community server:

- **Scheduling:** recurring posts and voice-channel audio, reminders (`/remindme`), events with RSVP buttons, birthday shout-outs, polls.
- **Community:** self-assign role buttons, a quote book, welcome/goodbye messages with auto-role, voice-time leaderboards, dice/8-ball/trivia.
- **Moderation:** mod log, `/purge`, `/timeout`, word filter.
- **Homelab:** `/status` for the Unraid box (containers, disks, uptime), game server status, and alerts when containers stop or disks fill up.
- **Location:** `/whereisdynamicmeme`, fed by a phone automation over Tailscale (optional — see [Live location](#live-location-whereisdynamicmeme)).

Run `/help` in Discord for a quick list. All data is stored per-server as JSON files in `data/` and survives restarts.

## Requirements

- Python 3.10+
- [FFmpeg](https://ffmpeg.org/download.html) installed and on your `PATH` (required for voice playback)
- A Discord bot application ([discord.com/developers/applications](https://discord.com/developers/applications)) with:
  - **Privileged Gateway Intents** (Developer Portal → your app → **Bot**): turn on **Server Members Intent** and **Message Content Intent**. They're needed for welcome/goodbye messages, auto-role, join/leave logging, the word filter and showing deleted message text in the mod log. If they're off, the bot logs a warning and starts without them; everything else still works.
  - Invite it with the `bot` and `applications.commands` scopes and these permissions: `View Channel`, `Send Messages`, `Embed Links`, `Read Message History`, `Connect`, `Speak`, `Create Public Threads` and `Send Messages in Threads` (eBay alerts), plus `Manage Threads` (closing those threads), `Manage Messages` (purge, word filter), `Manage Roles` (role buttons, auto-role) and `Moderate Members` (timeouts). For role buttons and auto-role, the bot's role must be **above** the roles it hands out.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env
# edit .env and set DISCORD_TOKEN (and optionally DEV_GUILD_ID for instant command sync while testing)
python bot.py
```

Times are in the server's time zone: the container's `TZ` variable by default, or whatever you set with `/settings timezone`. Schedules created before time zone support stay in UTC (shown as `UTC` in `/schedule-post list`).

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
5. (Optional, for `/status` and alerts) see [Homelab status](#homelab-status-and-alerts) for the extra paths/variables.
6. Click **Apply**. Unraid pulls the image and starts the container.
7. Check the container's **Logs** (click its icon → Logs) for `Logged in as <YourBot#1234>`.

**Updating later:** after pushing new code, the image rebuilds automatically on GHCR. On the Docker tab, click the gpbot container's icon → **Force Update** (or install the **Watchtower** Community App to do this automatically on a schedule).

### Unraid — Compose Manager (alternative)

If you'd rather manage it as a compose stack instead: install the **Compose Manager** plugin, create a stack, and either point `docker-compose.yml`'s `build: .` at a local clone of this repo, or replace `build: .` with `image: ghcr.io/dynamicmeme/gpbot:latest` to use the same published image as above.

## Commands

Commands marked **(admin)** are hidden from members who lack the listed permission. Server admins can change who sees what under Server Settings → Integrations → GPBot.

### Settings

- `/settings timezone zone` **(Manage Server)** — time zone for new schedules, reminders, events and birthdays (autocompletes, e.g. `America/New_York`).
- `/settings show` — current settings and whether the privileged intents are on.

### Reminders

- `/remindme when message [private]` — `when` can be relative (`10m`, `in 2h`, `1d 4h`) or absolute (`tomorrow 9am`, `friday 8:30pm`, `tonight`, `12/25 6pm`, `dec 31 11pm`, `2027-01-05 18:00`). With `private:True` it DMs you instead of posting in the channel.
- `/reminders list` / `/reminders cancel` — your pending reminders.

### Events

- `/event create title when [description] [channel] [remind_minutes]` — posts an event card with **Going / Maybe / Can't go** buttons. Click again to clear your RSVP. Everyone who said Going or Maybe gets pinged `remind_minutes` before the start (default 30, `0` = no ping). Buttons close 3 hours after the start.
- `/event list` — upcoming events.
- `/event cancel` — host or anyone with Manage Events.

Times show up in each person's own time zone in Discord.

### Polls

- `/poll question options [hours] [multiple]` — creates a native Discord poll. Separate options with `|` or commas.

### Birthdays

- `/birthday set month day [user]` / `/birthday remove [user]` / `/birthday list` — `user` sets or removes someone else's birthday **(Manage Server)**
- `/birthday message [text] [user]` — a custom shout-out for that birthday. Put `{user}` where the mention should go (otherwise it goes in front); `\n` starts a new line; leave `text` empty to go back to the normal message. Someone else's needs **Manage Server**.
- `/birthday setup channel [hour]` **(Manage Server)** — where and at what hour (server time zone) shout-outs are posted. Feb 29 birthdays are celebrated on Feb 28 in non-leap years.

### Role buttons **(admin: Manage Roles)**

- `/roles create-panel name channel [title] [description]` — posts an empty panel.
- `/roles add panel role [label] [emoji]` — adds a button that toggles the role. Up to 25 per panel.
- `/roles remove panel role`, `/roles delete-panel panel`, `/roles list`

Roles with admin/moderator permissions, managed roles and roles above the bot's highest role are refused.

### Quotes

- Right-click a message → **Apps** → **Save quote** (or long-press on mobile).
- `/quote random [user]`, `/quote get number`, `/quote search text`
- `/quote delete number` — the person quoted, whoever saved it, or anyone with Manage Messages.

### Fun

- `/roll [dice]` (`d20`, `2d6`, `4d6+3`), `/coinflip`, `/8ball question`, `/choose options`
- `/trivia [difficulty]` — multiple-choice question from [Open Trivia DB](https://opentdb.com); everyone in the channel has 20 seconds to answer.

### eBay alerts

- `/ebay watch query [max_price] [min_price] [type] [exclude] [ending_minutes] [private]` — alerts for new listings matching a search (auctions by default, or Buy It Now, or both), plus a heads-up `ending_minutes` before a matching auction ends (default 15, `0` = off) if it's still in your price range. `exclude` skips titles containing any of the listed words. Prices are USD, before shipping.
- `/ebay track link [ending_minutes] [private]` — follow one listing: price changes, ending soon and the final result. Accepts full links, item numbers and the short links the eBay app shares.
- `/ebay list [everyone]`, `/ebay remove alert` — manage alerts. Manage Server can see and remove other people's.

Everyone can use these, up to 10 alerts each. Each alert gets its own thread in the channel where you ran the command, so updates stay together and others can follow along (or alerts come by DM with `private:True`). Removing an alert archives its thread. If the bot can't create threads there, it posts in the channel instead. The bot can't bid. See [eBay setup](#ebay-setup).

### Weekly flyers

Checks store websites (every 6 hours by default) and posts each store's weekly flyer images when they change. Stores: Sloan's, Niagara Produce, Market in the Square, Mighty Taco (Mighty Monday and Saturday deals), Tops, Dash's Market and ALDI.

- `/flyers status` — channel, interval, and each store's last check and last error.
- `/flyers check` — check every enabled store now.
- `/flyers force store` — post a store's current flyer even if it hasn't changed **(Manage Channels)**.
- `/flyers channel [channel] [ping] [no_ping]` — where flyers go and an optional role to ping **(Manage Channels)**.
- `/flyers enable|disable store`, `/flyers interval minutes` (at least 15) **(Manage Channels)**.

A flyer counts as new when its list of images changes. Some stores need a headless browser (Playwright/Chromium, included in the image). Images over 8 MB are recompressed.

### Backups **(admin: Manage Server)**

- `/backup channel [channel]` — post a zip of everything the bot stores (the `data/` folder, plus `audio_files/` when it fits in one upload) there every day at 4:00 AM server time. Leave `channel` empty to turn it off. Use a channel only admins can see.
- `/backup now` — post one right away.

To restore, stop the container, unzip the backup into the bot's folder (so `data/` and `audio_files/` land in place), and start it again.

### Typing watch **(admin: Manage Server)**

- `/typingwatch add user message` — when that person types on and off in a channel and never sends anything, the bot posts `message` there.
- `/typingwatch remove user`, `/typingwatch list`.

It fires while they're typing: on their 3rd (or later) separate burst of typing in a channel, once the bursts span at least a minute, with no message from them in that channel. Sending a message resets it. At most once every 2 hours per person.

### Server archive **(admin: Administrator)**

- `/archive start include_attachments` — export every message in the server, oldest first, to text files on the host. Covers text channels, voice-channel chats, forum posts and threads (active, archived and private). Runs in the background and DMs you when it's done.
- `/archive status`, `/archive cancel` — progress, or stop early (what was collected so far is still written out).
- `/archive download [export] [include_attachments]` **(Manage Server)** — get an export (newest by default) as zip files, visible only to you. Each zip fits the server's upload limit; bigger exports come in parts (`_part1of3.zip`…), with long text files split into `.part1.txt`, `.part2.txt`… Attachments bigger than one upload stay on the server. Past 25 parts, use the folder on the server instead.

Each export is a folder under `archives/` (on Unraid: `/mnt/user/appdata/gpbot/archives`, which is `\\DynamicVault\appdata\gpbot\archives` over SMB):

```
README.txt            server, date, counts, time zone, format notes
all_messages.txt      every message from every channel in time order, labelled with its #channel
channels/<name>.txt   one file per channel or thread
attachments/<name>/   downloaded files (only with include_attachments)
```

Lines look like `[2026-12-29 10:00:05] Nick (@nick99): message`, with replies, embeds, stickers, polls and attachments on indented lines below. Without attachments, file names are still listed. Times use the server time zone. Discord returns 100 messages per request, so a large server takes a while; attachments make it slower and larger. Map `/app/archives` to a host folder or exports are lost when the container is recreated.

### Voice time

- `/voicetime me [user]`, `/voicetime leaderboard [period]` — time spent in voice channels (AFK channel and bots excluded). Tracking starts when this version is deployed.

### Welcome messages **(admin: Manage Server)**

- `/welcome set-welcome channel [message]`, `/welcome set-goodbye channel [message]` — placeholders: `{user}` (mention), `{name}`, `{server}`, `{count}`.
- `/welcome autorole [role]` — give new members a role (leave empty to turn off).
- `/welcome disable which`, `/welcome test`

Needs the Server Members intent.

### Moderation

- `/modlog set channel` / `/modlog disable` **(Manage Server)** — logs deleted and edited messages, bulk deletes, joins and leaves, bans/unbans and timeouts. Keep the channel private to moderators.
- `/purge amount [user]` **(Manage Messages)** — delete up to 100 recent messages, optionally only from one person.
- `/timeout member duration [reason]` / `/untimeout member` **(Moderate Members)** — `duration` like `10m`, `2h`, `1d` (max 28 days).
- `/filter add|remove|list` **(Manage Messages)** — whole-word, case-insensitive filter. Matching messages are deleted (moderators are exempt) and logged to the mod log. Needs the Message Content intent.

### Homelab **(admin: Manage Server)**

- `/status` — host uptime, load and memory, disk usage, Docker containers (🟠 = unhealthy) and game servers.
- `/servers` — game server status (available to everyone).
- `/gameserver add name type host port [alert]` — `type` is Minecraft (Java), Steam/Source query (Valheim, CS2, Rust, ARK, 7 Days to Die… use the **query** port) or a plain TCP port check. `/gameserver remove`, `/gameserver list`.
- `/alerts set-channel channel [disk_threshold]` — posts when a running container stops or becomes unhealthy, comes back up, a disk goes over the threshold (default 90%), or a game server with `alert:True` goes offline/online. Something has to be down for about 2 minutes before it alerts, so quick restarts don't spam. `/alerts ignore|unignore container`, `/alerts disable`.

See [Homelab status](#homelab-status-and-alerts) for setup.

### Scheduled posts **(admin: Manage Server)**

- `/schedule-post add name channel message frequency time [day]` — create a schedule. `frequency` is `daily` or `weekly`; `day` is required for `weekly`.
- `/schedule-post list` — show all configured post schedules.
- `/schedule-post edit name [new_name] [channel] [message] [frequency] [time] [day]` — change any part of a schedule; options you leave empty stay as they are.
- `/schedule-post edit-message name` — edit the post's text in a pop-up box filled in with the current text (use this for line breaks).
- `/schedule-post remove name` — delete a schedule.
- `/schedule-post run-now name` — fire it immediately, useful for testing.

Example: post a message with a video link in `#announcements` every Monday at 15:00 UTC:

```
/schedule-post add name:weekly-video channel:#announcements message:"New video is up! https://youtu.be/..." frequency:Weekly time:15:00 day:Monday
```

### Scheduled audio **(admin: Manage Server)**

- `/schedule-audio add name file frequency time [day]` — upload an audio file (mp3/wav/ogg/m4a) as a Discord attachment and schedule it. When due, the bot joins whichever voice channel currently has the most non-bot members, plays the file, then leaves.
- `/schedule-audio list` — show all configured audio schedules.
- `/schedule-audio edit name [new_name] [file] [frequency] [time] [day]` — change any part of a schedule, including uploading a replacement audio file; options you leave empty stay as they are.
- `/schedule-audio remove name` — delete a schedule (also deletes the stored file).
- `/schedule-audio run-now name` — play it immediately, useful for testing.

Example: play `midnight.mp3` every day at midnight:

```
/schedule-audio add name:midnight file:[attach midnight.mp3] frequency:Daily time:00:00
```

Note: Discord attachment uploads are capped by your server's upload limit (typically 25MB/10MB depending on boost level). For larger files, drop the file directly into `audio_files/<guild_id>/` on the host and adjust `data/schedules.json`'s `file_path` accordingly.

### Location

- `/whereisdynamicmeme` — anyone in the server can run this; posts your phone's last reported location publicly. See [Live location](#live-location-whereisdynamicmeme) for setup — no permission restriction, unlike the scheduling commands above.

## Homelab status and alerts

`/status` and alerts read Docker and disk information from the host. Both are optional; anything not configured is just left out.

**Docker containers.** Pick one:

- **Simplest:** add a path mapping `/var/run/docker.sock` → `/var/run/docker.sock`. ⚠️ Access to the Docker socket is equivalent to root on the Unraid host, so a bug or compromised token in the bot could take over the server. The bot only makes read-only requests, but the socket itself doesn't enforce that.
- **Safer (recommended):** run [`tecnativa/docker-socket-proxy`](https://github.com/Tecnativa/docker-socket-proxy) with `CONTAINERS=1` (everything else stays off, so only read-only container listing is allowed), put it on the same Docker network as the bot, and set the bot's variable `DOCKER_HOST=tcp://docker-socket-proxy:2375`.

**Disks.** Map each host folder you want to watch into the container read-only, then list them in `STATUS_DISKS` as `Label=/container/path` pairs. For Unraid:

- Path `/mnt/user` → `/host/user` (read-only)
- Path `/mnt/cache` → `/host/cache` (read-only)
- Variable `STATUS_DISKS=Array=/host/user,Cache=/host/cache`

Uptime, load and memory come from `/proc` and need no setup.

**Game servers on `br0`.** Containers on a custom network such as `br0` (AMP, for example) can't be reached from a `bridge` container by default. If a server shows as offline but works from outside, turn on Settings → Docker → **Host access to custom networks** (Docker must be stopped to change it), or point the check at a public address.

## eBay setup

1. Register at [developer.ebay.com](https://developer.ebay.com) and create a **Production** keyset at [developer.ebay.com/my/keys](https://developer.ebay.com/my/keys). If it's disabled, apply for the Marketplace Account Deletion exemption (the bot stores no eBay user data).
2. Set `EBAY_CLIENT_ID` (App ID) and `EBAY_CLIENT_SECRET` (Cert ID) on the bot's container.

New listings are checked every 10 minutes. eBay allows 5,000 lookups a day, so with roughly 30 or more watches the bot automatically checks less often to stay under that. Tracked listings are checked hourly, every 15 minutes on the last day and every 5 minutes in the last hour.

## Live location (/whereisdynamicmeme)

`/whereisdynamicmeme` posts your phone's last reported location publicly in the channel (human-readable place name, how long ago it was reported, and a Google Maps link). It does **not** actively fetch your location on demand — it reports the most recent update your phone has pushed to the bot. This is entirely optional: if you never set it up, the command just replies "No location has been reported yet."

**How it works:** the bot runs a small HTTP endpoint (`POST /location`, port 8787) that only accepts requests with the right password. Your phone runs [OwnTracks](https://owntracks.org), a free, open-source location app that posts its position there whenever you move. The phone reaches the endpoint over your private [Tailscale](https://tailscale.com) network, so it's never exposed to the internet.

⚠️ This broadcasts your real-time-ish location publicly in a Discord channel. Anyone who can see that channel can see roughly where you are. Reconsider the visibility/permissions of the command if that's more exposure than you want.

### 1. Server side (Unraid)

1. Make sure the **Tailscale plugin** is logged in (Settings → Tailscale) and note the server's Tailscale IP (`100.x.y.z`) or MagicDNS name.
2. On the GPBOT container, set the `LOCATION_SHARED_SECRET` variable to a long random value (e.g. `openssl rand -hex 32`) and add a **Port** mapping: container port `8787` → host port `8787` (TCP). This also makes the port reachable on your LAN, where it's protected by the same password; don't forward it on your router.
3. Apply, then check the container logs for `Location ingest server listening on :8787`.

(The `docker-compose.yml` in this repo shows an alternative that gives the bot its own Tailscale node via a sidecar container instead.)

### 2. Phone side (OwnTracks on Android)

1. Install [Tailscale](https://play.google.com/store/apps/details?id=com.tailscale.ipn) and log into the same tailnet. In Android's VPN settings, turn on **Always-on VPN** for Tailscale so it reconnects by itself.
2. Install [OwnTracks](https://play.google.com/store/apps/details?id=org.owntracks.android) and open **Preferences → Connection**:
   - **Mode:** HTTP
   - **Host / URL:** `http://<server Tailscale IP>:8787/location`
   - **Identification:** Username anything (e.g. `dynamicmeme`), **Password** = your `LOCATION_SHARED_SECRET`, Device ID and Tracker ID anything.
3. Grant location permission **Allow all the time**, and set OwnTracks to **unrestricted** battery usage (Settings → Apps → OwnTracks → Battery) so Android doesn't stop it in the background.
4. Pick a monitoring mode with the button at the top of the map. **Significant changes** is the battery-friendly default; **Move** reports more often.
5. Tap the upload button on the map to send a location right away, then run `/whereisdynamicmeme`.

The bot also still accepts `Authorization: Bearer <secret>` with a JSON body of `{"lat": ..., "lon": ..., "accuracy": ...}`, for any other app or script.

### 3. Arrival and departure posts (optional)

Choose places and the bot posts "📍 DynamicMeme arrived at **Work**" / "👋 DynamicMeme left **Work**" as location updates come in. All `/places` commands need **Manage Server**, and their replies are only visible to you; posts show just the place's name.

- `/places add name [address] [radius] [notify]` — with no `address`, uses the last reported location (go there, send a location from OwnTracks, then add it). `address` can also be a place name or `lat, lon`. `radius` defaults to 150 m; `notify` picks arrivals, departures or both. Using an existing name updates that place.
- `/places channel [channel]` — where posts go (empty turns them off). `/places list`, `/places remove name`.

Leaving only counts once a fix is clearly outside the radius (an extra 50 m or a quarter of the radius, allowing for GPS accuracy), it takes two fixes in a row outside to count as leaving, and very rough fixes are ignored, so GPS drift at the edge of a place stays quiet. Posts can only be as quick as OwnTracks' updates: in **Significant changes** mode that's usually within a few minutes of moving; **Move** mode is faster but uses more battery. Set `LOCATION_PERSON_NAME` to change the name used in posts.

## How scheduling works

When you edit a schedule's `time`, it's read in the server's current time zone, so editing the time of an old UTC schedule also moves it to the server time zone. Changing the time, frequency or day lets it fire at the new time even if it already ran earlier that day.

A background loop checks every 30 seconds for any schedule whose configured time matches the current minute in that schedule's time zone (and day, for weekly schedules) and that hasn't already run today. If the bot is offline at the exact scheduled minute, that occurrence is skipped — it will fire again next time the schedule is due.

Reminders, events and birthdays work differently: they're stored with an exact date and time, so if the bot was down, they're delivered as soon as it comes back (event reminder pings are skipped if the event has already started).

## Project layout

```
bot.py                  entry point (falls back to non-privileged intents if Discord refuses them)
cogs/post_schedule.py   /schedule-post slash commands
cogs/audio_schedule.py  /schedule-audio slash commands
cogs/scheduler.py       background loop that fires due schedules
cogs/location.py        location ingest HTTP endpoint + /whereisdynamicmeme
cogs/settings.py        /settings (time zone)
cogs/help.py            /help
cogs/reminders.py       /remindme, /reminders
cogs/events.py          /event with RSVP buttons
cogs/polls.py           /poll
cogs/birthdays.py       /birthday
cogs/roles.py           /roles self-assign button panels
cogs/quotes.py          "Save quote" context menu, /quote
cogs/fun.py             /roll /coinflip /8ball /choose /trivia
cogs/welcome.py         /welcome messages + auto-role
cogs/voicetime.py       voice time tracking, /voicetime
cogs/modlog.py          /modlog and the event listeners that feed it
cogs/moderation.py      /purge /timeout /untimeout /filter
cogs/homelab.py         /status /servers /gameserver /alerts
cogs/ebay.py            /ebay watches, tracked listings and the loop that checks them
utils/ebay.py           eBay Browse API client
cogs/places.py          /places arrival and departure posts
cogs/flyers.py          /flyers weekly store flyers
cogs/backup.py          /backup daily zip backups
cogs/typingwatch.py     /typingwatch typing callouts
cogs/archive.py         /archive server history export
flyers/                 one scraper per store
utils/storage.py        JSON persistence for schedules and location
utils/db.py             JSON persistence for everything else (one file per feature)
utils/guild_settings.py per-server settings
utils/timeutil.py       parsing "tomorrow 9am"-style times
utils/gameserver.py     Minecraft / Source (A2S) / TCP status checks
utils/hoststats.py      Docker, disk and /proc stats
utils/actions.py        shared "send a post" / "play audio" logic
utils/geocoding.py      reverse geocoding via OpenStreetMap Nominatim
tests/                  pytest tests (python -m pytest tests)
data/                   all persisted data (auto-created, git-ignored)
archives/               /archive exports (git-ignored)
audio_files/            uploaded audio files (auto-created)
Dockerfile              container image (Python, FFmpeg, Chromium for flyer scrapers)
docker-compose.yml      compose stack, includes Tailscale sidecar (for local Docker or Unraid Compose Manager)
```
