-- ETHOS (IIM Sambalpur) - event registration tables
-- Run on every start. "IF NOT EXISTS" means existing data is never touched.
--
-- Starting point from the brief:
--   events (event_id, name, event_date, seats, registered)
--   registrations (reg_id, event_id -> events, student_name, roll_no, registered_at)
--
-- What changed, and why:
--   events: + slug, category_id, tagline, description, start_time, end_time,
--             venue, is_open, sort. Only for the website (links, verticals, the event
--             page). The seat logic still uses just seats + registered.
--           event_date may be NULL = "date to be announced". The manager form
--             always asks for one, inside the fest dates (data/site.json).
--           start_time / end_time are 'HH:MM' (24 h) so the schedule sorts by
--             time; NULL = time to be announced.
--   registrations: + status ('confirmed' or 'waiting'). The waiting list lives
--             in the same table, so a student keeps the SAME registration
--             number when they move from waiting to confirmed, and the
--             "one student, one row per event" rule covers both.
--   users: manager accounts only. Students do not need an account.

-- Manager (admin) accounts.
CREATE TABLE IF NOT EXISTS users (
    user_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL,
    email         TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT    NOT NULL,
    created_at    TEXT    NOT NULL
);

-- The fest's verticals (Business, Cultural, Sports, Experiences).
CREATE TABLE IF NOT EXISTS categories (
    category_id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug        TEXT    NOT NULL UNIQUE,
    name        TEXT    NOT NULL,
    sort        INTEGER NOT NULL DEFAULT 0
);

-- "registered" is the live count of confirmed seats.
-- The CHECK is the last safety net: SQLite refuses ANY change that would
-- make registered go above seats or below zero.
CREATE TABLE IF NOT EXISTS events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    slug        TEXT    NOT NULL UNIQUE,
    category_id INTEGER NOT NULL REFERENCES categories(category_id),
    name        TEXT    NOT NULL,
    tagline     TEXT    NOT NULL DEFAULT '',
    description TEXT    NOT NULL DEFAULT '',
    event_date  TEXT,                                -- YYYY-MM-DD, NULL = to be announced
    start_time  TEXT,                                -- 'HH:MM', NULL = to be announced
    end_time    TEXT,                                -- 'HH:MM', after start_time
    venue       TEXT    NOT NULL DEFAULT '',
    seats       INTEGER NOT NULL CHECK (seats > 0),
    registered  INTEGER NOT NULL DEFAULT 0,
    is_open     INTEGER NOT NULL DEFAULT 1 CHECK (is_open IN (0, 1)),
    sort        INTEGER NOT NULL DEFAULT 0,
    CHECK (registered >= 0 AND registered <= seats)
);

-- One row per student per event.
--   confirmed = has a seat (counted in events.registered)
--   waiting   = in the queue for a full event; the lowest reg_id goes first
-- UNIQUE (event_id, roll_no): one student can register for an event only once.
CREATE TABLE IF NOT EXISTS registrations (
    reg_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      INTEGER NOT NULL REFERENCES events(event_id),
    student_name  TEXT    NOT NULL,
    roll_no       TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'confirmed'
                          CHECK (status IN ('confirmed', 'waiting')),
    registered_at TEXT    NOT NULL,
    UNIQUE (event_id, roll_no)
);

-- Website content
CREATE TABLE IF NOT EXISTS team_members (
    member_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT    NOT NULL,
    role      TEXT    NOT NULL,
    sort      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS announcements (
    announcement_id INTEGER PRIMARY KEY AUTOINCREMENT,
    title           TEXT    NOT NULL,
    body            TEXT    NOT NULL DEFAULT '',
    created_at      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS contacts (
    contact_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    phone      TEXT    NOT NULL,
    sort       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS faqs (
    faq_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    question TEXT    NOT NULL,
    answer   TEXT    NOT NULL,
    sort     INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_events_category ON events(category_id, sort);
CREATE INDEX IF NOT EXISTS idx_reg_event       ON registrations(event_id, status, reg_id);
