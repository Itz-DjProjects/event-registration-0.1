"""
End-to-end checks for ETHOS event registration. Uses a throwaway database.

Run:  .venv/bin/python tests/test_flows.py
"""
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
os.environ["ETHOS_DB"] = os.path.join(TMP, "test.db")
os.environ["ETHOS_STATE_DIR"] = TMP          # test log + key stay out of the project folder
os.environ.setdefault("ETHOS_ADMIN_PASSWORD", "admin12345")
sys.path.insert(0, ROOT)

import app as A  # noqa: E402  (creates + seeds the test database)
import core      # noqa: E402

passed = 0


def check(cond, label):
    global passed
    if not cond:
        raise SystemExit(f"FAIL: {label}")
    passed += 1
    print(f"  ok  {label}")


def token(client, path="/"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def post(client, path, data, page=None):
    data = dict(data, csrf_token=token(client, page or "/"))
    return client.post(path, data=data, follow_redirects=True)


def text(resp):
    return resp.get_data(as_text=True)


def register(client, slug, name, roll, action="register"):
    return post(client, f"/event/{slug}/register",
                {"student_name": name, "roll_no": roll, "action": action}, f"/event/{slug}")


def reg_no(resp):
    m = re.search(r"<b>#(\d+)</b>", text(resp))
    return int(m.group(1)) if m else None


def counts(slug):
    """(seats, stored counter, confirmed rows, waiting rows)"""
    db = core.connect()
    ev = db.execute("SELECT event_id, seats, registered FROM events WHERE slug = ?", (slug,)).fetchone()
    conf = db.execute("SELECT COUNT(*) FROM registrations WHERE event_id = ? AND status = 'confirmed'",
                      (ev["event_id"],)).fetchone()[0]
    wait = db.execute("SELECT COUNT(*) FROM registrations WHERE event_id = ? AND status = 'waiting'",
                      (ev["event_id"],)).fetchone()[0]
    db.close()
    return ev["seats"], ev["registered"], conf, wait


def set_seats(slug, n):
    db = core.connect()
    db.execute("UPDATE events SET seats = ? WHERE slug = ?", (n, slug))
    db.close()


def cancel(client, reg_id, roll):
    return post(client, "/cancel", {"reg_id": reg_id, "roll_no": roll, "action": "cancel"}, "/cancel")


student = A.app.test_client()

print("Public pages")
for path in ["/", "/events", "/events/business", "/events/cultural", "/events/sports",
             "/events/experiences", "/event/brandbaazi", "/event/chess", "/schedule",
             "/schedule?category=sports", "/summary", "/cancel", "/team", "/signin",
             "/api/events", "/api/events/chess", "/api/summary"]:
    check(student.get(path).status_code == 200, f"GET {path} -> 200")
check(student.get("/event/does-not-exist").status_code == 404, "unknown event -> 404")
check(len(student.get("/api/events").get_json()) == 28, "28 seeded events")
home = text(student.get("/"))
check("gallery" not in home.lower() and "sponsor" not in home.lower(), "no gallery / sponsors sections")

print("Security")
r = student.post("/event/chess/register", data={"student_name": "X Y", "roll_no": "ABC123"})
check(r.status_code == 400, "POST without CSRF token is refused")
check(student.get("/admin").status_code == 302, "manager pages need sign-in")
r = post(student, "/signin?next=//evil.example", {"email": "nobody@x.io", "password": "bad"}, "/signin")
check("Wrong email or password" in text(r), "wrong password refused")

print("Demo: fill an event, refusal, cancel, register again")
set_seats("chess", 2)
r1 = register(student, "chess", "Asha Menon", "MBA23001")
check("You&#39;re in!" in text(r1) and reg_no(r1), "student 1 registered and got a number")
r2 = register(student, "chess", "Ben Thomas", "MBA23002")
check(reg_no(r2) == reg_no(r1) + 1, "student 2 registered, next number")
check(counts("chess") == (2, 2, 2, 0), "event is now full (2/2)")
r3 = register(student, "chess", "Cara Paul", "MBA23003")
check(r3.status_code == 409 and "is full" in text(r3), "student 3 refused: event full")
check(counts("chess") == (2, 2, 2, 0), "counter never went above seats")
r = cancel(student, reg_no(r1), "MBA23001")
check("cancelled your registration" in text(r), "student 1 cancels")
check(counts("chess") == (2, 1, 1, 0), "seat freed: 1/2")
r3 = register(student, "chess", "Cara Paul", "MBA23003")
check(reg_no(r3) and counts("chess") == (2, 2, 2, 0), "student 3 registers again and gets the seat")

print("One student, one registration per event")
r = register(student, "chess", "Ben Thomas", "mba 23002")
check("already registered" in text(r), "same roll number refused (case and spaces ignored)")
check(counts("chess")[1] == 2, "counter unchanged after refusal")
r = register(student, "open-mic", "Ben Thomas", "MBA23002")
check(reg_no(r), "same student can still register for a different event")
r = register(student, "open-mic", "B", "!!")
check("can only have letters" in text(r) or "Roll number should be" in text(r), "bad input gives a friendly message")

print("Cancel frees the seat once only")
r = cancel(student, reg_no(r2), "WRONG999")
check("No registration matches" in text(r) and counts("chess")[1] == 2, "wrong roll number cannot cancel")
r = cancel(student, reg_no(r2), "MBA23002")
check(counts("chess") == (2, 1, 1, 0), "cancel frees one seat")
r = cancel(student, reg_no(r2), "MBA23002")
check("No registration matches" in text(r) and counts("chess") == (2, 1, 1, 0), "second cancel frees nothing")
db = core.connect()
try:
    core.cancel(db, reg_no(r2))
    check(False, "manager double cancel refused")
except core.ActionRefused:
    check(counts("chess") == (2, 1, 1, 0), "double cancel from code path also refused")
db.close()

print("Waiting list")
register(student, "chess", "Dev Rao", "MBA23004")
check(counts("chess") == (2, 2, 2, 0), "full again")
rw = register(student, "chess", "Esha Jain", "MBA23005", action="waitlist")
check("waiting list" in text(rw).lower() and counts("chess") == (2, 2, 2, 1), "student joins waiting list")
wait_no = reg_no(rw)
r = register(student, "chess", "Esha Jain", "MBA23005", action="waitlist")
check("already on the waiting list" in text(r), "cannot join the same waiting list twice")
r = post(student, "/cancel", {"reg_id": wait_no, "roll_no": "MBA23005", "action": "find"}, "/cancel")
check("Waiting · no. 1" in text(r), "status page shows waiting position")
r = cancel(student, reg_no(r3), "MBA23003")
check(counts("chess") == (2, 2, 2, 0), "cancel moves first waiting student into the seat (same commit)")
r = post(student, "/cancel", {"reg_id": wait_no, "roll_no": "MBA23005", "action": "find"}, "/cancel")
check("Seat confirmed" in text(r), "promoted student keeps the same registration number")
rw2 = register(student, "chess", "Farah Khan", "MBA23006", action="waitlist")
check(counts("chess") == (2, 2, 2, 1), "another student waiting")
cancel(student, reg_no(rw2), "MBA23006")
check(counts("chess") == (2, 2, 2, 0), "leaving the waiting list does not touch the seat count")

print("Who is registered")
page = text(student.get("/event/chess"))
check("Dev Rao" in page and "Esha Jain" in page and "Asha Menon" not in page,
      "event page lists exactly the registered students")
people = student.get("/api/events/chess").get_json()["registered_students"]
check(sorted(p["roll_no"] for p in people) == ["MBA23004", "MBA23005"], "API lists them too")

print("The database refuses overbooking by itself")
db = core.connect()
try:
    db.execute("UPDATE events SET registered = seats + 1 WHERE slug = 'chess'")
    check(False, "CHECK constraint")
except sqlite3.IntegrityError:
    check(True, "CHECK (registered <= seats) blocks a direct overbooking")
try:
    ev = core.event_by_slug(db, "chess")
    db.execute("INSERT INTO registrations (event_id, student_name, roll_no, status, registered_at) "
               "VALUES (?, 'Dup', 'MBA23004', 'confirmed', 'now')", (ev["event_id"],))
    check(False, "UNIQUE constraint")
except sqlite3.IntegrityError:
    check(True, "UNIQUE (event_id, roll_no) blocks a duplicate row")
db.close()

print("Many students at the same moment")
set_seats("badminton", 5)
bid = core.event_by_slug(core.connect(), "badminton")["event_id"]
results = []


def try_register(i):
    db = core.connect()
    try:
        core.register(db, bid, "Racer Number", f"RACE{i:03d}")
        results.append("ok")
    except core.EventFull:
        results.append("full")
    finally:
        db.close()


threads = [threading.Thread(target=try_register, args=(i,)) for i in range(20)]
for t in threads:
    t.start()
for t in threads:
    t.join()
check(results.count("ok") == 5 and results.count("full") == 15, "20 at once, 5 seats: exactly 5 get in")
check(counts("badminton") == (5, 5, 5, 0), "counter and rows agree: 5/5")

print("Fest timeline")
check(core.site_settings()["dates_label"] == "13–16 January 2027", "fest dates label")
check([n for n, _ in core.fest_days()] == [1, 2, 3, 4], "four fest days")
db = core.connect()
undated = db.execute("SELECT COUNT(*) FROM events WHERE event_date IS NULL OR start_time IS NULL").fetchone()[0]
outside = db.execute("SELECT COUNT(*) FROM events WHERE event_date NOT BETWEEN '2027-01-13' AND '2027-01-16' "
                     "OR end_time <= start_time").fetchone()[0]
db.close()
check(undated == 0 and outside == 0, "every event has a day and time inside the fest")
sched = text(student.get("/schedule"))
check(all(f"Day {n}" in sched for n in (1, 2, 3, 4)) and "Time TBA" not in sched, "schedule shows all four days")
check(sched.index("CRICKET") < sched.index("KEYNOTE SESSION") < sched.index("OPEN MIC"),
      "schedule is sorted by start time")
check("13–16 January 2027" in text(student.get("/")), "home page shows the fest dates")

print("Manager")
mgr = A.app.test_client()
r = post(mgr, "/signin", {"email": "admin@ethos.local", "password": "admin12345"}, "/signin")
check("Manage events" in text(r), "manager signs in")
r = post(mgr, "/admin/events/new", {"name": "Case Sprint", "category": "business",
                                    "event_date": "", "seats": "10", "is_open": "1"})
check("Please pick the event date" in text(r), "add event needs a date")
r = post(mgr, "/admin/events/new", {"name": "Case Sprint", "category": "business",
                                    "event_date": "2027-01-22", "seats": "3", "is_open": "1"})
check("Pick a date during the fest: 13–16 January 2027" in text(r), "date outside the fest is refused")
r = post(mgr, "/admin/events/new", {"name": "Case Sprint", "category": "business", "event_date": "2027-01-14",
                                    "start_time": "15:00", "end_time": "14:00", "seats": "3", "is_open": "1"})
check("end time must be after the start time" in text(r), "end time before start time is refused")
r = post(mgr, "/admin/events/new", {"name": "Case Sprint", "category": "business", "event_date": "2027-01-14",
                                    "start_time": "14:00", "end_time": "16:30", "seats": "3", "is_open": "1"})
check("Saved CASE SPRINT" in text(r), "manager adds an event (name, day, time, seats)")
check(student.get("/event/case-sprint").status_code == 200, "new event page is live")
page = text(student.get("/event/case-sprint"))
check("Day 2" in page and "Thursday, 14 January 2027" in page and "2:00 PM – 4:30 PM" in page,
      "event page shows day, date and time")
check("Edit event" not in page, "students do not see the edit button")
check("Edit event" in text(mgr.get("/event/case-sprint")), "managers see an edit button on the event page")
check(text(mgr.get("/schedule")).count("slot-edit") >= 28, "managers get an edit link on every schedule row")
sprint = core.event_by_slug(core.connect(), "case-sprint")["event_id"]
for i in range(3):
    register(student, "case-sprint", "Sprinter One", f"SPR00{i}")
register(student, "case-sprint", "Waiting One", "SPR010", action="waitlist")
check(counts("case-sprint") == (3, 3, 3, 1), "new event full with one waiting")
r = post(mgr, f"/admin/events/{sprint}/seats", {"seats": "2"})
check("cannot go below 3" in text(r) and counts("case-sprint")[0] == 3, "seats cannot drop below registered")
r = post(mgr, f"/admin/events/{sprint}/seats", {"seats": "5"})
check("now has 5 seats" in text(r) and "moved from the waiting list" in text(r), "manager raises seats")
check(counts("case-sprint") == (5, 4, 4, 0), "extra seat went to the waiting student first")
r = post(mgr, f"/admin/events/{sprint}/delete", {})
check("Cannot delete" in text(r), "event with registrations cannot be deleted")
r = post(mgr, "/admin/events/new", {"name": "Empty Event", "category": "sports",
                                    "event_date": "2027-01-15", "seats": "20", "is_open": "1"})
empty = core.event_by_slug(core.connect(), "empty-event")["event_id"]
r = post(mgr, f"/admin/events/{empty}/delete", {})
check("Deleted EMPTY EVENT" in text(r) and student.get("/event/empty-event").status_code == 404,
      "event with no registrations is deleted")
people = text(mgr.get(f"/admin/events/{sprint}/registrations"))
check(people.count("SPR0") == 4, "manager sees who is registered")
rid = int(re.search(r"/admin/registrations/(\d+)/cancel", people).group(1))
r = post(mgr, f"/admin/registrations/{rid}/cancel", {})
check("Cancelled registration" in text(r) and counts("case-sprint")[1] == 3, "manager cancels a registration")
csv = text(mgr.get(f"/admin/events/{sprint}/registrations.csv")).lstrip("\ufeff")
check(csv.startswith("reg_no,student_name,roll_no") and "SPR010" in csv, "CSV export")
post(mgr, "/admin/announcements", {"title": "Case brief released", "body": "Check the event page."})
check("Case brief released" in text(student.get("/")), "announcement shows on home page")

print("Manager accounts")
for path in ("/admin/managers",):
    r = student.get(path)
    check(r.status_code == 302 and "/signin" in r.headers["Location"], f"{path} needs a manager")
for path in ("/admin/managers/1/remove", "/admin/password"):
    r = student.post(path, data={"csrf_token": token(student, "/signin")})
    check(r.status_code == 302 and "/signin" in r.headers["Location"], f"POST {path} needs a manager")
check("Managers" in text(mgr.get("/admin/managers")), "managers page lists accounts")
r = post(mgr, "/admin/managers", {"name": "Neha Gupta", "email": "Neha@Ethos.local", "password": "short"},
         "/admin/managers")
check("at least 8 characters" in text(r), "short password refused")
r = post(mgr, "/admin/managers", {"name": "Neha Gupta", "email": "Neha@Ethos.local", "password": "neha-pass-1"},
         "/admin/managers")
check("Added Neha Gupta" in text(r), "manager adds another manager")
r = post(mgr, "/admin/managers", {"name": "Neha Again", "email": "neha@ethos.local", "password": "another-pass"},
         "/admin/managers")
check("already a manager" in text(r), "duplicate manager email refused (case ignored)")
neha = A.app.test_client()
r = post(neha, "/signin", {"email": "neha@ethos.local", "password": "neha-pass-1"}, "/signin")
check("Manage events" in text(r), "new manager can sign in")
db = core.connect()
admin_id = db.execute("SELECT user_id FROM users WHERE email = 'admin@ethos.local'").fetchone()[0]
neha_id = db.execute("SELECT user_id FROM users WHERE email = 'neha@ethos.local'").fetchone()[0]
db.close()
r = post(neha, f"/admin/managers/{neha_id}/remove", {}, "/admin/managers")
check("cannot remove your own account" in text(r), "removing yourself is refused")
try:
    core.remove_manager(core.connect(), admin_id, current_id=-1)
    core.remove_manager(core.connect(), neha_id, current_id=-1)
    check(False, "last manager protected")
except core.ActionRefused as e:
    check("last manager" in str(e), "the last manager cannot be removed")
# put the admin back for the rest of the run
core.add_manager(core.connect(), "ETHOS Manager", "admin@ethos.local", "admin12345")
mgr = A.app.test_client()
post(mgr, "/signin", {"email": "admin@ethos.local", "password": "admin12345"}, "/signin")
r = post(mgr, f"/admin/managers/{neha_id}/remove", {}, "/admin/managers")
check("Removed Neha Gupta" in text(r), "manager removes another manager")
r = neha.get("/admin")
check(r.status_code == 302 and "/signin" in r.headers["Location"], "removed manager loses access at once")
r = post(mgr, "/admin/password", {"current_password": "wrong", "new_password": "new-pass-123"}, "/admin/managers")
check("current password is not right" in text(r), "password change needs the current password")
r = post(mgr, "/admin/password", {"current_password": "admin12345", "new_password": "new-pass-123"},
         "/admin/managers")
check("password has been changed" in text(r), "password changed")
fresh = A.app.test_client()
r = post(fresh, "/signin", {"email": "admin@ethos.local", "password": "admin12345"}, "/signin")
check("Wrong email or password" in text(r), "old password no longer works")
r = post(fresh, "/signin", {"email": "admin@ethos.local", "password": "new-pass-123"}, "/signin")
check("Manage events" in text(r), "new password works")

print("Summary page")
summary = {row["event"]: row for row in student.get("/api/summary").get_json()}
check(summary["CHESS"]["registrations"] == 2 and summary["CASE SPRINT"]["registrations"] == 3,
      "registrations per event are right")
check(summary["BADMINTON"]["registrations"] == 5 and summary["BRANDBAAZI"]["registrations"] == 0,
      "full and empty events are right")
db = core.connect()
bad = db.execute("SELECT COUNT(*) FROM events e WHERE e.registered != (SELECT COUNT(*) FROM registrations r "
                 "WHERE r.event_id = e.event_id AND r.status = 'confirmed')").fetchone()[0]
over = db.execute("SELECT COUNT(*) FROM events WHERE registered > seats").fetchone()[0]
db.close()
check(bad == 0 and over == 0, "every counter matches its rows and none is over its seats")
page = text(student.get("/summary"))
check("CASE SPRINT" in page and "Registrations" in page, "summary page renders the table")

print("Exception handling")
# Input checks: every bad input becomes a message, never a crash.
for name, roll, expect in [("", "MBA1", "enter the name"), ("Riya2", "MBA101", "only have letters"),
                           ("Riya", "", "enter your roll number"), ("Riya", "AB", "3 to 20"),
                           ("Riya", "MBA#1", "3 to 20"), ("R" * 60, "MBA102", "too long")]:
    try:
        core.register(core.connect(), 1, name, roll)
        check(False, f"bad input refused: {name[:10]!r} / {roll!r}")
    except core.ActionRefused as e:
        check(expect in str(e), f"bad input refused with a message: {name[:10]!r} / {roll!r}")
r = register(student, "brandbaazi", "José Núñez", "MBA555")
check("Registration confirmed" in text(r), "names in any language are accepted")
for bad, expect in [("abc", "whole number"), ("0", "between"), ("", "enter the registration number")]:
    r = post(student, "/cancel", {"reg_id": bad, "roll_no": "MBA555", "action": "find"}, "/cancel")
    check(r.status_code == 200 and expect in text(r), f"cancel with reg. no. {bad!r} -> message")

# Database: a locked database gives a "try again" page, rolls back, and is logged.
core.LOCK_WAIT = 0.2
locker = core.connect()
locker.execute("BEGIN IMMEDIATE")
before = counts("brandbaazi")
r = register(student, "brandbaazi", "Lock Test", "MBA556")
check(r.status_code == 503 and "Nothing was saved" in text(r), "locked database -> 503 page, not a crash")
locker.execute("ROLLBACK")
locker.close()
core.LOCK_WAIT = 10
check(counts("brandbaazi") == before, "nothing half-saved while the database was locked")
log_file = os.path.join(A.STATE_DIR, "logs", "errors.log")
check(os.path.exists(log_file) and "database is locked" in open(log_file, encoding="utf-8").read(),
      "database error written to logs/errors.log")
check(student.get("/api/events/nope").get_json() == {"error": "not found"}, "API 404 is JSON")
check(mgr.get("/admin/events/99999999999999999999/edit").status_code == 404,
      "a huge id in the URL is a 404, not a crash")

# A failed step inside a transaction undoes the earlier steps.
db = core.connect()
seats_before = counts("brandbaazi")
try:
    with core.transaction(db):
        core.take_seat(db, db.execute("SELECT event_id FROM events WHERE slug='brandbaazi'").fetchone()[0])
        raise core.ActionRefused("stop half way")
except core.ActionRefused:
    pass
check(counts("brandbaazi") == seats_before and not db.in_transaction, "transaction rolls back on error")
db.close()

# Request limits and headers.
r = student.post("/cancel", data={"reg_id": "1", "roll_no": "x" * 70000})
check(r.status_code == 413, "a huge form is refused (413)")
r = student.get("/")
check(r.headers.get("X-Frame-Options") == "DENY", "security headers are sent")
r = student.post("/admin/events/1/delete", data={"csrf_token": token(student, "/cancel")})
check(r.status_code == 302 and "next=" not in r.headers["Location"], "signed-out POST goes to sign-in")

# Search treats % and _ as plain text.
check(student.get("/api/events?q=%25").get_json() == [], "search for % does not match everything")
check(all(row["waiting"] == 0 or row["waiting"] for row in student.get("/api/summary").get_json()),
      "summary never shows an empty value")

print("File handling")
data_dir = core.DATA_DIR
tmp = tempfile.mkdtemp()
core.DATA_DIR = tmp
try:
    core.load_events()
    check(False, "missing events.json")
except core.DataFileError as e:
    check("events.json is missing" in str(e), "missing data file -> clear message")
with open(os.path.join(tmp, "events.json"), "w", encoding="utf-8") as f:
    f.write('[{"slug": "x",}]')
try:
    core.load_events()
    check(False, "broken JSON")
except core.DataFileError as e:
    check("line 1" in str(e), "broken JSON -> message with the line number")
core.DATA_DIR = data_dir
with open(os.path.join(data_dir, "events.json"), encoding="utf-8") as f:
    good = f.read()
for broken, expect in [('"seats": 40', '"seats": 0'), ('"start": "12:00"', '"start": "25:00"'),
                       ('"category": "business"', '"category": "nope"')]:
    core.DATA_DIR = tmp
    with open(os.path.join(tmp, "events.json"), "w", encoding="utf-8") as f:
        f.write(good.replace(broken, expect, 1))
    shutil.copy(os.path.join(data_dir, "site.json"), os.path.join(tmp, "site.json"))
    try:
        core.load_events()
        check(False, f"bad value {expect}")
    except core.DataFileError as e:
        check("event 1" in str(e), f"bad value in events.json ({expect}) -> message names the event")
core.DATA_DIR = data_dir
try:
    core.read_text_file(os.path.join(core.BASE_DIR, "no-such-schema.sql"))
    check(False, "missing schema")
except core.DataFileError as e:
    check("is missing" in str(e), "missing schema.sql -> clear message")
csv_text = text(mgr.get(f"/admin/events/{sprint}/registrations.csv"))
check(csv_text.startswith("﻿"), "CSV opens as UTF-8 in Excel")

print(f"\nAll {passed} checks passed.")
