"""
Event Registration App - Programming Lab-I project

Two kinds of users:
  * Student  - registers for an event, cancels, sees who is registered
  * Manager  - adds events, changes seats, deletes empty events

The rules that must never break:
  1. registered can never go above seats
  2. one roll number can register for one event only once
  3. cancelling frees the seat once only, and the cancel + seat count
     are saved together in one commit

Start the app with:  python app.py
"""

import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template,
                   request, session, url_for)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "events.db")
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")

MANAGER_PASSWORD = "admin123"   # simple password for the manager side
MAX_SEATS = 1000

app = Flask(__name__)
app.secret_key = "prl1-event-registration-secret"


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def get_db():
    """Open one database connection per web request and reuse it."""
    if "db" not in g:
        # isolation_level=None lets us start and end transactions ourselves,
        # so we always know exactly what goes into one commit.
        g.db = sqlite3.connect(DB_PATH, isolation_level=None, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@contextmanager
def transaction(db):
    """
    Everything inside "with transaction(db):" is saved as ONE commit.
    If anything goes wrong (or we refuse the action), nothing is saved.

    BEGIN IMMEDIATE locks the database for writing straight away, so two
    students clicking "Register" at the same moment are handled one after
    the other, never both at once.
    """
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except Exception:
        db.execute("ROLLBACK")
        raise
    else:
        db.execute("COMMIT")


def init_db():
    """Create the tables, and add a few sample events the first time."""
    db = sqlite3.connect(DB_PATH)
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        db.executescript(f.read())

    count = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    if count == 0:
        today = date.today()
        samples = [
            ("Coding Contest", today + timedelta(days=7), 3),
            ("Quiz Night", today + timedelta(days=10), 2),
            ("Photography Walk", today + timedelta(days=14), 25),
        ]
        for name, day, seats in samples:
            db.execute(
                "INSERT INTO events (name, event_date, seats) VALUES (?, ?, ?)",
                (name, day.isoformat(), seats),
            )
        db.commit()
    db.close()


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------
# Input checking - turn bad input into a friendly message, never a crash
# ---------------------------------------------------------------------------

class ActionRefused(Exception):
    """Raised when we say "no" to the user. The message is shown to them."""


class EventFull(ActionRefused):
    """Special case: the event has no seats left."""


NAME_RULE = re.compile(r"^[A-Za-z][A-Za-z .'-]*$")
ROLL_RULE = re.compile(r"^[A-Z0-9/-]+$")


def clean_student_name(text):
    name = " ".join((text or "").split())          # remove extra spaces
    if not name:
        raise ActionRefused("Please enter your name.")
    if len(name) > 50:
        raise ActionRefused("Name is too long (50 letters at most).")
    if not NAME_RULE.match(name):
        raise ActionRefused("Name can only have letters, spaces, dots, "
                            "hyphens and apostrophes.")
    return name


def clean_roll_no(text):
    # "21ds001 " and "21DS001" are the same student, so we tidy it first.
    # Without this, the "register only once" rule could be dodged.
    roll = (text or "").strip().upper()
    if not roll:
        raise ActionRefused("Please enter your roll number.")
    if len(roll) < 3 or len(roll) > 20:
        raise ActionRefused("Roll number should be 3 to 20 characters long.")
    if not ROLL_RULE.match(roll):
        raise ActionRefused("Roll number can only have letters, digits, "
                            "'/' and '-'.")
    return roll


def clean_event_name(text):
    name = " ".join((text or "").split())
    if len(name) < 3:
        raise ActionRefused("Event name must be at least 3 characters.")
    if len(name) > 80:
        raise ActionRefused("Event name is too long (80 characters at most).")
    return name


def clean_event_date(text):
    text = (text or "").strip()
    if not text:
        raise ActionRefused("Please pick a date for the event.")
    try:
        day = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise ActionRefused("That date does not look right. Use YYYY-MM-DD.")
    if day < date.today():
        raise ActionRefused("The event date cannot be in the past.")
    return day.isoformat()


def clean_seats(text):
    try:
        seats = int((text or "").strip())
    except ValueError:
        raise ActionRefused("Seats must be a whole number, like 30.")
    if seats < 1:
        raise ActionRefused("An event needs at least 1 seat.")
    if seats > MAX_SEATS:
        raise ActionRefused(f"Seats cannot be more than {MAX_SEATS}.")
    return seats


def clean_reg_no(text):
    try:
        reg_id = int((text or "").strip().lstrip("#"))
    except ValueError:
        raise ActionRefused("Registration number must be a number, like 12.")
    if reg_id < 1:
        raise ActionRefused("Registration number must be a positive number.")
    return reg_id


# ---------------------------------------------------------------------------
# Core logic (the "risky actions") - each one is a single commit
# ---------------------------------------------------------------------------

def find_event(db, event_id):
    return db.execute("SELECT * FROM events WHERE event_id = ?",
                      (event_id,)).fetchone()


def take_seat(db, event_id):
    """
    Try to take one seat. Returns True if a seat was taken.

    The check and the +1 happen in ONE SQL statement:
        ... SET registered = registered + 1 WHERE registered < seats
    So it is impossible to read "1 seat left" and then have someone else
    take it before we add ours. If the event is full, no row changes.
    """
    cur = db.execute(
        "UPDATE events SET registered = registered + 1 "
        "WHERE event_id = ? AND registered < seats",
        (event_id,),
    )
    return cur.rowcount == 1


def fill_from_waiting_list(db, event_id):
    """
    Give free seats to people on the waiting list, first come first served.
    Must be called inside a transaction. Returns a list of (name, reg_id).
    """
    moved = []
    while True:
        first = db.execute(
            "SELECT * FROM waiting_list WHERE event_id = ? "
            "ORDER BY wait_id LIMIT 1",
            (event_id,),
        ).fetchone()
        if first is None:
            break                       # nobody waiting
        if not take_seat(db, event_id):
            break                       # no free seat
        cur = db.execute(
            "INSERT INTO registrations "
            "(event_id, student_name, roll_no, registered_at) "
            "VALUES (?, ?, ?, ?)",
            (event_id, first["student_name"], first["roll_no"], now_text()),
        )
        db.execute("DELETE FROM waiting_list WHERE wait_id = ?",
                   (first["wait_id"],))
        moved.append((first["student_name"], cur.lastrowid))
    return moved


def register_student(db, event_id, name, roll):
    """
    Steps:
      1. Lock the database (BEGIN IMMEDIATE)
      2. Check the event exists
      3. Check this roll number is not already registered / waiting
      4. Take a seat (only works if registered < seats)
      5. Save the registration row
      6. Commit both together
    If any step says no, everything is rolled back.
    Returns the new registration number.
    """
    with transaction(db):
        if find_event(db, event_id) is None:
            raise ActionRefused("This event does not exist any more.")

        already = db.execute(
            "SELECT reg_id FROM registrations WHERE event_id = ? AND roll_no = ?",
            (event_id, roll),
        ).fetchone()
        if already:
            raise ActionRefused(
                f"Roll number {roll} is already registered for this event "
                f"(registration no. {already['reg_id']}).")

        if not take_seat(db, event_id):
            raise EventFull("Sorry, this event is full. No seats are left.")

        cur = db.execute(
            "INSERT INTO registrations "
            "(event_id, student_name, roll_no, registered_at) "
            "VALUES (?, ?, ?, ?)",
            (event_id, name, roll, now_text()),
        )
        # If this student was on the waiting list, they don't need to be now.
        db.execute("DELETE FROM waiting_list WHERE event_id = ? AND roll_no = ?",
                   (event_id, roll))
        return cur.lastrowid


def join_waiting_list(db, event_id, name, roll):
    with transaction(db):
        event = find_event(db, event_id)
        if event is None:
            raise ActionRefused("This event does not exist any more.")
        if event["registered"] < event["seats"]:
            raise ActionRefused("Good news: a seat is free now. "
                                "Please register normally.")
        if db.execute("SELECT 1 FROM registrations "
                      "WHERE event_id = ? AND roll_no = ?",
                      (event_id, roll)).fetchone():
            raise ActionRefused(f"Roll number {roll} is already registered "
                                "for this event.")
        if db.execute("SELECT 1 FROM waiting_list "
                      "WHERE event_id = ? AND roll_no = ?",
                      (event_id, roll)).fetchone():
            raise ActionRefused(f"Roll number {roll} is already on the "
                                "waiting list for this event.")
        db.execute(
            "INSERT INTO waiting_list (event_id, student_name, roll_no, joined_at) "
            "VALUES (?, ?, ?, ?)",
            (event_id, name, roll, now_text()),
        )
        position = db.execute(
            "SELECT COUNT(*) FROM waiting_list WHERE event_id = ?",
            (event_id,),
        ).fetchone()[0]
        return position


def cancel_registration(db, reg_id, roll):
    """
    Steps:
      1. Lock the database
      2. Find the registration (reg number AND roll number must match)
      3. Delete it - and check that exactly one row was deleted
      4. Give the seat back (registered - 1)
      5. If someone is waiting, give them the seat
      6. Commit everything together

    Why the seat is freed only once: after the first cancel the row is gone,
    so a second cancel (double click, back button, refresh) finds nothing
    and is refused before the counter is touched.
    """
    with transaction(db):
        reg = db.execute(
            "SELECT r.*, e.name AS event_name FROM registrations r "
            "JOIN events e ON e.event_id = r.event_id "
            "WHERE r.reg_id = ? AND r.roll_no = ?",
            (reg_id, roll),
        ).fetchone()
        if reg is None:
            raise ActionRefused(
                "No registration found with that number and roll number. "
                "It may already be cancelled.")

        cur = db.execute("DELETE FROM registrations WHERE reg_id = ?",
                         (reg_id,))
        if cur.rowcount != 1:
            raise ActionRefused("This registration was already cancelled.")

        db.execute(
            "UPDATE events SET registered = registered - 1 "
            "WHERE event_id = ? AND registered > 0",
            (reg["event_id"],),
        )
        moved = fill_from_waiting_list(db, reg["event_id"])
        return reg, moved


def leave_waiting_list(db, wait_id, roll):
    with transaction(db):
        cur = db.execute(
            "DELETE FROM waiting_list WHERE wait_id = ? AND roll_no = ?",
            (wait_id, roll),
        )
        if cur.rowcount != 1:
            raise ActionRefused("You are not on that waiting list any more.")


def add_event(db, name, event_date, seats):
    with transaction(db):
        same = db.execute(
            "SELECT 1 FROM events WHERE LOWER(name) = LOWER(?) AND event_date = ?",
            (name, event_date),
        ).fetchone()
        if same:
            raise ActionRefused("An event with this name on this date "
                                "already exists.")
        cur = db.execute(
            "INSERT INTO events (name, event_date, seats) VALUES (?, ?, ?)",
            (name, event_date, seats),
        )
        return cur.lastrowid


def change_seats(db, event_id, new_seats):
    """
    New seats can never be less than the people already registered -
    we will not throw out students who already have a seat.
    If seats go up, people on the waiting list get the new seats.
    """
    with transaction(db):
        event = find_event(db, event_id)
        if event is None:
            raise ActionRefused("This event does not exist any more.")
        cur = db.execute(
            "UPDATE events SET seats = ? WHERE event_id = ? AND registered <= ?",
            (new_seats, event_id, new_seats),
        )
        if cur.rowcount != 1:
            raise ActionRefused(
                f"Cannot set seats to {new_seats}: {event['registered']} "
                "students are already registered. Seats must be at least "
                f"{event['registered']}.")
        moved = fill_from_waiting_list(db, event_id)
        return event, moved


def delete_event(db, event_id):
    """Only an event with zero registrations can be deleted."""
    with transaction(db):
        event = find_event(db, event_id)
        if event is None:
            raise ActionRefused("This event does not exist any more.")
        reg_count = db.execute(
            "SELECT COUNT(*) FROM registrations WHERE event_id = ?",
            (event_id,),
        ).fetchone()[0]
        if reg_count > 0 or event["registered"] > 0:
            raise ActionRefused(
                f"Cannot delete '{event['name']}': it has {reg_count} "
                "registration(s). Only empty events can be deleted.")
        db.execute("DELETE FROM waiting_list WHERE event_id = ?", (event_id,))
        db.execute("DELETE FROM events WHERE event_id = ? AND registered = 0",
                   (event_id,))
        return event


# ---------------------------------------------------------------------------
# Small helpers for pages
# ---------------------------------------------------------------------------

@app.template_filter("nice_date")
def nice_date(text):
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%d %b %Y")
    except (TypeError, ValueError):
        return text


def manager_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("is_manager"):
            flash("Please log in as manager first.", "error")
            return redirect(url_for("manager_login"))
        return view(*args, **kwargs)
    return wrapper


def all_events(db):
    return db.execute(
        "SELECT e.*, "
        "  (SELECT COUNT(*) FROM waiting_list w WHERE w.event_id = e.event_id)"
        "  AS waiting "
        "FROM events e ORDER BY e.event_date, e.name"
    ).fetchall()


# ---------------------------------------------------------------------------
# Student pages
# ---------------------------------------------------------------------------

@app.route("/")
def home():
    return render_template("home.html", events=all_events(get_db()))


@app.route("/event/<int:event_id>/register", methods=["GET", "POST"])
def register(event_id):
    db = get_db()
    event = find_event(db, event_id)
    if event is None:
        abort(404)

    form = {"name": "", "roll_no": ""}
    show_waitlist = event["registered"] >= event["seats"]

    if request.method == "POST":
        form["name"] = request.form.get("name", "")
        form["roll_no"] = request.form.get("roll_no", "")
        wants_waitlist = request.form.get("action") == "waitlist"
        try:
            name = clean_student_name(form["name"])
            roll = clean_roll_no(form["roll_no"])
            if wants_waitlist:
                position = join_waiting_list(db, event_id, name, roll)
                flash(f"{name}, you are number {position} on the waiting list "
                      f"for {event['name']}. If a seat frees up you get it "
                      "automatically - check 'My Registrations'.", "success")
                return redirect(url_for("home"))
            reg_id = register_student(db, event_id, name, roll)
            return render_template("registered.html", event=event,
                                   reg_id=reg_id, name=name, roll=roll)
        except EventFull as e:
            flash(str(e), "error")
            show_waitlist = True
        except ActionRefused as e:
            flash(str(e), "error")
        event = find_event(db, event_id) or event   # fresh seat numbers

    return render_template("register.html", event=event, form=form,
                           show_waitlist=show_waitlist)


@app.route("/event/<int:event_id>/attendees")
def attendees(event_id):
    db = get_db()
    event = find_event(db, event_id)
    if event is None:
        abort(404)
    people = db.execute(
        "SELECT * FROM registrations WHERE event_id = ? ORDER BY reg_id",
        (event_id,),
    ).fetchall()
    waiting = db.execute(
        "SELECT * FROM waiting_list WHERE event_id = ? ORDER BY wait_id",
        (event_id,),
    ).fetchall()
    return render_template("attendees.html", event=event, people=people,
                           waiting=waiting)


@app.route("/cancel", methods=["GET", "POST"])
def cancel():
    form = {"reg_no": request.args.get("reg_no", ""),
            "roll_no": request.args.get("roll_no", "")}
    if request.method == "POST":
        form["reg_no"] = request.form.get("reg_no", "")
        form["roll_no"] = request.form.get("roll_no", "")
        try:
            reg_id = clean_reg_no(form["reg_no"])
            roll = clean_roll_no(form["roll_no"])
            reg, moved = cancel_registration(get_db(), reg_id, roll)
            flash(f"Registration no. {reg_id} for {reg['event_name']} is "
                  "cancelled. The seat is free again.", "success")
            for person, new_reg in moved:
                flash(f"The free seat went to {person} from the waiting list "
                      f"(registration no. {new_reg}).", "info")
            return redirect(url_for("home"))
        except ActionRefused as e:
            flash(str(e), "error")
    return render_template("cancel.html", form=form)


@app.route("/my", methods=["GET", "POST"])
def my_registrations():
    roll_text = request.values.get("roll_no", "")
    regs, waits, roll = [], [], None
    if roll_text:
        try:
            roll = clean_roll_no(roll_text)
            db = get_db()
            regs = db.execute(
                "SELECT r.*, e.name AS event_name, e.event_date "
                "FROM registrations r JOIN events e ON e.event_id = r.event_id "
                "WHERE r.roll_no = ? ORDER BY e.event_date",
                (roll,),
            ).fetchall()
            waits = db.execute(
                "SELECT w.*, e.name AS event_name, e.event_date, "
                "  (SELECT COUNT(*) FROM waiting_list w2 "
                "   WHERE w2.event_id = w.event_id AND w2.wait_id <= w.wait_id)"
                "  AS position "
                "FROM waiting_list w JOIN events e ON e.event_id = w.event_id "
                "WHERE w.roll_no = ? ORDER BY e.event_date",
                (roll,),
            ).fetchall()
        except ActionRefused as e:
            flash(str(e), "error")
            roll = None
    return render_template("my.html", roll=roll, roll_text=roll_text,
                           regs=regs, waits=waits)


@app.route("/waitlist/leave", methods=["POST"])
def leave_waitlist():
    roll_text = request.form.get("roll_no", "")
    try:
        roll = clean_roll_no(roll_text)
        wait_id = clean_reg_no(request.form.get("wait_id", ""))
        leave_waiting_list(get_db(), wait_id, roll)
        flash("You have left the waiting list.", "success")
    except ActionRefused as e:
        flash(str(e), "error")
    return redirect(url_for("my_registrations", roll_no=roll_text))


@app.route("/summary")
def summary():
    db = get_db()
    # The summary is worked out with SQL: COUNT for each event, then
    # SUM and AVG for the totals at the bottom.
    rows = db.execute(
        "SELECT e.event_id, e.name, e.event_date, e.seats, e.registered, "
        "       COUNT(r.reg_id) AS reg_count "
        "FROM events e "
        "LEFT JOIN registrations r ON r.event_id = e.event_id "
        "GROUP BY e.event_id "
        "ORDER BY reg_count DESC, e.name"
    ).fetchall()
    totals = db.execute(
        "SELECT COUNT(*) AS events, "
        "       COALESCE(SUM(seats), 0) AS seats, "
        "       COALESCE(SUM(registered), 0) AS registered, "
        "       ROUND(COALESCE(AVG(registered), 0), 1) AS avg_per_event, "
        "       ROUND(COALESCE(AVG(registered * 100.0 / seats), 0), 1) AS avg_fill "
        "FROM events"
    ).fetchone()
    waiting = db.execute("SELECT COUNT(*) FROM waiting_list").fetchone()[0]
    return render_template("summary.html", rows=rows, totals=totals,
                           waiting=waiting)


# ---------------------------------------------------------------------------
# Manager pages
# ---------------------------------------------------------------------------

@app.route("/manager/login", methods=["GET", "POST"])
def manager_login():
    if session.get("is_manager"):
        return redirect(url_for("manager"))
    if request.method == "POST":
        if request.form.get("password", "") == MANAGER_PASSWORD:
            session["is_manager"] = True
            flash("Welcome, manager.", "success")
            return redirect(url_for("manager"))
        flash("Wrong password. Please try again.", "error")
    return render_template("manager_login.html")


@app.route("/manager/logout")
def manager_logout():
    session.pop("is_manager", None)
    flash("You have logged out.", "info")
    return redirect(url_for("home"))


@app.route("/manager")
@manager_required
def manager():
    return render_template("manager.html", events=all_events(get_db()),
                           form={}, today=date.today().isoformat())


@app.route("/manager/add", methods=["POST"])
@manager_required
def manager_add():
    db = get_db()
    form = {k: request.form.get(k, "") for k in ("name", "event_date", "seats")}
    try:
        name = clean_event_name(form["name"])
        event_date = clean_event_date(form["event_date"])
        seats = clean_seats(form["seats"])
        add_event(db, name, event_date, seats)
        flash(f"Event '{name}' added with {seats} seats.", "success")
        return redirect(url_for("manager"))
    except ActionRefused as e:
        flash(str(e), "error")
    # show the form again with what they typed
    return render_template("manager.html", events=all_events(db), form=form,
                           today=date.today().isoformat())


@app.route("/manager/event/<int:event_id>/seats", methods=["POST"])
@manager_required
def manager_seats(event_id):
    try:
        seats = clean_seats(request.form.get("seats", ""))
        event, moved = change_seats(get_db(), event_id, seats)
        flash(f"Seats for '{event['name']}' changed from {event['seats']} "
              f"to {seats}.", "success")
        for person, new_reg in moved:
            flash(f"{person} moved from the waiting list into a seat "
                  f"(registration no. {new_reg}).", "info")
    except ActionRefused as e:
        flash(str(e), "error")
    return redirect(url_for("manager"))


@app.route("/manager/event/<int:event_id>/delete", methods=["POST"])
@manager_required
def manager_delete(event_id):
    try:
        event = delete_event(get_db(), event_id)
        flash(f"Event '{event['name']}' deleted.", "success")
    except ActionRefused as e:
        flash(str(e), "error")
    return redirect(url_for("manager"))


# ---------------------------------------------------------------------------
# Friendly error pages - the app should never show a crash to the user
# ---------------------------------------------------------------------------

@app.errorhandler(404)
def not_found(error):
    return render_template("error.html", title="Page not found",
                           message="We could not find that page or event. "
                                   "It may have been deleted."), 404


@app.errorhandler(405)
def wrong_method(error):
    return render_template("error.html", title="Not allowed",
                           message="That action can only be done from the "
                                   "form on the page."), 405


@app.errorhandler(sqlite3.Error)
def database_error(error):
    app.logger.exception("Database error: %s", error)
    return render_template("error.html", title="Database problem",
                           message="Something went wrong while saving. "
                                   "Nothing was changed. Please try again."), 500


@app.errorhandler(500)
def server_error(error):
    return render_template("error.html", title="Something went wrong",
                           message="An unexpected problem happened. "
                                   "Please go back and try again."), 500


if __name__ == "__main__":
    init_db()
    print("Event Registration is running at http://127.0.0.1:5000")
    print(f"Manager password: {MANAGER_PASSWORD}")
    app.run(debug=False)
