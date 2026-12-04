# ETHOS'27 — event registration for IIM Sambalpur's fest

Students register for ETHOS events with their name and roll number. Every event
has a seat limit, and **no event can ever go over it**. The Google Form we used
before ignored the limit; this app does not.

Built with Flask and SQLite, no other dependencies.

## Run it

Windows (Command Prompt or PowerShell):

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.py        # http://127.0.0.1:5000
```

macOS / Linux:

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py            # http://127.0.0.1:5000
```

Or simply `pip install flask` and `python app.py`.

On first start `ethos.db` is created and filled from `data/site.json` and
`data/events.json`. Delete `ethos.db` to start again from those files.

Manager login (`/signin`): `admin@ethos.local` / `admin12345`. Change this
password first (Manage → Managers → Change my password), or set
`ETHOS_ADMIN_EMAIL` / `ETHOS_ADMIN_PASSWORD` before the first start.

## What students can do (no account needed)

| Action | Where |
|---|---|
| Register with name + roll number, get a registration number | event page → Register |
| Join the waiting list when an event is full | event page (the button changes) |
| Check or cancel a registration (reg. no. + roll number) | `/cancel` ("My registration") |
| See who is registered for an event | event page → "Who's registered" |
| See registrations per event | `/summary` |

## What managers can do (`/admin`)

- Add an event (name, date, seats; vertical, time, venue and text are optional)
- Change the seats. Seats cannot go below the number already registered.
  Extra seats go to the waiting list first.
- Delete an event only if nobody is registered or waiting.
  Otherwise close registration instead.
- See the people for each event, cancel any registration, download a CSV
- Post announcements (shown on the home page)
- **Managers** page (`/admin/managers`):
  - add another manager (name, email, password of 8+ characters)
  - remove a manager, who is signed out straight away
  - change your own password

  There is no public manager sign-up, so students can't make themselves
  managers. You can't remove yourself, and the last manager can never be
  removed.

## The rules, and how they are kept

1. **`registered` never goes above `seats`.**
   - A seat is taken with one statement:
     `UPDATE events SET registered = registered + 1 WHERE event_id = ? AND registered < seats`.
     If no row changes, the event is full and the student is refused.
   - The table also has `CHECK (registered >= 0 AND registered <= seats)`, so
     even a bug or a manual SQL edit cannot break it.
   - Tested with 20 threads racing for 5 seats: exactly 5 get in.
2. **One student, one registration per event.**
   - `UNIQUE (event_id, roll_no)` enforces it.
   - Roll numbers are upper-cased with spaces removed first, so `mba 23045`
     and `MBA23045` are the same student.
3. **Cancelling frees the seat once, in one commit.**
   - Inside one `BEGIN IMMEDIATE` transaction:
     - the registration row is deleted, and the delete must change exactly one row
     - only then is `registered` lowered by 1
     - the first student on the waiting list is moved into the seat
   - A second cancel of the same number finds no row and changes nothing.

## Exception handling: what can go wrong, and what the user sees

| What goes wrong | Where it is caught | What happens |
|---|---|---|
| Bad input (empty name, digits in a name, roll `AB`, seats `abc`, end time before start) | `clean_*` functions in `core.py` raise `ActionRefused` | The form comes back with the message and the typed values; nothing is saved |
| Event full | `register()` raises `EventFull` | "Sorry, … is full" + a Join waiting list button (HTTP 409) |
| Same roll number twice | the check in `register()`, backed by `UNIQUE (event_id, roll_no)` (`sqlite3.IntegrityError` becomes `ActionRefused`) | "Roll number … is already registered" |
| Cancel twice / wrong roll number | `cancel()`: the DELETE must remove exactly one row | "No registration matches… may already be cancelled"; no seat is freed twice |
| Seats below the number registered | `change_seats()` / `save_event()`, backed by `CHECK (registered <= seats)` | "Seats cannot go below …" |
| Any step fails half way | `transaction()` in `core.py` | `ROLLBACK`: nothing is half-saved |
| Database locked or broken (`sqlite3.Error`) | `@app.errorhandler(sqlite3.Error)` in `app.py` | "Busy right now… Nothing was saved" page (503), written to `logs/errors.log` |
| `schema.sql` or a `data/*.json` file missing or with a mistake | `read_text_file()` / `read_json_file()` / `load_events()` raise `DataFileError` | The app stops with one sentence, e.g. `data/events.json has a mistake on line 4…` |
| Unknown page or event, huge id in a URL | Flask 404 + `IdConverter` | "Page not found" page |
| Form without its security token, huge form, wrong method | `check_csrf()`, `MAX_CONTENT_LENGTH`, error handlers | Friendly 400 / 413 / 405 page |

## Tables (and why they differ from the starting point)

```
events        (event_id, name, event_date, seats, registered,
               + slug, category_id, tagline, description, time_text, venue, is_open, sort)
registrations (reg_id, event_id -> events, student_name, roll_no, registered_at,
               + status 'confirmed' | 'waiting')
```

- **`slug`** gives events readable URLs (`/event/brandbaazi`).
- **`category_id`, tagline, description, time_text, venue** are what the event
  pages show.
- **`start_time` / `end_time`** (`HH:MM`) replace a free-text time, so the
  schedule can sort by time and the form can check that the end is after the start.
- **`event_date` may be empty** ("Date TBA"). The manager form always requires
  a day inside the fest.
- **`is_open`** lets a manager stop registration without deleting anything.
- **`status`** holds the waiting list (the optional extra) in the same table:
  - `UNIQUE (event_id, roll_no)` also stops someone being both registered and waiting
  - promotion is just `status = 'confirmed'`, so the student keeps their
    registration number
  - `registered` counts confirmed rows only
- **`users`** holds manager accounts only; students need no account.
- Other tables: `categories`, `announcements`, `contacts`, `faqs`, `team_members`
  (site content).

## Demo (2 minutes)

1. Sign in as manager → **New event**: name "Demo Quiz", any date, **2 seats**.
2. Open the event page. Register two students (e.g. `MBA001`, `MBA002`).
   The event now shows **Full**.
3. Try a third student (`MBA003`): **refused**, "all 2 seats are taken".
   (They can join the waiting list instead.)
4. Go to **My registration**, enter the first registration number + `MBA001`,
   **Cancel**. The seat count drops to 1/2 (or the waiting student moves in).
5. Register `MBA003` again: **accepted**.
6. `/summary` shows the numbers for every event.

## Settings

| Variable | What it does | Default |
|---|---|---|
| `ETHOS_ADMIN_EMAIL` / `ETHOS_ADMIN_PASSWORD` | First manager account | see above |
| `ETHOS_SECRET` | Session signing key | random key saved in `.secret_key` |
| `ETHOS_DB` | Database file | `ethos.db` |
| `ETHOS_STATE_DIR` | Folder for `.secret_key` and `logs/errors.log` | the project folder (`/tmp` on Vercel) |
| `FLASK_DEBUG=1` | Auto-reload while editing | off |

## Deploy on Vercel

Vercel runs Flask with no extra setup: it finds `app` in `app.py`, installs
`requirements.txt`, and serves `public/` (our CSS, JS and logos) from its CDN.

1. Push this folder to GitHub.
2. On vercel.com: **Add New → Project → Import** the repository → **Deploy**.
   (Framework preset: Flask, detected automatically. No build command.)
3. Before (or right after) the first deploy, add these under
   **Settings → Environment Variables**, then **Redeploy**:

   | Name | Value |
   |---|---|
   | `ETHOS_SECRET` | any long random text (keeps managers signed in) |
   | `ETHOS_ADMIN_PASSWORD` | your own manager password (not `admin12345`) |
   | `ETHOS_ADMIN_EMAIL` | optional, the manager email |

**Important: the database on Vercel is temporary.** Vercel's project folder is
read-only, so the app keeps `ethos.db` in `/tmp` (see `core.py`, `ON_VERCEL`).
`/tmp` is wiped when the app sleeps or is redeployed, and then the events are
re-created from `data/`. That is fine for a live demo; for real registrations
run it on a machine with a disk (`python app.py`), or move the data to a hosted
database.

## Fest dates and event timings

- **Fest dates:** `"start_date"` / `"end_date"` in `data/site.json` (now
  13–16 January 2027). They drive:
  - the dates shown in the hero and on the schedule
  - the countdown
  - the "Day 1–4" labels
  - the day picker in the event form; managers can only pick days inside the fest
- **Each event's day, start time, end time, venue, seats, text and open/closed:**
  - managers can edit them under Manage → Events → Edit
  - when signed in as a manager, an **Edit event** button also appears on every
    event page and an **Edit** link on every row of `/schedule`
  - the end time must be after the start time
- **Starting timeline:** `data/events.json` holds a draft timeline for all 28
  events. On start-up it is copied only into events that have no date yet, so a
  manager's changes are never overwritten.

## Placeholders to fill in

Anything not yet officially announced shows as "TBA". Edit it here, with no code changes:

| What | Where |
|---|---|
| Event venues (and any change to day, time or seats) | Manager → Edit event |
| Fest email, contacts, committee, guests | `data/site.json` (contacts and FAQs need a re-seed) |
| Announcements | Manager → Announcements |

## JSON API

- `/api/events`
- `/api/events/<slug>`, which includes the registered students
- `/api/summary`, which gives registrations per event

## Tests

```
python tests/test_flows.py
```

127 checks. They cover:

- the demo flow, duplicate roll numbers, a double cancel and a wrong-roll cancel
- the waiting list and promotion
- the database `CHECK` and `UNIQUE` constraints
- a 20-thread race for 5 seats
- manager add, seats, delete, people and CSV
- manager accounts: add, remove, last-manager guard, password change
- CSRF and the manager login gate
- the summary numbers matching the rows
- exception handling: bad input, a locked database (503 + log file), rollback
  of a half-done transaction, huge forms, huge ids, `%` in search
- file handling: missing or broken `events.json` / `site.json` / `schema.sql`

## Files

```
app.py        routes: public pages, register/cancel, summary, manager, API
core.py       database, input checks, the seat-safe transactions, seeding
schema.sql    tables, with notes on every change
data/         site.json (fest info, FAQs, guests) + events.json (28 events)
templates/    pages (admin/ = manager pages, icons/ = SVG icons)
public/static/ ethos.css, ethos.js (no libraries), official IIM Sambalpur logos
tests/        end-to-end checks (python tests/test_flows.py)
logs/         errors.log, created when something unexpected happens
legacy/       an older version of this project, untouched
```
