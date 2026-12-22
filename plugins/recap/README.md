# Recap

A Familienhub plugin that builds a **monthly recap per person**, in the style of a music service's year in review: a tap-through story with big numbers, posters, photos, a calendar of your best viewing day, and a short soundtrack that crossfades from slide to slide.

Per person means: the admin enters only the addresses of the services (and one Jellyfin server key). Everybody connects **their own** accounts under *More → Settings → My connections*, and only ever sees their own recap.

**Requires a Familienhub with personal plugin settings and plugin pages** (1.1.0 or newer). Older hubs refuse the manifest.

## What a recap contains

| Source | What it reads | Needs |
|---|---|---|
| Jellyfin | Series, episodes, films, longest viewing day, night-owl moment, finished series | [Playback Reporting](https://github.com/jellyfin/jellyfin-plugin-playbackreporting) plugin, a server API key, your Jellyfin user name |
| ListenBrainz | Plays, minutes, top artists and tracks, new artists, cover art | your ListenBrainz user name (token optional) |
| Audiobookshelf | Listening time, top books, finished books | your API token |
| Podcasts | AntennaPod listening through Nextcloud GPodder Sync | Nextcloud address, user name and app password |
| Immich | Photos and videos, busiest day, places, a few highlight pictures, trips | your API key |
| Games (ES-DE device files) | Play time per game and device, plus **achievements of Anker Launcher games and PS4 trophies of the Bloodborne port**, read from `_achievements` in the same device files (see below) | the device names in *Game devices (ES-DE)*; names, descriptions and icons need your Steam Web API key |
| PlayStation (PS4/PS5) | Play time per game (daily snapshots, shown as PS5 / PS4 in the games) and trophies earned in the month, platinum = completed game (see below) | your NPSSO key |
| Navidrome | The soundtrack: ten short clips of your favourite tracks | your user name and password |

A source whose server address is empty, or for which a person entered nothing, is skipped. A source that fails while building is skipped, too, and only noted in the snapshot (`errors`); the rest of the recap is still built. Slides appear only for sources that delivered data. There is no language model: the texts are text blocks, every statement comes straight from the data. The story texts are German; translating them is a follow-up.

The look follows a design engine with a **memory**: palette, background shape, type style, layout variant and text of every slide are chosen per person and month, and exclude what the person's previous months used, so no month looks like the last one. Special slides appear when something special happened (new record, finished series, new artists, a trip, a 7-day streak).

## Interim state of the running month (1.8.0)

`POST /api/plugins/recap/build?month=<running month>&preview=true` (the month is optional) builds the running month **up to the end of today** as an interim state. It is stored apart from the real month (`<user>/2026-11-preview.json`, `<user>/2026-11-preview/`), the title slide says "Zwischenstand bis 6. November", and it is rebuilt on every call (its design is kept). It is never announced (no push), is not part of the design memory, comparisons or records, and does not block the real build: when the finished month is built later, the interim state is removed. Without `preview` the old rule stands: only finished months can be built. `GET .../months` lists it under `previews` (with `label`, `until`, `route`), the archive page shows it as a dashed card on top, and it opens like any month (`/plugin-page/recap/recaps?path=2026-11-preview/`).

## Achievements from PC and PS4 games (1.8.0)

The device-file script `esde-romm-sync` (Steam Deck / PC) collects achievements and writes them to the person's own device file under `_achievements`:

```json
{"_achievements": {"anker:1773": {"title": "Cult of the Lamb", "steam_app_id": "1313140", "source": "anker",
   "unlocked": [{"id": "DEAL_WITH_THE_DEVIL", "time": 1793999522}]},
  "ps4:3972": {"title": "Bloodborne", "source": "ps4", "unlocked": [{"id": "000", "name": "Hunter of Hunters", "time": 1794000000}]}}}
```

The plugin reads this block from the devices in *Game devices (ES-DE)* (like play time) and counts only unlocks whose time lies in the period (month, interim state or year). With a Steam Web API key and a known `steam_app_id` it asks `ISteamUserStats/GetSchemaForGame` for the German name, description and icon; without a key or a match the raw name from the file is shown. They appear on the existing "Achievements" slide (and the annual one) together with RetroAchievements: RetroAchievements keeps its points, the PC part is named separately ("Dazu 3 Erfolge in 2 Spielen am PC"), games show their platform ("PC") and tiles without points show the platform instead of points. All of these games run on the PC (Anker Launcher, the Bloodborne PC port), so the PS4 trophies are labelled "PC" too. The block is optional; devices without it just add nothing.

## PlayStation play time and trophies (1.9.0)

Optional, per person: *PlayStation (NPSSO key)* under *My connections*. To get the key, sign in at playstation.com in a browser, then open `https://ca.account.sony.com/api/v1/ssocookie` and copy the 64-character value after `npsso`. The key expires after about two months; then *Test connection* says "PlayStation: Anmeldung abgelaufen – neuen NPSSO-Schlüssel eintragen" and the new key has to be entered (the scheduler logs this once a day, without the key). Empty = no PlayStation.

- **Play time.** The plugin signs in like the PlayStation app (NPSSO key → one-time code → short-lived access token, kept in memory only) and reads the PS4/PS5 game list (`gamelist/v2`, paginated). Like ES-DE and Steam the list only knows cumulative play time, so it gets a daily snapshot `psn/<date>.json` (taken by the scheduled job or a build on demand, one login and a few requests per day). A month is the end state minus the latest snapshot on or before its first day; a title missing from that snapshot counts from zero unless it was first played before the month. Without such a snapshot (the first month) only titles *first played* in the month and not touched after it count, with their whole play time: the list has no "last two weeks" figure, so older lifetime totals are never used. PlayStation titles join the games ranking as **PS5** or **PS4** with the cover from Sony's CDN. They always stay their own entries, even if the same game also appears from ES-DE or Steam.
- **Trophies.** The trophy titles that changed in the period are read (newest first, at most 30 per build, sequential requests with a small pause); the trophies earned in the period are counted. They are added to the **Achievements** slides next to RetroAchievements: RetroAchievements keeps its points, the PlayStation part is named separately ("Dazu 12 Trophäen (1 Platin) in 3 Spielen auf der PlayStation"), tiles show the platform instead of points, and the rarest trophies (by Sony's earn rate) get the badge pictures. A **platinum trophy earned in the period counts as a completed game** and appears on the "Geschafft" slide as "platiniert".
- A failing PlayStation request only leaves PlayStation out (recorded as `psn` / `psn_trophies` in `errors`). The unofficial API can change without notice. The key and tokens are never logged, stored in snapshots or shown in an error.

## Annual recap (Jahresrückblick)

On **1 January** the scheduler also builds, once per person, the recap of the year that just ended (it waits for December's monthly recap so the year can use its figures; same rules as the months: one build at a time, retries after 6 hours, at most 3 times, one push "Dein Jahresrückblick 2026 ist da"). It is built on demand with `POST /api/plugins/recap/build?year=2025` (finished years only, `force=true`/`redesign=true` as for months) and stored next to the months (`<user>/2026.json`, `<user>/2026/`). The archive lists "Jahresrückblick 2026" above the months, `GET .../months` has a `years` list, `GET .../markdown/2026` returns the Obsidian note.

The collectors run over the whole year (1 Jan to 31 Dec in the hub's timezone). The slides, in order (each is skipped without data): intro "Dein Jahr 2026", total hours (media + games), the year curve (hours per month, strongest and quietest month), top 5 per area (series, films, artists, songs, audiobooks, podcasts, games), records (longest couch day, longest gaming marathon, most-listened week), discoveries (artists heard for the first time, series new in the top lists compared with earlier snapshots), photos (one per month, trip), RetroAchievements (count, points, hardest achievement, awards), month ranking (which month had which focus) and the outro as a year receipt. Hours per month come from the monthly snapshots where they exist, else from the year's own daily data (video, music, audiobooks, podcasts; games only from snapshots).

**Game time is approximate before the snapshots began.** ES-DE and Steam only know cumulative play time, so a year is a difference of daily snapshots (`games/`, `steam/`). Snapshots exist only from early November 2026: a snapshot from before the year gives exact numbers; otherwise the growth since the first snapshot of the year is exact, and an app or game last played in the year *before* that snapshot adds the play time the snapshot already held (an upper bound; for Steam this is `playtime_forever`). Such a year has `games.approx: true` and the story says "Spielzeit vor November geschätzt". The first-time series are only named when earlier snapshots exist; artists come from ListenBrainz's all-time statistics.

The year has its own festive palettes (`silvester`, `konfetti`, `goldregen`), slide types, layout variants and headline texts (`year.py`, kept apart so no monthly design changes) and its own design memory: it avoids what the previous year used. The design preview (admins) has a "Rückblick: Monat / Jahr" toggle.

## Covers

Every item the story shows (series, films, top tracks, top artists, books, podcasts) gets a picture, found through a fallback chain that stops at the first hit. Nothing here can fail a build: a step that errors or finds nothing just hands over to the next one.

| Item | Chain |
|---|---|
| Series, films | Jellyfin item image, then a Jellyfin library search by name (type, recursive, with the year if known), then Jellyfin's **remote search** (`POST /Items/RemoteSearch/Series` or `/Movie`, normally TMDb; the picture is downloaded from the image host, the Jellyfin key is never sent there). Needed because Maintainerr deletes watched media, so the item id from the play history may no longer exist. |
| Top tracks | Cover Art Archive (release from ListenBrainz), then the matching Navidrome song (`search3`, title and artist, `getCoverArt`). |
| Top artists | Navidrome artist (`search3`, `getArtistInfo2` image), then the cover of the artist's most played album or song in Navidrome, then the Cover Art Archive release of the month. |
| Books | Audiobookshelf cover of every listed book. |
| Podcasts | `itunes:image` or `image/url` of every listed feed (the channel head of very large feeds is read without parsing the whole XML). |

Limits: lookups run four at a time, one lookup (with all its steps) gets 40 seconds, all lookups of a build together 3 minutes and at most 80 lookups; whatever is over a limit gets the placeholder. Downloads accept only http(s) addresses, real images (checked by content, and `image/*` if the server names a type) and at most 5 MB. The Navidrome steps need the Navidrome connection of the person; without it they are skipped.

When nothing is found the story draws a **placeholder tile**: the initials of the item on a gradient made from the slide's own accent colours, pure CSS, no external resources. It never shows an empty grey box. Lists (series, books, podcasts, top artists) show small round thumbnails next to the entries. Palettes and layout variants do not depend on whether covers were found.

## Settings

Admin (server-wide), all optional:

| Setting | Meaning |
|---|---|
| `RECAP_JELLYFIN_URL` | Address of Jellyfin as the hub reaches it. |
| `RECAP_JELLYFIN_TOKEN` | Jellyfin **server** API key (Dashboard → API keys). Playback Reporting needs it. Secret. |
| `RECAP_ABS_URL` | Address of Audiobookshelf. |
| `RECAP_IMMICH_URL` | Address of Immich (a trailing `/api` is removed). |
| `RECAP_NAVIDROME_URL` | Address of Navidrome. |
| `RECAP_NEXTCLOUD_URL` | Address of Nextcloud (with the GPodder Sync app). |

Personal (*More → Settings → My connections*), all optional; the form has a *Test connection* button that checks each filled source and answers with one short line per source:

| Setting | Meaning |
|---|---|
| `RECAP_JELLYFIN_USER` | Your Jellyfin user name. Only plays of this user are used (the plugin looks up the user id by name). |
| `RECAP_LISTENBRAINZ_USER`, `RECAP_LISTENBRAINZ_TOKEN` | Your ListenBrainz account; the token is optional and a secret. |
| `RECAP_ABS_TOKEN` | Your Audiobookshelf API token. Secret. |
| `RECAP_IMMICH_KEY` | Your Immich API key. Secret. |
| `RECAP_NAVIDROME_USER`, `RECAP_NAVIDROME_PASSWORD` | Your Navidrome login (used with Subsonic token authentication, the password is never sent). Secret. |
| `RECAP_NEXTCLOUD_USER`, `RECAP_NEXTCLOUD_APP_PASSWORD` | Your Nextcloud user name and an **app password**. Secret. |
| `RECAP_RA_USERNAME`, `RECAP_RA_API_KEY` | Your RetroAchievements user name and Web API key (retroachievements.org → Settings → Keys). The key is a secret. Empty (either one) = no achievements slide. |
| `RECAP_PSN_NPSSO` | Your PlayStation NPSSO key (see above). A secret; expires after about two months. Empty = no PlayStation. |
| `RECAP_STEAM_ID`, `RECAP_STEAM_API_KEY` | Your SteamID64 (17 digits) and a Steam Web API key (steamcommunity.com/dev/apikey). The key is a secret. The profile's game details must be public. Empty (either one) = no Steam. |

RetroAchievements: the achievements you earned in the month (`API_GetAchievementsEarnedBetween`, month boundaries in the hub's timezone) become an *Achievements* slide right after the games: count, points, the rarest achievements as a badge grid and the games with the most achievements. Games mastered or beaten in the month (`API_GetUserAwards`) get a slide of their own. Badges and icons are downloaded at build time like all other pictures (placeholder tiles when one fails). A failing RA request only leaves the slide out. The key is sent as the API requires (query parameter), is never logged and never stored in the recap.

Steam: the library's play time (`IPlayerService/GetOwnedGames`, all devices) is cumulative like ES-DE's, so it gets its own daily snapshot (`steam/<date>.json` next to `games/`, one request per day taken by the scheduled job or a build on demand; per app: name, total, Steam Deck / Linux / Windows minutes, last played, last two weeks). A month is the total at its end minus the latest snapshot on or before its first day; an app missing from that snapshot counts from zero. Without such a snapshot (the first month) only apps last played within the month count, and only with their two-week play time and only if that two-week window lies wholly inside the month; older lifetime totals are never used. Zero, negative and more-than-the-month deltas are dropped. Steam apps join the games ranking as system *Steam* with the portrait from Steam's CDN (header picture, store search, then the placeholder as fallbacks). A Steam/PC title that ES-DE also reports (system `steam` or `windows`, same title ignoring case, punctuation, an edition suffix and a leading article) is not added twice: the larger of the two play times is kept, with ES-DE's launch count. A failing Steam request only leaves Steam out (an empty answer, e.g. a private profile, is treated as a failure and never stored). The key is sent as the API requires (query parameter), is never logged and never stored in the recap or the snapshots.

The plugin is active without any setting. A person with no source connected simply gets no recap.

## When recaps are built

The plugin runs a scheduled job every 60 minutes. A run looks at the active people in order and, for the **first** person who has at least one source and no snapshot for the previous month, starts the build in a **background task** and returns at once (the hub gives a scheduled job 120 seconds, a build downloads posters, photos and about ten audio clips and may take minutes). So:

- one person per run, one build at a time; the same month is never built twice in parallel;
- a person's month counts as built when its snapshot exists, so later runs skip it;
- a build that fails completely (nothing collected, a source failed) is tried again after 6 hours, at most 3 times;
- a month in which nothing was played, listened to or photographed gets an empty snapshot and no story;
- when the story is done the person gets **one** push ("Dein Oktober-Rückblick ist da") that opens the recap. The snapshot remembers it was sent; if the push could not be sent (rate limit), a later run retries only the push.

## Where the recaps are

*More → Recaps* (German: *Rückblicke*) lists the person's months, newest first; a tap opens the story. The page is served by the hub with its fixed content security policy: the story loads **nothing from other servers**. Posters, photos, covers and audio clips are downloaded at build time. Autoplay of the soundtrack starts with the first touch if the browser blocks it.

You can also build on demand (the app has no button for it yet; use the API with a normal login or an unrestricted access key):

| Endpoint | Meaning |
|---|---|
| `POST /api/plugins/recap/build[?month=YYYY-MM][&force=true]` | Builds your own previous month (or a finished month you name) in the background. `status` is `started`, `running`, `busy` (another build runs), `exists` (add `force=true` to rebuild; the design stays the same), or `no_sources`. |
| `POST /api/plugins/recap/build?preview=true` | Interim state of the running month, see above. |
| `GET /api/plugins/recap/months` | Your months (newest first), figures, failed sources, and months being built; `previews` holds the interim state of the running month. |
| `GET /api/plugins/recap/markdown/{month}` | The Obsidian note of a month (front matter, totals, top lists, link to the story as an in-app route). Scoped access keys cannot reach plugin routes; use an unrestricted key. |

## Where data is stored

No database tables. Files below the hub's data directory:

```
<DATA_DIR>/plugin-data/recap/<user id>/
    2026-10.json              snapshot of the month: figures, design, errors, "notified" (also marks the month as built)
    2026-10.attempts.json     failed attempts (removed after a success)
    2026-10/index.html        the story
    2026-10/img/              posters, photos, covers (jpg, png, webp) and soundtrack clips (mp3)
```

The snapshots are also the memory of the design engine: a person's history is that person's earlier snapshots. Deleting a month's folder and snapshot lets the scheduler build it again; a person's files are not deleted automatically when the person or the plugin is removed (delete `plugin-data/recap/<user id>` if wanted). **The recap contains personal viewing, listening and photo data and photos: include the data directory in your backups and treat it as private.**

## Hosts contacted

- `api.listenbrainz.org` (listens, statistics), `coverartarchive.org` and, through its redirects, `archive.org` (cover art).
- `ca.account.sony.com` (sign-in), `m.np.playstation.com` (game list and trophies) and the picture hosts `image.api.playstation.com`, `psnobj.prod.dl.playstation.net` for covers and trophy icons, only with an NPSSO key.
- Your own Jellyfin, Audiobookshelf, Immich, Navidrome and Nextcloud, at the addresses the admin enters.
- The **podcast feed addresses and cover images from your own AntennaPod subscriptions**, to read the podcast title and cover. Only `http(s)` is followed, feeds with a DOCTYPE or entity declaration and feeds over 3 MB are ignored.

No telemetry. Nothing else is contacted.

## Security notes

- A person can only reach their own folder. A page path is mapped by *building* the file path from validated parts (`YYYY-MM`, `index.html`, or `img/<name>.<jpg|png|webp|mp3>` with a strict file name pattern); anything else answers 404. Symlinks and anything resolving outside the person's folder are refused.
- Tokens, passwords and addresses are never logged or returned by endpoints or the connection test. Errors in the snapshot hold only an error class and an HTTP status. Because Navidrome's Subsonic token and salt are part of the request URL, the plugin raises the log level of `httpx`/`httpcore` to WARNING so that request lines do not reach the hub log.
- The Jellyfin server key is a server-wide secret (Playback Reporting needs it). The plugin uses it only to read the playback table **filtered by the person's user id** and to read that user's items; every person only gets their own plays. Keep in mind that anyone who can open the plugin's settings as admin can use the key.
- Page content is shown from the hub's origin under a strict CSP; the story contains no external resource. All text coming from services is HTML-escaped.
- Tokens given in the personal settings are stored encrypted by the hub.

## Limitations

- Written against the documented APIs of Jellyfin Playback Reporting, ListenBrainz, Audiobookshelf, Immich, Subsonic/Navidrome and Nextcloud GPodder Sync. The standalone script this plugin grew out of ran against real servers for one household; the plugin itself has been tested only against simulated answers so far.
- Playback Reporting stores local time; the plugin reads it as such.
- Months are built after the month ended (first run after midnight on the 1st). Nothing is built for the running month by the scheduler.
- The story is German only. The page title and the push title are German; the page name in the app is translated.

## Development

```
cd plugins/recap
pip install pytest respx
DATA_DIR=$(mktemp -d) PYTHONPATH=/path/to/familienhub/backend pytest
```

MIT licensed.

Design preview: the index page links to "Design-Vorschau" (admins only; page `preview/`, also `GET /api/plugins/recap/preview` and `/preview/story`, admin login required). It shows every slide in every layout variant, plus the special slides, as static phone-sized frames with a made-up sample month (`sample.py`, inline SVG placeholders, no real data). Palette, shape, type and colour offset are chosen in the header; a variant can be picked per slide and opened as the full swipeable sample story. The frames are the story's own slide HTML and page CSS (`gallery.py` cuts them out of `story.render`), with animations switched off.
