"""Pattern 4 jobs in the chat (kai_packages.py, kai_intent.py), kept in SQLite so they survive a restart.

The same file as the chat's jobs (kai_client.py, KAI_JOBS_DB), in its own table. Each row belongs to
the traveler who started it and expires after an hour. A job that was still running when the app
stopped will not finish, so on start it is marked as an error and the page says so.
"""
import json
import os
import sqlite3
import threading
import time

JOBS_DB = os.getenv("KAI_JOBS_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "kai_jobs.sqlite"))
KEEP_S = 3600
RESTARTED = "The server restarted; please try again."
_lock = threading.Lock()


def _db():
    conn = sqlite3.connect(JOBS_DB, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _init():
    with _lock, _db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS pattern4_jobs (job_id TEXT PRIMARY KEY, traveler_id TEXT NOT NULL,
                     kind TEXT NOT NULL, created REAL NOT NULL, data TEXT NOT NULL)""")
        c.execute("CREATE INDEX IF NOT EXISTS pattern4_jobs_traveler ON pattern4_jobs (traveler_id)")
        c.execute("DELETE FROM pattern4_jobs WHERE created < ?", (time.time() - KEEP_S,))
        for job_id, data in c.execute("SELECT job_id, data FROM pattern4_jobs").fetchall():
            d = json.loads(data)
            if d.get("status") == "pending":
                d.update(status="error", error=RESTARTED)
                c.execute("UPDATE pattern4_jobs SET data = ? WHERE job_id = ?", (json.dumps(d), job_id))


_init()


def put(job_id, traveler_id, kind, data):
    now = time.time()
    with _lock, _db() as c:
        c.execute("DELETE FROM pattern4_jobs WHERE created < ?", (now - KEEP_S,))
        c.execute("INSERT INTO pattern4_jobs (job_id, traveler_id, kind, created, data) VALUES (?, ?, ?, ?, ?)",
                  (job_id, traveler_id, kind, now, json.dumps(data, default=str)))


def update(job_id, **fields):
    with _lock, _db() as c:
        row = c.execute("SELECT data FROM pattern4_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row:
            data = {**json.loads(row[0]), **fields}
            c.execute("UPDATE pattern4_jobs SET data = ? WHERE job_id = ?", (json.dumps(data, default=str), job_id))


def get(job_id, traveler_id, kind):
    """The job's data, only for its traveler and only within the hour; None otherwise."""
    with _lock, _db() as c:
        row = c.execute("SELECT data FROM pattern4_jobs WHERE job_id = ? AND traveler_id = ? AND kind = ? AND created >= ?",
                        (job_id, traveler_id, kind, time.time() - KEEP_S)).fetchone()
    return json.loads(row[0]) if row else None


def take(job_id, traveler_id, kind):
    """Like get(), and removes the row, so it is used once (a draft that is saved)."""
    with _lock, _db() as c:
        row = c.execute("SELECT data FROM pattern4_jobs WHERE job_id = ? AND traveler_id = ? AND kind = ? AND created >= ?",
                        (job_id, traveler_id, kind, time.time() - KEEP_S)).fetchone()
        # the DELETE decides: if another worker took it first, nothing is deleted here
        if not row or c.execute("DELETE FROM pattern4_jobs WHERE job_id = ?", (job_id,)).rowcount != 1:
            return None
    return json.loads(row[0])


def delete_traveler(traveler_id):
    """Delete my data: this traveler's Pattern 4 jobs and drafts (their trip requests and answers)."""
    with _lock, _db() as c:
        return c.execute("DELETE FROM pattern4_jobs WHERE traveler_id = ?", (traveler_id,)).rowcount
