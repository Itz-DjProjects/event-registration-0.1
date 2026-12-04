"""
ETHOS - the annual Business, Cultural and Sports fest of
Indian Institute of Management Sambalpur (Flask + SQLite)

Start with:  python app.py   then open http://127.0.0.1:5000

Students (no account needed):
  - register for an event with name + roll number -> registration number
  - cancel with registration number + roll number
  - see who is registered for an event
  - join the waiting list of a full event
Managers (sign in):
  - add an event (name, date, seats), change the seats,
    delete an event that has no registrations
Summary page: number of registrations for each event.

The seat rules live in core.py.
"""

import csv
import io
import logging
import os
import secrets
import sqlite3
from datetime import datetime
from functools import wraps
from urllib.parse import urlparse

from flask import (Flask, Response, abort, flash, g, jsonify, redirect,
                   render_template, request, session, url_for)
from werkzeug.routing import IntegerConverter
from werkzeug.security import check_password_hash

import core
from core import ActionRefused, EventFull

# Static files live in public/static: Flask serves them at /static locally,
# and Vercel serves everything in public/ straight from its CDN.
app = Flask(__name__, static_folder="public/static", static_url_path="/static")


class IdConverter(IntegerConverter):
    """<id:...> in a URL: a whole number SQLite can store. Anything bigger is a
    plain 404 instead of an OverflowError from the database."""
    def __init__(self, url_map):
        super().__init__(url_map, min=1, max=2**63 - 1)


app.url_map.converters["id"] = IdConverter

# Writable folder for the secret key and the error log
# (/tmp on Vercel, where the project folder is read-only).
STATE_DIR = os.environ.get("ETHOS_STATE_DIR") or ("/tmp" if core.ON_VERCEL else core.BASE_DIR)


def setup_error_log():
    """Unexpected errors are also written to logs/errors.log for the managers."""
    try:
        folder = os.path.join(STATE_DIR, "logs")
        os.makedirs(folder, exist_ok=True)
        handler = logging.FileHandler(os.path.join(folder, "errors.log"), encoding="utf-8")
    except OSError:
        return                      # no writable folder: errors still go to the console
    handler.setLevel(logging.ERROR)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    app.logger.addHandler(handler)


def load_secret_key():
    """Use ETHOS_SECRET, else a random key saved in .secret_key (never in the code)."""
    if os.environ.get("ETHOS_SECRET"):
        return os.environ["ETHOS_SECRET"]
    path = os.path.join(STATE_DIR, ".secret_key")
    try:
        if not os.path.exists(path):
            with open(path, "w") as f:
                f.write(secrets.token_hex(32))
            os.chmod(path, 0o600)
        with open(path) as f:
            key = f.read().strip()
        if key:
            return key
    except OSError as e:
        app.logger.warning("Cannot use %s (%s); using a temporary key.", path, e)
    # Fallback: works, but sign-ins end when the app restarts.
    return secrets.token_hex(32)


setup_error_log()
app.secret_key = load_secret_key()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=core.ON_VERCEL,     # Vercel always serves HTTPS
    MAX_CONTENT_LENGTH=64 * 1024,             # forms here are tiny; refuse huge posts
)


# ---------------------------------------------------------------------------
# Per-request database + signed-in manager
# ---------------------------------------------------------------------------

def get_db():
    if "db" not in g:
        g.db = core.connect()
    return g.db


@app.teardown_appcontext
def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def current_manager():
    if "manager" not in g:
        uid = session.get("user_id")
        g.manager = (get_db().execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
                     if uid else None)
    return g.manager


def manager_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if current_manager() is None:
            flash("Managers only. Please sign in.", "info")
            # After signing in, come back to this page (only for pages, not form posts).
            back = request.full_path.rstrip("?") if request.method == "GET" else None
            return redirect(url_for("signin", next=back))
        return view(*args, **kwargs)
    return wrapper


def safe_next(target):
    """Only follow ?next= links inside this site."""
    if target and target.startswith("/") and not target.startswith("//") \
            and not urlparse(target).netloc:
        return target
    return None


# ---------------------------------------------------------------------------
# CSRF: every POST form carries a token tied to the session
# ---------------------------------------------------------------------------

def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


@app.before_request
def check_csrf():
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        if not sent or not secrets.compare_digest(sent, session.get("csrf", "")):
            abort(400, "Your form expired. Please go back, refresh the page and try again.")


# ---------------------------------------------------------------------------
# Template helpers
# ---------------------------------------------------------------------------

def date_label(ev, long=False):
    d = core.parse_date(ev["event_date"])
    if d is None:
        return "Date TBA"
    return d.strftime("%A, %d %B %Y") if long else d.strftime("%a, %d %b")


def clock(hhmm):
    """'14:30' -> '2:30 PM'."""
    t = datetime.strptime(hhmm, "%H:%M")
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def time_label(ev):
    """'10:00 AM – 1:00 PM', 'From 10:00 AM', or None while not set."""
    start, end = ev["start_time"], ev["end_time"]
    if not start:
        return None
    return f"{clock(start)} – {clock(end)}" if end else f"From {clock(start)}"


def day_no(ev):
    """1 for the first fest day, 2 for the second... None if outside or unset."""
    d = core.parse_date(ev["event_date"])
    for n, day in core.fest_days():
        if day == d:
            return n
    return None


def seats_left(ev):
    return ev["seats"] - ev["registered"]


def fill_pct(ev):
    return round(ev["registered"] * 100 / ev["seats"]) if ev["seats"] else 0


@app.context_processor
def inject_globals():
    try:
        db = get_db()
        first, last = core.fest_dates(db)
        manager = current_manager()
        contacts = db.execute("SELECT * FROM contacts ORDER BY sort").fetchall()
        nav_categories = core.categories(db)
    except sqlite3.Error:
        # The database is unavailable: still draw the page (e.g. the error page).
        first = last = manager = None
        contacts, nav_categories = [], []
    return {
        "csrf_token": csrf_token,
        "manager": manager,
        "fest": core.site_settings(),
        "site": core.site(),
        "contacts": contacts,
        "nav_categories": nav_categories,
        "date_label": date_label,
        "time_label": time_label,
        "day_no": day_no,
        "fest_days": core.fest_days(),
        "seats_left": seats_left,
        "fill_pct": fill_pct,
        "dates_set": first is not None,
        "fest_first": first,
        "fest_last": last,
        "year": core.now().year,
    }


# ---------------------------------------------------------------------------
# Public pages
# ---------------------------------------------------------------------------

@app.route("/")
def home():
    db = get_db()
    events = core.search_events(db)
    by_cat = {}
    for ev in events:
        by_cat.setdefault(ev["category_slug"], []).append(ev)
    # a few events from each vertical for the "featured" rail
    featured = [e for i in range(3) for evs in by_cat.values() for e in evs[i:i + 1]]
    # live seat board: the events filling up fastest
    board = sorted(events, key=lambda e: (-fill_pct(e), -e["registered"], e["sort"]))[:8]
    return render_template(
        "home.html",
        events=events,
        by_cat=by_cat,
        featured=featured[:10],
        board=board,
        totals=totals(db),
        categories=core.categories(db),
        faqs=db.execute("SELECT * FROM faqs ORDER BY sort").fetchall(),
        announcements=db.execute("SELECT * FROM announcements "
                                 "ORDER BY announcement_id DESC LIMIT 3").fetchall(),
        countdown=countdown_parts(db),
    )


def totals(db):
    return db.execute(
        "SELECT (SELECT COUNT(*) FROM events) AS events, "
        "  (SELECT COALESCE(SUM(seats), 0) FROM events) AS seats, "
        "  (SELECT COUNT(*) FROM registrations WHERE status = 'confirmed') AS registered, "
        "  (SELECT COUNT(*) FROM registrations WHERE status = 'waiting') AS waiting, "
        "  (SELECT COUNT(*) FROM events WHERE registered >= seats) AS full_events").fetchone()


def countdown_parts(db):
    """Numbers for the hero countdown (also painted by JS every second).
    Starts from the first event date; None while no dates are set."""
    first, last = core.fest_dates(db)
    if first is None:
        return None
    start = datetime.combine(first, datetime.min.time()).replace(hour=9)
    end = datetime.combine(last, datetime.min.time()).replace(hour=23, minute=59)
    now = core.now()
    state = "done" if now >= end else "live" if now >= start else "soon"
    secs = max(0, int((start - now).total_seconds()))
    d, secs = divmod(secs, 86400)
    h, secs = divmod(secs, 3600)
    m, s = divmod(secs, 60)
    # "+05:30" tells the browser these are Indian times, wherever the visitor is.
    return {"start": start.isoformat() + "+05:30", "end": end.isoformat() + "+05:30",
            "state": state, "d": d, "h": h, "m": m, "s": s}


@app.route("/events")
def events_index():
    db = get_db()
    return render_template("events_index.html", categories=core.categories(db),
                           events=core.search_events(db))


@app.route("/events/<slug>")
def category(slug):
    db = get_db()
    cat = core.category_by_slug(db, slug)
    if cat is None:
        abort(404)
    return render_template("category.html", category=cat,
                           events=core.search_events(db, category=slug))


def render_event(ev, form=None, offer_waitlist=False, status=200):
    db = get_db()
    return render_template(
        "event.html", ev=ev, form=form or {"student_name": "", "roll_no": ""},
        offer_waitlist=offer_waitlist,
        people=core.attendees(db, ev["event_id"]),
        waiting=core.attendees(db, ev["event_id"], "waiting")), status


@app.route("/event/<slug>")
def event_detail(slug):
    ev = core.event_by_slug(get_db(), slug)
    if ev is None:
        abort(404)
    return render_event(ev)


@app.route("/event/<slug>/register", methods=["GET", "POST"])
def register(slug):
    db = get_db()
    ev = core.event_by_slug(db, slug)
    if ev is None:
        abort(404)
    if request.method == "GET":
        return redirect(url_for("event_detail", slug=slug) + "#register")
    form = {"student_name": request.form.get("student_name", ""),
            "roll_no": request.form.get("roll_no", "")}
    wants_wait = request.form.get("action") == "waitlist"
    try:
        reg = core.register(db, ev["event_id"], form["student_name"], form["roll_no"], wants_wait)
    except EventFull as e:                 # no seat left -> offer the waiting list
        flash(str(e) + " You can join the waiting list below.", "error")
        return render_event(core.event_by_slug(db, slug) or abort(404), form,
                            offer_waitlist=True, status=409)
    except ActionRefused as e:             # bad input, duplicate, closed event...
        flash(str(e), "error")
        return render_event(core.event_by_slug(db, slug) or abort(404), form, status=400)
    return render_template("registered.html", ev=core.event_by_slug(db, slug), reg=reg)


@app.route("/cancel", methods=["GET", "POST"])
def cancel_page():
    """Students look up or cancel a registration with reg. no. + roll number."""
    db = get_db()
    form = {"reg_id": request.values.get("reg_id", ""), "roll_no": request.values.get("roll_no", "")}
    found = None
    if request.method == "POST":
        try:
            reg_id = core.clean_int(form["reg_id"], "registration number", 1)
            roll = core.clean_roll_no(form["roll_no"])
            if request.form.get("action") == "cancel":
                reg, moved = core.cancel(db, reg_id, roll)
                what = ("left the waiting list for" if reg["status"] == "waiting"
                        else "cancelled your registration for")
                flash(f"Done: you have {what} {reg['event_name']} (no. {reg_id}).", "success")
                if moved:
                    flash("Your seat went to the next student on the waiting list.", "info")
                return redirect(url_for("cancel_page"))
            found = core.lookup(db, reg_id, roll)
            if found is None:
                raise ActionRefused("No registration matches that number and roll number. "
                                    "It may already be cancelled.")
        except ActionRefused as e:
            flash(str(e), "error")
    return render_template("cancel.html", form=form, found=found)


@app.route("/summary")
def summary():
    db = get_db()
    return render_template("summary.html", rows=core.summary(db), totals=totals(db))


@app.route("/schedule")
def schedule():
    db = get_db()
    cat = request.args.get("category") or None
    q = (request.args.get("q") or "").strip()[:60] or None
    found = core.search_events(db, category=cat, q=q)
    groups = {}
    for ev in sorted(found, key=lambda e: (e["event_date"] or "9999", e["start_time"] or "~", e["name"])):
        groups.setdefault(ev["event_date"], []).append(ev)
    return render_template("schedule.html", groups=groups, cat=cat, q=q or "",
                           categories=core.categories(db), total=len(found))


@app.route("/team")
def team():
    rows = get_db().execute("SELECT * FROM team_members ORDER BY sort").fetchall()
    groups = {name: [] for name in core.site().get("committees", [])}
    for r in rows:
        groups.setdefault(r["role"], []).append(r)
    return render_template("team.html", groups=groups)


# ---------------------------------------------------------------------------
# Manager sign-in
# ---------------------------------------------------------------------------

@app.route("/signin", methods=["GET", "POST"])
def signin():
    if current_manager():
        return redirect(url_for("admin"))
    email = request.form.get("email", "")
    if request.method == "POST":
        user = get_db().execute("SELECT * FROM users WHERE email = ?",
                                (email.strip().lower(),)).fetchone()
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            session.clear()
            session["user_id"] = user["user_id"]
            flash(f"Welcome back, {user['name']}.", "success")
            return redirect(safe_next(request.args.get("next")) or url_for("admin"))
        flash("Wrong email or password.", "error")
    return render_template("signin.html", email=email)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have signed out.", "info")
    return redirect(url_for("home"))


# ---------------------------------------------------------------------------
# Manager panel
# ---------------------------------------------------------------------------

def flash_moved(moved):
    for r in moved:
        flash(f"{r['student_name']} ({r['roll_no']}) moved from the waiting list into "
              f"a seat (reg. no. {r['reg_id']}).", "info")


@app.route("/admin")
@manager_required
def admin():
    db = get_db()
    cat = request.args.get("category") or None
    return render_template("admin/index.html", totals=totals(db), cat=cat,
                           events=core.search_events(db, category=cat),
                           categories=core.categories(db))


def blank_event():
    return {c: "" for c in core.EVENT_COLUMNS} | {"seats": 60, "is_open": 1}


def read_event_form(form, db):
    name = core.clean_text(form.get("name"), "event name", 80).upper()
    cat = db.execute("SELECT category_id FROM categories WHERE slug = ?",
                     (form.get("category"),)).fetchone()
    if cat is None:
        raise ActionRefused("Please pick a vertical.")
    start, end = core.clean_times(form.get("start_time"), form.get("end_time"))
    return {
        "slug": core.clean_slug(name),
        "category_id": cat["category_id"],
        "name": name,
        "tagline": core.clean_text(form.get("tagline"), "tagline", 120, False),
        "description": (form.get("description") or "").strip()[:3000],
        "event_date": core.clean_date(form.get("event_date")),
        "start_time": start,
        "end_time": end,
        "venue": core.clean_text(form.get("venue"), "venue", 60, False),
        "seats": core.clean_int(form.get("seats"), "seats", 1, core.MAX_SEATS),
        "is_open": int(bool(form.get("is_open"))),
    }


@app.route("/admin/events/new", methods=["GET", "POST"])
@app.route("/admin/events/<id:event_id>/edit", methods=["GET", "POST"])
@manager_required
def admin_event_form(event_id=None):
    db = get_db()
    ev = core.find_event(db, event_id) if event_id else None
    if event_id and ev is None:
        abort(404)
    form = dict(ev) | {"category": ev["category_slug"]} if ev else blank_event()
    if request.method == "POST":
        form = request.form.to_dict() | {"is_open": request.form.get("is_open")}
        try:
            data = read_event_form(request.form, db)
            if ev:
                data["slug"] = ev["slug"]      # keep links to the event working
            _, moved = core.save_event(db, data, event_id)
            flash(f"Saved {data['name']}.", "success")
            flash_moved(moved)
            return redirect(url_for("admin"))
        except ActionRefused as e:
            flash(str(e), "error")
    return render_template("admin/event_form.html", ev=ev, form=form,
                           categories=core.categories(db))


@app.route("/admin/events/<id:event_id>/seats", methods=["POST"])
@manager_required
def admin_change_seats(event_id):
    try:
        ev, seats, moved = core.change_seats(get_db(), event_id, request.form.get("seats"))
        flash(f"{ev['name']} now has {seats} seats.", "success")
        flash_moved(moved)
    except ActionRefused as e:
        flash(str(e), "error")
    return redirect(safe_next(request.form.get("next")) or url_for("admin"))


@app.route("/admin/events/<id:event_id>/delete", methods=["POST"])
@manager_required
def admin_event_delete(event_id):
    try:
        ev = core.delete_event(get_db(), event_id)
        flash(f"Deleted {ev['name']}.", "success")
    except ActionRefused as e:
        flash(str(e), "error")
    return redirect(url_for("admin"))


@app.route("/admin/events/<id:event_id>/registrations")
@manager_required
def admin_registrations(event_id):
    db = get_db()
    ev = core.find_event(db, event_id)
    if ev is None:
        abort(404)
    return render_template("admin/registrations.html", ev=ev,
                           regs=core.attendees(db, event_id),
                           waiting=core.attendees(db, event_id, "waiting"))


@app.route("/admin/events/<id:event_id>/registrations.csv")
@manager_required
def admin_registrations_csv(event_id):
    db = get_db()
    ev = core.find_event(db, event_id)
    if ev is None:
        abort(404)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["reg_no", "student_name", "roll_no", "status", "registered_at"])

    def safe(v):
        # Stop spreadsheet apps treating a cell as a formula.
        v = str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
    rows = core.attendees(db, event_id) + core.attendees(db, event_id, "waiting")
    for r in rows:
        w.writerow([safe(r[k]) for k in ("reg_id", "student_name", "roll_no", "status",
                                         "registered_at")])
    # "﻿" (BOM) makes Excel open the file as UTF-8.
    return Response("﻿" + out.getvalue(), mimetype="text/csv", headers={
        "Content-Disposition": f"attachment; filename={ev['slug']}-registrations.csv"})


@app.route("/admin/registrations/<id:reg_id>/cancel", methods=["POST"])
@manager_required
def admin_cancel(reg_id):
    try:
        reg, moved = core.cancel(get_db(), reg_id)
        flash(f"Cancelled registration {reg_id} ({reg['student_name']}).", "success")
        flash_moved(moved)
        return redirect(url_for("admin_registrations", event_id=reg["event_id"]))
    except ActionRefused as e:
        flash(str(e), "error")
        return redirect(url_for("admin"))


@app.route("/admin/announcements", methods=["GET", "POST"])
@manager_required
def admin_announcements():
    db = get_db()
    if request.method == "POST":
        try:
            title = core.clean_text(request.form.get("title"), "title", 100)
            body = core.clean_text(request.form.get("body"), "message", 400, False)
            with core.transaction(db):
                db.execute("INSERT INTO announcements (title, body, created_at) VALUES (?, ?, ?)",
                           (title, body, core.now_text()))
            flash("Announcement published on the home page.", "success")
            return redirect(url_for("admin_announcements"))
        except ActionRefused as e:
            flash(str(e), "error")
    rows = db.execute("SELECT * FROM announcements ORDER BY announcement_id DESC").fetchall()
    return render_template("admin/announcements.html", rows=rows)


@app.route("/admin/announcements/<id:aid>/delete", methods=["POST"])
@manager_required
def admin_announcement_delete(aid):
    db = get_db()
    with core.transaction(db):
        gone = db.execute("DELETE FROM announcements WHERE announcement_id = ?", (aid,)).rowcount
    if gone:
        flash("Announcement removed.", "success")
    else:
        flash("That announcement was already removed.", "error")
    return redirect(url_for("admin_announcements"))


@app.route("/admin/managers", methods=["GET", "POST"])
@manager_required
def admin_managers():
    db = get_db()
    form = {"name": "", "email": ""}
    if request.method == "POST":
        form = {"name": request.form.get("name", ""), "email": request.form.get("email", "")}
        try:
            name = core.add_manager(db, form["name"], form["email"], request.form.get("password"))
            flash(f"Added {name}. They can sign in at /signin.", "success")
            return redirect(url_for("admin_managers"))
        except ActionRefused as e:
            flash(str(e), "error")
    return render_template("admin/managers.html", rows=core.managers(db), form=form)


@app.route("/admin/managers/<id:user_id>/remove", methods=["POST"])
@manager_required
def admin_manager_remove(user_id):
    try:
        name = core.remove_manager(get_db(), user_id, current_manager()["user_id"])
        flash(f"Removed {name}. They can no longer sign in.", "success")
    except ActionRefused as e:
        flash(str(e), "error")
    return redirect(url_for("admin_managers"))


@app.route("/admin/password", methods=["POST"])
@manager_required
def admin_password():
    try:
        core.change_password(get_db(), current_manager()["user_id"],
                             request.form.get("current_password"), request.form.get("new_password"))
        flash("Your password has been changed.", "success")
    except ActionRefused as e:
        flash(str(e), "error")
    return redirect(url_for("admin_managers"))


# ---------------------------------------------------------------------------
# JSON API (read-only)
# ---------------------------------------------------------------------------

def event_json(ev):
    return {
        "slug": ev["slug"], "name": ev["name"], "category": ev["category_slug"],
        "date": ev["event_date"], "start_time": ev["start_time"], "end_time": ev["end_time"],
        "time": time_label(ev), "venue": ev["venue"],
        "seats": ev["seats"], "registered": ev["registered"], "seats_left": seats_left(ev),
        "waiting": ev["waiting"], "is_open": bool(ev["is_open"]),
        "url": url_for("event_detail", slug=ev["slug"]),
    }


@app.route("/api/events")
def api_events():
    rows = core.search_events(get_db(), category=request.args.get("category") or None,
                              q=(request.args.get("q") or "").strip()[:60] or None)
    return jsonify([event_json(e) for e in rows])


@app.route("/api/events/<slug>")
def api_event(slug):
    db = get_db()
    ev = core.event_by_slug(db, slug)
    if ev is None:
        return jsonify(error="not found"), 404
    people = [{"student_name": r["student_name"], "roll_no": r["roll_no"]}
              for r in core.attendees(db, ev["event_id"])]
    return jsonify(event_json(ev) | {"description": ev["description"], "registered_students": people})


@app.route("/api/summary")
def api_summary():
    return jsonify([{"event": r["name"], "date": r["event_date"], "seats": r["seats"],
                     "registrations": r["registered"], "waiting": r["waiting"] or 0}
                    for r in core.summary(get_db())])


# ---------------------------------------------------------------------------
# Friendly error pages
# ---------------------------------------------------------------------------

ERROR_TITLES = {400: "Something went wrong", 403: "Managers only", 404: "Page not found",
                405: "Not allowed", 413: "Too much data", 500: "Server error",
                503: "Busy right now"}
ERROR_MESSAGES = {403: "This page is only for ETHOS managers.",
                  404: "We could not find that page or event.",
                  405: "That action is not allowed here.",
                  413: "That form sent far more data than expected.",
                  500: "Something broke on our side. Please try again.",
                  503: "The database is busy or unavailable. Nothing was saved. "
                       "Please try again in a moment."}


def show_error(code, message=None):
    if request.path.startswith("/api/"):
        return jsonify(error=ERROR_TITLES.get(code, "error")), code
    return render_template("error.html", title=ERROR_TITLES.get(code, "Error"),
                           message=message or ERROR_MESSAGES.get(code, "Please try again.")), code


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(405)
@app.errorhandler(413)
@app.errorhandler(500)
def error_page(error):
    code = getattr(error, "code", 500)
    # 400s carry their own message (e.g. "Your form expired...").
    return show_error(code, getattr(error, "description", None) if code == 400 else None)


@app.errorhandler(sqlite3.Error)
def database_error(error):
    """Locked or broken database: the transaction was rolled back, so say so
    plainly instead of showing a crash."""
    app.logger.error("Database error on %s %s: %r", request.method, request.path, error)
    return show_error(503)


@app.errorhandler(core.DataFileError)
def data_file_error(error):
    """site.json was edited while running and has a mistake. The page itself
    needs that file, so answer in plain text."""
    app.logger.error("Data file error: %s", error)
    return Response(f"ETHOS is being updated. Please try again shortly.\n\n{error}",
                    status=500, mimetype="text/plain")


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp


# Create / update the database when the app starts. A problem in schema.sql or
# data/*.json stops the app with one clear sentence.
try:
    core.init_db()
except core.DataFileError as e:
    raise SystemExit(f"ETHOS cannot start: {e}")

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
