# Advent calendar

A Familienhub plugin: an **advent calendar with 24 doors and a riddle behind every one**. Every person on the hub has their own doors and progress. A right answer brings confetti and "Richtig! Du darfst das Türchen öffnen! 🎁", plus an optional surprise text the admin can set per day (or per person), for example a voucher or a hint for a real calendar door.

**Requires a Familienhub with personal plugin settings, plugin pages and Today cards** (the same hub release as the recap plugin). Older hubs refuse the install or show the plugin as not set up.

## How it works

- **Doors.** Door N opens on December N (Europe/Berlin, whatever the server's time zone is). Future doors are locked. Missed doors can be caught up any time until **January 6**. From December 25 on all 24 doors are open. In November the page shows a countdown; from January 7 until the end of October the calendar rests.
- **Riddles.** One riddle per door with four options (German). The answer is checked **on the hub**; the page never receives the right option before the door is solved. Each person sees the options in their own fixed order, so siblings cannot copy "the second one". Every guess counts as an attempt (the right one too); a solved door shows "Solved on try N" and keeps its reward text.
- **24 riddles are included** (`fh_plugin_advent/riddles.json`): Christmas and winter wordplay, trivia about Christmas customs, a few logic puzzles. No answer is used twice. Door 4 is, as every year, an absurdly hard physics question and clearly a joke.
- **Surprises ("Überraschung").** The admin can attach a short text to every day, shown after solving. One text for everybody, optionally overridden for single persons.
- **Editing.** Admins (admin flag or admin role) get a button "Rätsel und Überraschungen bearbeiten" on the calendar page: every riddle (question, four options, the right one, the "Wusstest du?" text) and every surprise can be changed, and a changed riddle can be reset to the shipped one. Changes are stored in the plugin's data folder and win over the shipped file. Already solved doors stay solved.
- **Daily push.** On December 1 to 24 at the configured hour (default 7:00, Europe/Berlin) everybody who has not solved that day's door gets "Türchen N ist offen 🎄" (English users: "Door N is open 🎄"). Tapping it opens the page and goes straight to that door. A person is marked in their own data file *before* the push goes out, so nobody gets two pushes for a day, also across hub restarts. If the hub could not send the push (rate limit, error), the mark is taken back and the next run (every 10 minutes) tries again. Nothing is sent after 22:00. Each person can switch the reminder off under *More → Settings → My connections*, and everybody can silence plugin notifications in the notification settings.
- **Today card.** While the calendar is open, *Today* shows a card "Adventskalender" with today's door (open or solved) and how many of the open doors are solved. (Cards can only link to https addresses, so the card cannot open the page itself; open it under *More → Advent calendar*.)
- **Look.** Snowflakes, a green and red Christmas look, confetti drawn on a small canvas. Everything is inline in one HTML file: no external fonts, scripts or images (the hub's content security policy would block them anyway). The headline font is "Mountains of Christmas" if installed, otherwise a handwriting-style system font. The page is phone first, with no horizontal scrolling and safe-area padding for the app's close button.

## Settings

Admin (*More → Administration → Plugins & access*), both optional:

| Setting | Meaning |
|---|---|
| `ADVENT_NOTIFY_ENABLED` | Send the daily reminder. Default on. |
| `ADVENT_NOTIFY_HOUR` | Full hour (0-23, Europe/Berlin) from which the reminder is sent. Default 7. |

Personal (*More → Settings → My connections*):

| Setting | Meaning |
|---|---|
| `ADVENT_NOTIFY` | Your own switch for the daily reminder. Default on. |

The plugin is active without any setting.

## Where data is stored

No database tables. Files below the hub's data directory:

```
<DATA_DIR>/plugin-data/advent/
    overrides.json              what an admin changed: riddles, surprise texts (for everybody and per person)
    users/<user id>/<year>.json one person's progress per advent year:
                                {"days": {"5": {"attempts": 2, "solved_at": "2026-12-05T18:02:11+01:00", "notified_at": "..."}}}
```

A new December starts with empty progress automatically (the year is part of the file name). Deleting `users/<user id>` resets a person. The progress of removed people is not deleted automatically. Include the data directory in your backups.

## How the page talks to the hub

A plugin page can only issue GET requests below its signed link and has no login of its own. So the page asks the plugin through paths, which the hub passes to `page()` after checking the link (bound to the person, valid for 15 minutes):

| Path | Meaning |
|---|---|
| `` / `open/<n>` | The page (the second form goes straight to door n; used by the push). |
| `api/state` | Calendar state: phase, today, doors with `locked`/`open`/`solved` and attempts. No questions, no answers. |
| `api/door/<n>` | The riddle of an open door. A solved door also returns the right option, the "Wusstest du?" text and the surprise. |
| `api/answer/<n>/<option>` | Checks a guess (`option` is the `i` the door returned). A wrong answer returns only `{"correct": false, "attempts": n}`. |
| `api/admin/data`, `api/admin/save/<token>/<i>/<n>/<piece>` | Admin only (everybody else gets 404). An edit is sent as base64url pieces of at most 180 characters, because a path is limited to 300 characters and the hub refuses `%` escapes; the plugin assembles them (kept in memory for two minutes) and applies the edit. |

The same logic is also available as authenticated REST endpoints (`GET /api/plugins/advent/state`, `GET .../door/{day}`, `POST .../answer/{day}` with `{"option": 0}`, `GET .../admin/data`, `POST .../admin/edit`, the last two admin only), for apps and scripts.

When the 15-minute link has expired while the page was open, the page says so and asks to reopen it in the app.

## Hosts contacted

None. The plugin only reads and writes its own files and uses the hub's notification service.

## Security notes

- The right answer is only ever compared on the hub. Before a door is solved, neither the page, nor the state, nor a wrong answer contains it. Anyone who wants to try all four options still can, which is what the attempt counter is for.
- Admin endpoints check the admin flag or role on every call. Edits are validated (four distinct non-empty options, one right option, length limits, control characters removed). All text is shown with `textContent`, never as HTML.
- A person only reaches their own progress file; the path is built from the numeric user id and the year.

## Limitations

- The riddles and the page's headline texts are German; the buttons and messages of the page follow the person's app language (German or English).
- No browser test of the page ships with the plugin; the logic and all endpoints are covered by the tests.

## Development

```
cd plugins/advent
pip install pytest respx
DATA_DIR=$(mktemp -d) PYTHONPATH=/path/to/familienhub/backend pytest
```

MIT licensed.
