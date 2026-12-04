"""
ETHOS (IIM Sambalpur) - database helpers, input checks and the seat logic.

The rules that must never break:
  1. registered can never go above seats.
  2. One student (roll number) can register for an event only once.
  3. Cancelling frees the seat ONCE, and the cancel + the seat count are
     saved in ONE commit.

How they are kept:
  - Every action that touches seats runs inside one transaction
    (BEGIN IMMEDIATE ... COMMIT). BEGIN IMMEDIATE takes the write lock first,
    so two students pressing Register at the same moment are handled one
    after the other.
  - Taking a seat is one statement: UPDATE ... SET registered = registered + 1
    WHERE registered < seats. If no row changes, the event is full.
  - The table itself has CHECK (registered <= seats) and
    UNIQUE (event_id, roll_no), so even a bug in Python cannot break the rules.
  - Cancelling deletes the row first and only gives the seat back if that
    DELETE removed exactly one row. A second cancel finds nothing to delete.

Exceptions used:
  ActionRefused   we say "no" to the user (bad input, duplicate, closed...);
                  app.py shows the message on the page.
  EventFull       a kind of ActionRefused: no seat left (offer the waiting list).
  DataFileError   schema.sql or a data/*.json file is missing or wrong.
  sqlite3.IntegrityError  a CHECK/UNIQUE rule fired: turned into ActionRefused.
  sqlite3.Error   anything else from the database: the transaction is rolled
                  back and app.py shows a "try again" page.

Routes live in app.py; this file has no Flask code.
"""

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")
DATA_DIR = os.path.join(BASE_DIR, "data")

# On Vercel the project folder is read-only; only /tmp can be written.
ON_VERCEL = bool(os.environ.get("VERCEL"))
DEFAULT_DB = "/tmp/ethos.db" if ON_VERCEL else os.path.join(BASE_DIR, "ethos.db")
DB_PATH = os.environ.get("ETHOS_DB") or DEFAULT_DB

MAX_SEATS = 1000
LOCK_WAIT = 10          # seconds to wait for a busy database before giving up

# The fest runs on Indian time, whatever time zone the server uses.
IST = timezone(timedelta(hours=5, minutes=30), "IST")


class DataFileError(RuntimeError):
    """A file in data/ is missing or has a mistake. The message says which."""


# ---------------------------------------------------------------------------
# Connection + transactions
# ---------------------------------------------------------------------------

def connect(path=None):
    path = path or DB_PATH
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    # isolation_level=None: we start and end transactions ourselves.
    # timeout: wait up to LOCK_WAIT seconds for another writer instead of failing.
    db = sqlite3.connect(path, isolation_level=None, timeout=LOCK_WAIT)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


@contextmanager
def transaction(db):
    """Everything inside `with transaction(db):` is saved as ONE commit,
    or not at all if anything goes wrong."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        # Also covers a failed COMMIT, so the connection is never left
        # half way through a transaction.
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def now():
    """The current time in India."""
    return datetime.now(IST).replace(tzinfo=None)


def now_text():
    return now().strftime("%Y-%m-%d %H:%M:%S")


def parse_date(text):
    return datetime.strptime(text, "%Y-%m-%d").date() if text else None


# ---------------------------------------------------------------------------
# Input checks: bad input becomes a friendly message, never a crash
# ---------------------------------------------------------------------------

class ActionRefused(Exception):
    """We say "no" to the user. The message is shown to them."""


class EventFull(ActionRefused):
    """The event has no seats left."""


# A name starts with a letter and has only letters (any language), spaces,
# dots, hyphens and apostrophes.
NAME_RULE = re.compile(r"^[^\W\d_](?:[^\W\d_]|[ .'-])*$")
ROLL_RULE = re.compile(r"^[A-Z0-9][A-Z0-9/_-]{2,19}$")
EMAIL_RULE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def clean_text(text, label, max_len=80, required=True):
    value = " ".join((text or "").split())
    if required and not value:
        raise ActionRefused(f"Please enter the {label}.")
    if len(value) > max_len:
        raise ActionRefused(f"{label.capitalize()} is too long "
                            f"({max_len} characters at most).")
    return value


def clean_name(text, label="name"):
    name = clean_text(text, label, 50)
    if not NAME_RULE.match(name):
        raise ActionRefused(f"{label.capitalize()} can only have letters, "
                            "spaces, dots, hyphens and apostrophes.")
    return name


def clean_roll_no(text):
    """Roll numbers are stored in capitals without spaces, so 'mba 23-045'
    and 'MBA23-045' count as the same student."""
    roll = re.sub(r"\s+", "", text or "").upper()
    if not roll:
        raise ActionRefused("Please enter your roll number.")
    if not ROLL_RULE.match(roll):
        raise ActionRefused("Roll number should be 3 to 20 letters or digits "
                            "(/, - and _ are allowed), like MBA23045.")
    return roll


def clean_int(text, label, low=0, high=10**7, required=True):
    text = str(text if text is not None else "").strip()
    if not text:
        if required:
            raise ActionRefused(f"Please enter the {label}.")
        return None
    try:
        value = int(text)
    except ValueError:
        raise ActionRefused(f"{label.capitalize()} must be a whole number.")
    if not low <= value <= high:
        raise ActionRefused(f"{label.capitalize()} must be between {low} and {high}.")
    return value


def clean_date(text, required=True):
    """An event date, which must fall inside the fest dates when they are set."""
    text = (text or "").strip()
    if not text:
        if required:
            raise ActionRefused("Please pick the event date.")
        return None
    try:
        day = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise ActionRefused("Event date must look like 2027-01-14.")
    first, last = fest_window()
    if first and not first <= day <= last:
        raise ActionRefused(f"Pick a date during the fest: {dates_label(first, last)}.")
    return day.isoformat()


def clean_time(text, label):
    """'HH:MM' (24 h) or None when left empty."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%H:%M").strftime("%H:%M")
    except ValueError:
        raise ActionRefused(f"{label.capitalize()} must look like 14:30.")


def clean_times(start, end):
    start, end = clean_time(start, "start time"), clean_time(end, "end time")
    if end and not start:
        raise ActionRefused("Please add a start time as well as the end time.")
    if start and end and end <= start:
        raise ActionRefused("The end time must be after the start time.")
    return start, end


def clean_email(text):
    email = (text or "").strip().lower()
    if not EMAIL_RULE.match(email) or len(email) > 120:
        raise ActionRefused("That email does not look right.")
    return email


def clean_slug(text):
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    if len(slug) < 3:
        raise ActionRefused("Event name must have at least 3 letters or digits (A-Z, 0-9).")
    return slug[:60].rstrip("-")


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

EVENT_SELECT = (
    "SELECT e.*, c.slug AS category_slug, c.name AS category_name, "
    "  (SELECT COUNT(*) FROM registrations w "
    "   WHERE w.event_id = e.event_id AND w.status = 'waiting') AS waiting "
    "FROM events e JOIN categories c ON c.category_id = e.category_id "
)
ORDER = " ORDER BY c.sort, e.sort, e.name"


def categories(db):
    return db.execute(
        "SELECT c.*, (SELECT COUNT(*) FROM events e WHERE e.category_id = c.category_id) "
        "AS event_count FROM categories c ORDER BY c.sort").fetchall()


def category_by_slug(db, slug):
    return db.execute("SELECT * FROM categories WHERE slug = ?", (slug,)).fetchone()


def find_event(db, event_id):
    return db.execute(EVENT_SELECT + "WHERE e.event_id = ?", (event_id,)).fetchone()


def event_by_slug(db, slug):
    return db.execute(EVENT_SELECT + "WHERE e.slug = ?", (slug,)).fetchone()


def search_events(db, category=None, q=None, on_date=None):
    where, args = [], []
    if category:
        where.append("c.slug = ?")
        args.append(category)
    if on_date:
        where.append("e.event_date = ?")
        args.append(on_date)
    if q:
        # % and _ in the search box are matched as plain characters.
        like = "%" + re.sub(r"([\\%_])", r"\\\1", q) + "%"
        where.append("(e.name LIKE ? ESCAPE '\\' OR e.tagline LIKE ? ESCAPE '\\' "
                     "OR e.venue LIKE ? ESCAPE '\\')")
        args += [like] * 3
    sql = EVENT_SELECT + ("WHERE " + " AND ".join(where) if where else "")
    return db.execute(sql + ORDER, args).fetchall()


def attendees(db, event_id, status="confirmed"):
    """Who is registered (or waiting), in the order they signed up."""
    return db.execute("SELECT * FROM registrations WHERE event_id = ? AND status = ? "
                      "ORDER BY reg_id", (event_id, status)).fetchall()


def summary(db):
    """The summary page: number of registrations for each event.
    The count comes from the registrations table itself, next to the
    stored counter, so any mismatch would be visible."""
    return db.execute(
        "SELECT e.event_id, e.slug, e.name, e.event_date, e.seats, e.registered, e.is_open, "
        "  c.slug AS category_slug, c.name AS category_name, "
        "  COALESCE(SUM(r.status = 'confirmed'), 0) AS confirmed, "
        "  COALESCE(SUM(r.status = 'waiting'), 0) AS waiting "
        "FROM events e JOIN categories c ON c.category_id = e.category_id "
        "LEFT JOIN registrations r ON r.event_id = e.event_id "
        "GROUP BY e.event_id" + ORDER).fetchall()


def fest_window():
    """The fest dates from data/site.json, or (None, None) if not set."""
    fest = site()["fest"]
    first, last = parse_date(fest.get("start_date")), parse_date(fest.get("end_date"))
    return (first, last) if first and last and first <= last else (None, None)


def fest_dates(db):
    """(first, last) fest day: the site.json dates, else the event dates."""
    first, last = fest_window()
    if first:
        return first, last
    row = db.execute("SELECT MIN(event_date), MAX(event_date) FROM events "
                     "WHERE event_date IS NOT NULL").fetchone()
    return parse_date(row[0]), parse_date(row[1])


def fest_days():
    """[(1, date), (2, date), ...] for the fest, or [] while not set."""
    first, last = fest_window()
    if not first:
        return []
    return [(i + 1, date.fromordinal(first.toordinal() + i))
            for i in range((last - first).days + 1)]


def dates_label(first, last):
    if first == last:
        return f"{first.day} {first.strftime('%B %Y')}"
    if (first.year, first.month) == (last.year, last.month):
        return f"{first.day}–{last.day} {last.strftime('%B %Y')}"
    return f"{first.day} {first.strftime('%b')} – {last.day} {last.strftime('%b %Y')}"


def lookup(db, reg_id, roll_no):
    return db.execute(
        "SELECT r.*, e.name AS event_name, e.slug, e.event_date, e.start_time, e.end_time, e.venue, "
        "  (SELECT COUNT(*) FROM registrations w WHERE w.event_id = r.event_id "
        "   AND w.status = 'waiting' AND w.reg_id <= r.reg_id) AS position "
        "FROM registrations r JOIN events e ON e.event_id = r.event_id "
        "WHERE r.reg_id = ? AND r.roll_no = ?", (reg_id, roll_no)).fetchone()


# ---------------------------------------------------------------------------
# Seats: the risky actions
# ---------------------------------------------------------------------------

def take_seat(db, event_id):
    """
    The check and the +1 are ONE statement, so nobody can read "1 seat left"
    and lose it to someone else before adding theirs.
    Returns False (no row changed) when the event is full.
    """
    cur = db.execute("UPDATE events SET registered = registered + 1 "
                     "WHERE event_id = ? AND registered < seats", (event_id,))
    return cur.rowcount == 1


def fill_from_waiting_list(db, event_id):
    """Give free seats to people waiting, first come first served.
    Must run inside a transaction. Returns the rows that got a seat."""
    moved = []
    while True:
        first = db.execute("SELECT * FROM registrations WHERE event_id = ? "
                           "AND status = 'waiting' ORDER BY reg_id LIMIT 1",
                           (event_id,)).fetchone()
        if first is None or not take_seat(db, event_id):
            break
        db.execute("UPDATE registrations SET status = 'confirmed' WHERE reg_id = ?",
                   (first["reg_id"],))
        moved.append(first)
    return moved


def check_open(event):
    if not event["is_open"]:
        raise ActionRefused("Registration for this event is closed.")
    day = parse_date(event["event_date"])
    if day and day < now().date():
        raise ActionRefused("This event has already happened, so registration is closed.")


def register(db, event_id, student_name, roll_no, waitlist=False):
    """
    Register a student. Steps, all in ONE transaction:
      1. lock  2. event exists and is open  3. roll number not already in
      4. take a seat (or, if asked, join the waiting list)  5. save the row
    Any "no" rolls everything back. Returns the saved registration row.
    """
    student_name = clean_name(student_name)
    roll_no = clean_roll_no(roll_no)
    with transaction(db):
        event = find_event(db, event_id)
        if event is None:
            raise ActionRefused("This event does not exist any more.")
        check_open(event)
        mine = db.execute("SELECT reg_id, status FROM registrations "
                          "WHERE event_id = ? AND roll_no = ?", (event_id, roll_no)).fetchone()
        if mine:
            where = "on the waiting list" if mine["status"] == "waiting" else "registered"
            raise ActionRefused(f"Roll number {roll_no} is already {where} for this event "
                                f"(registration no. {mine['reg_id']}).")
        if take_seat(db, event_id):
            status = "confirmed"
        elif waitlist:
            status = "waiting"
        else:
            raise EventFull(f"Sorry, {event['name']} is full: all {event['seats']} "
                            "seats are taken.")
        try:
            cur = db.execute("INSERT INTO registrations (event_id, student_name, roll_no, "
                             "status, registered_at) VALUES (?, ?, ?, ?, ?)",
                             (event_id, student_name, roll_no, status, now_text()))
        except sqlite3.IntegrityError:
            # UNIQUE (event_id, roll_no) is the safety net behind the check above.
            # Raising here also rolls back the seat taken a moment ago.
            raise ActionRefused(f"Roll number {roll_no} is already registered for this event.")
        return lookup(db, cur.lastrowid, roll_no)


def cancel(db, reg_id, roll_no=None):
    """
    Cancel a registration (or leave the waiting list). ONE commit:
      1. delete the row  2. if it held a seat, registered - 1
      3. the first person waiting gets that seat.
    The seat is given back only when the DELETE removed exactly one row,
    so cancelling twice can never free two seats.
    roll_no=None means the manager is cancelling.
    Returns (cancelled_row, [rows moved off the waiting list]).
    """
    with transaction(db):
        sql = ("SELECT r.*, e.name AS event_name FROM registrations r "
               "JOIN events e ON e.event_id = r.event_id WHERE r.reg_id = ?")
        args = [reg_id]
        if roll_no is not None:
            sql += " AND r.roll_no = ?"
            args.append(clean_roll_no(roll_no))
        reg = db.execute(sql, args).fetchone()
        if reg is None:
            raise ActionRefused("No registration matches that number and roll number. "
                                "It may already be cancelled.")
        if db.execute("DELETE FROM registrations WHERE reg_id = ?", (reg_id,)).rowcount != 1:
            raise ActionRefused("This registration was already cancelled.")
        moved = []
        if reg["status"] == "confirmed":
            db.execute("UPDATE events SET registered = registered - 1 WHERE event_id = ?",
                       (reg["event_id"],))
            moved = fill_from_waiting_list(db, reg["event_id"])
        return reg, moved


# ---------------------------------------------------------------------------
# Manager actions
# ---------------------------------------------------------------------------

EVENT_COLUMNS = ("slug", "category_id", "name", "tagline", "description", "event_date",
                 "start_time", "end_time", "venue", "seats", "is_open")


def save_event(db, data, event_id=None):
    """Add (event_id=None) or edit an event. Returns (event_id, moved)."""
    with transaction(db):
        clash = db.execute("SELECT 1 FROM events WHERE slug = ? AND event_id IS NOT ?",
                           (data["slug"], event_id)).fetchone()
        if clash:
            raise ActionRefused("Another event already has this name.")
        if event_id is None:
            cols = ", ".join(EVENT_COLUMNS)
            marks = ", ".join("?" for _ in EVENT_COLUMNS)
            sort = db.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM events").fetchone()[0]
            cur = db.execute(f"INSERT INTO events ({cols}, sort) VALUES ({marks}, ?)",
                             [data[c] for c in EVENT_COLUMNS] + [sort])
            return cur.lastrowid, []
        event = find_event(db, event_id)
        if event is None:
            raise ActionRefused("This event does not exist any more.")
        if data["seats"] < event["registered"]:
            raise ActionRefused(f"Seats cannot go below {event['registered']}: that many "
                                "students are already registered.")
        sets = ", ".join(f"{c} = ?" for c in EVENT_COLUMNS)
        db.execute(f"UPDATE events SET {sets} WHERE event_id = ?",
                   [data[c] for c in EVENT_COLUMNS] + [event_id])
        # More seats? The waiting list gets them first.
        return event_id, fill_from_waiting_list(db, event_id)


def change_seats(db, event_id, seats):
    """The manager's quick "change the seats" action."""
    seats = clean_int(seats, "seats", 1, MAX_SEATS)
    with transaction(db):
        event = find_event(db, event_id)
        if event is None:
            raise ActionRefused("This event does not exist any more.")
        # "registered <= ?" re-checks inside the same statement.
        cur = db.execute("UPDATE events SET seats = ? WHERE event_id = ? AND registered <= ?",
                         (seats, event_id, seats))
        if cur.rowcount != 1:
            raise ActionRefused(f"Seats cannot go below {event['registered']}: that many "
                                "students are already registered.")
        return event, seats, fill_from_waiting_list(db, event_id)


def delete_event(db, event_id):
    """Only an event with no registrations (and nobody waiting) can be deleted."""
    with transaction(db):
        event = find_event(db, event_id)
        if event is None:
            raise ActionRefused("This event does not exist any more.")
        count = db.execute("SELECT COUNT(*) FROM registrations WHERE event_id = ?",
                           (event_id,)).fetchone()[0]
        if count:
            raise ActionRefused(f"Cannot delete {event['name']}: it has {count} "
                                "registration(s). Close registration instead.")
        cur = db.execute("DELETE FROM events WHERE event_id = ? AND registered = 0", (event_id,))
        if cur.rowcount != 1:
            raise ActionRefused(f"Cannot delete {event['name']}: it still has seats taken.")
        return event


# ---------------------------------------------------------------------------
# Create tables + seed from data/*.json (only when empty)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Manager accounts. There is no public sign-up: a signed-in manager adds the
# others. The last manager can never be removed, so nobody gets locked out.
# ---------------------------------------------------------------------------

MIN_PASSWORD = 8


def clean_password(text, label="password"):
    password = text or ""
    if len(password) < MIN_PASSWORD:
        raise ActionRefused(f"The {label} needs at least {MIN_PASSWORD} characters.")
    if len(password) > 200:
        raise ActionRefused(f"The {label} is too long.")
    return password


def managers(db):
    return db.execute("SELECT user_id, name, email, created_at FROM users "
                      "ORDER BY user_id").fetchall()


def add_manager(db, name, email, password):
    name = clean_name(name)
    email = clean_email(email)
    password = clean_password(password)
    with transaction(db):
        if db.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            raise ActionRefused(f"{email} is already a manager.")
        try:
            db.execute("INSERT INTO users (name, email, password_hash, created_at) "
                       "VALUES (?, ?, ?, ?)",
                       (name, email, generate_password_hash(password), now_text()))
        except sqlite3.IntegrityError:
            raise ActionRefused(f"{email} is already a manager.")
    return name


def remove_manager(db, user_id, current_id):
    if user_id == current_id:
        raise ActionRefused("You cannot remove your own account.")
    with transaction(db):
        row = db.execute("SELECT name FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            raise ActionRefused("That manager no longer exists.")
        if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] <= 1:
            raise ActionRefused("The last manager cannot be removed.")
        db.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
    return row["name"]


def change_password(db, user_id, current, new):
    row = db.execute("SELECT password_hash FROM users WHERE user_id = ?", (user_id,)).fetchone()
    if row is None or not check_password_hash(row["password_hash"], current or ""):
        raise ActionRefused("Your current password is not right.")
    new = clean_password(new, "new password")
    with transaction(db):
        db.execute("UPDATE users SET password_hash = ? WHERE user_id = ?",
                   (generate_password_hash(new), user_id))


def read_text_file(path):
    """Read a file the app ships with. A missing or unreadable file stops the
    app with a message naming the file, instead of a long traceback."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        raise DataFileError(f"{os.path.relpath(path, BASE_DIR)} is missing. "
                            "Put it back from the project zip or GitHub.")
    except (OSError, UnicodeDecodeError) as e:
        raise DataFileError(f"Cannot read {os.path.relpath(path, BASE_DIR)}: {e}")


def read_json_file(name):
    """Load data/<name>. A JSON mistake is reported with its line number."""
    path = os.path.join(DATA_DIR, name)
    try:
        return json.loads(read_text_file(path))
    except json.JSONDecodeError as e:
        raise DataFileError(f"data/{name} has a mistake on line {e.lineno}, "
                            f"column {e.colno}: {e.msg}.")


def init_db(path=None):
    """Create the tables (if needed) and fill an empty database from data/."""
    schema = read_text_file(SCHEMA_PATH)
    db = connect(path)
    try:
        db.executescript(schema)
        upgrade(db)
        if db.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0:
            seed(db)
        else:
            fill_timeline(db)
    finally:
        db.close()


def upgrade(db):
    """Bring a database made by an older version up to date, keeping its data."""
    cols = {r["name"] for r in db.execute("PRAGMA table_info(events)")}
    for col in ("start_time", "end_time"):
        if col not in cols:
            db.execute(f"ALTER TABLE events ADD COLUMN {col} TEXT")


def load_events():
    """data/events.json, checked so a typo there cannot break a page later."""
    events = read_json_file("events.json")
    if not isinstance(events, list) or not events:
        raise DataFileError("data/events.json must be a list of events.")
    cat_slugs = {c["slug"] for c in site()["categories"]}
    seen = set()
    for i, ev in enumerate(events, 1):
        where = f"data/events.json, event {i}"
        if not isinstance(ev, dict):
            raise DataFileError(f"{where} is not an object.")
        for key in ("slug", "category", "name", "tagline", "description", "venue", "seats", "sort"):
            if key not in ev:
                raise DataFileError(f"{where} has no \"{key}\".")
        if ev["slug"] in seen:
            raise DataFileError(f"{where}: slug \"{ev['slug']}\" is used twice.")
        seen.add(ev["slug"])
        if ev["category"] not in cat_slugs:
            raise DataFileError(f"{where}: unknown category \"{ev['category']}\".")
        if not isinstance(ev["seats"], int) or not 1 <= ev["seats"] <= MAX_SEATS:
            raise DataFileError(f"{where}: seats must be a whole number from 1 to {MAX_SEATS}.")
        try:
            if ev.get("date"):
                datetime.strptime(ev["date"], "%Y-%m-%d")
            start, end = clean_times(ev.get("start"), ev.get("end"))
        except (ValueError, ActionRefused) as e:
            raise DataFileError(f"{where}: bad date or time ({e}).")
        ev["start"], ev["end"] = start, end
    return events


def fill_timeline(db):
    """Give events that still have no date the date and times from
    data/events.json. Anything a manager has already set is left alone."""
    with transaction(db):
        for ev in load_events():
            if ev.get("date"):
                db.execute("UPDATE events SET event_date = ?, start_time = ?, end_time = ? "
                           "WHERE slug = ? AND event_date IS NULL",
                           (ev["date"], ev.get("start"), ev.get("end"), ev["slug"]))


def seed(db):
    site_data = site()
    events = load_events()
    with transaction(db):
        cat_ids = {}
        for i, c in enumerate(site_data["categories"]):
            cur = db.execute("INSERT INTO categories (slug, name, sort) VALUES (?, ?, ?)",
                             (c["slug"], c["name"], i))
            cat_ids[c["slug"]] = cur.lastrowid
        for ev in events:
            db.execute(
                "INSERT INTO events (slug, category_id, name, tagline, description, "
                "event_date, start_time, end_time, venue, seats, sort) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ev["slug"], cat_ids[ev["category"]], ev["name"], ev["tagline"],
                 ev["description"], ev.get("date"), ev.get("start"), ev.get("end"),
                 ev["venue"], ev["seats"], ev["sort"]))
        for i, p in enumerate(site_data["contacts"]):
            db.execute("INSERT INTO contacts (name, phone, sort) VALUES (?, ?, ?)",
                       (p["name"], p["phone"], i))
        for i, f in enumerate(site_data["faqs"]):
            db.execute("INSERT INTO faqs (question, answer, sort) VALUES (?, ?, ?)",
                       (f["q"], f["a"], i))
        for i, m in enumerate(site_data.get("committee", [])):
            db.execute("INSERT INTO team_members (name, role, sort) VALUES (?, ?, ?)",
                       (m["name"], m["role"], i))
        for a in site_data["announcements"]:
            db.execute("INSERT INTO announcements (title, body, created_at) VALUES (?, ?, ?)",
                       (a["title"], a["body"], now_text()))
        email = os.environ.get("ETHOS_ADMIN_EMAIL", "admin@ethos.local")
        password = os.environ.get("ETHOS_ADMIN_PASSWORD", "admin12345")
        db.execute("INSERT INTO users (name, email, password_hash, created_at) "
                   "VALUES (?, ?, ?, ?)",
                   ("ETHOS Manager", email, generate_password_hash(password), now_text()))


_SITE = {"mtime": None, "data": None}


SITE_KEYS = ("fest", "categories", "faqs", "contacts", "announcements")


def site():
    """data/site.json, re-read only when the file changes."""
    path = os.path.join(DATA_DIR, "site.json")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        raise DataFileError("data/site.json is missing. "
                            "Put it back from the project zip or GitHub.")
    if _SITE["mtime"] != mtime:
        data = read_json_file("site.json")
        missing = [k for k in SITE_KEYS if k not in data] if isinstance(data, dict) else SITE_KEYS
        if missing:
            raise DataFileError("data/site.json is missing: " + ", ".join(missing) + ".")
        _SITE["data"], _SITE["mtime"] = data, mtime
    return _SITE["data"]


def site_settings():
    fest = dict(site()["fest"])
    first, last = fest_window()
    if first:
        fest["dates_label"] = dates_label(first, last)
    return fest
