-- Event Registration - database tables
-- This file is run once when the app starts. "IF NOT EXISTS" means
-- running it again will not delete any data.

-- One row per event.
-- "registered" is the live seat counter. The CHECK at the bottom is the
-- last safety net: the database itself will refuse any change that makes
-- registered go above seats or below zero.
CREATE TABLE IF NOT EXISTS events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    event_date  TEXT    NOT NULL,              -- stored as YYYY-MM-DD
    seats       INTEGER NOT NULL CHECK (seats > 0),
    registered  INTEGER NOT NULL DEFAULT 0,
    CHECK (registered >= 0 AND registered <= seats)
);

-- One row per confirmed seat.
-- UNIQUE (event_id, roll_no) means the same roll number cannot register
-- for the same event twice, even if two requests come at the same time.
-- AUTOINCREMENT makes sure a registration number is never given out again
-- after it has been cancelled.
CREATE TABLE IF NOT EXISTS registrations (
    reg_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      INTEGER NOT NULL REFERENCES events(event_id),
    student_name  TEXT    NOT NULL,
    roll_no       TEXT    NOT NULL,
    registered_at TEXT    NOT NULL,
    UNIQUE (event_id, roll_no)
);

-- Optional extra: people waiting for a full event.
-- When a seat becomes free, the person who joined first gets it.
CREATE TABLE IF NOT EXISTS waiting_list (
    wait_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      INTEGER NOT NULL REFERENCES events(event_id),
    student_name  TEXT    NOT NULL,
    roll_no       TEXT    NOT NULL,
    joined_at     TEXT    NOT NULL,
    UNIQUE (event_id, roll_no)
);
