"""SQLite day-seven follow-ups for synthetic leads only. No email transport."""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import sqlite3
import sys

CAMPAIGN = "cold-day7-v1"
INBOX = "sandbox@revenueflow.invalid"


def utc(value):
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError("Use ISO 8601 timestamps with a time zone")
    return instant.astimezone(timezone.utc).isoformat(timespec="microseconds")


def contact(email):
    email = email.strip().lower()
    if not re.fullmatch(r"[a-z0-9._+-]+@[a-z0-9.-]+\.example", email):
        raise ValueError("This sandbox accepts only synthetic .example contacts")
    return hashlib.sha256(email.encode()).hexdigest()


@contextmanager
def transaction(path):
    # A reply and a tick take the same write lock. The first commit wins.
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS jobs(
            contact TEXT PRIMARY KEY, due TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('queued','cancelled','simulated')))""")
        db.execute("""CREATE TABLE IF NOT EXISTS stops(
            contact TEXT PRIMARY KEY, reason TEXT NOT NULL, at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS inbox(
            contact TEXT PRIMARY KEY REFERENCES jobs(contact), at TEXT NOT NULL,
            recipient TEXT NOT NULL, template TEXT NOT NULL)""")
        yield db


def enqueue(db, payload):
    delivery = payload["delivery"]
    if not (payload["success"] is True and payload["status"] == "demo_completed"
            and payload["tier"] == "cold" and payload["crm"]["status"] == "success"
            and delivery["mode"] == "demo" and delivery["consent"] is True
            and delivery["nurture_status"] == "pending_handoff"
            and delivery["campaign"] == CAMPAIGN):
        raise ValueError("Expected a successful, consented COLD demo handoff")
    key = contact(payload["lead"]["email"])
    due = utc(delivery["suggested_follow_up_at"])
    received = utc(delivery["received_at"])
    if datetime.fromisoformat(due) - datetime.fromisoformat(received) != timedelta(days=7):
        raise ValueError("Follow-up must be exactly seven days after intake")
    if db.execute("SELECT 1 FROM stops WHERE contact=?", (key,)).fetchone():
        return {"status": "suppressed"}
    cursor = db.execute("INSERT INTO jobs VALUES (?, ?, 'queued') ON CONFLICT DO NOTHING", (key, due))
    row = db.execute("SELECT status, due FROM jobs WHERE contact=?", (key,)).fetchone()
    return {**dict(row), "created": cursor.rowcount == 1}


def stop(db, email, reason, now):
    if reason not in {"reply", "unsubscribe"}:
        raise ValueError("Unsupported event")
    key = contact(email)
    # A later reply cannot erase an opt-out. Preserve the first timestamp for replays.
    db.execute("""INSERT INTO stops VALUES (?, ?, ?) ON CONFLICT(contact) DO UPDATE
        SET reason=excluded.reason, at=excluded.at
        WHERE stops.reason='reply' AND excluded.reason='unsubscribe'""", (key, reason, utc(now)))
    cursor = db.execute("UPDATE jobs SET status='cancelled' WHERE contact=? AND status='queued'", (key,))
    return {"cancelled": cursor.rowcount, "suppressed": True}


def tick(db, now):
    now = utc(now)
    due = db.execute("""SELECT contact FROM jobs WHERE status='queued' AND due<=?
        AND NOT EXISTS (SELECT 1 FROM stops WHERE stops.contact=jobs.contact)
        ORDER BY due, contact LIMIT 100""", (now,)).fetchall()
    for row in due:
        # SQLite is both the job store and the sandbox destination. Both writes roll back together.
        db.execute("INSERT INTO inbox VALUES (?, ?, ?, ?)", (row["contact"], now, INBOX, CAMPAIGN))
        db.execute("UPDATE jobs SET status='simulated' WHERE contact=?", (row["contact"],))
    return {"simulated": len(due)}


def snapshot(db):
    return {table: [dict(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY contact")]
            for table in ("jobs", "stops", "inbox")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="Dedicated sandbox SQLite file")
    parser.add_argument("--now", help="ISO 8601 clock for tick, reply and unsubscribe")
    parser.add_argument("action", choices=("enqueue", "tick", "reply", "unsubscribe", "show"))
    parser.add_argument("--email", help="Synthetic .example contact for a stop event")
    args = parser.parse_args()
    now = args.now or datetime.now(timezone.utc).isoformat()
    try:
        with transaction(args.db) as db:
            if args.action == "enqueue":
                result = enqueue(db, json.load(sys.stdin))
            elif args.action == "tick":
                result = tick(db, now)
            elif args.action == "show":
                result = snapshot(db)
            else:
                result = stop(db, args.email or "", args.action, now)
    except (ValueError, KeyError, AttributeError, TypeError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
