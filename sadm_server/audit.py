"""Bounded local action history. Never serialize requests or directory objects."""
from contextlib import closing
from datetime import datetime, timezone
import logging
from pathlib import Path
import sqlite3

DB = Path("/var/lib/samba-ad-manager/history.sqlite3")


def connect():
    db = sqlite3.connect(DB, timeout=3)
    db.execute("""CREATE TABLE IF NOT EXISTS operations (
        id INTEGER PRIMARY KEY, created TEXT NOT NULL, actor TEXT NOT NULL,
        area TEXT NOT NULL, operation TEXT NOT NULL, target TEXT NOT NULL, outcome TEXT NOT NULL)""")
    return db


def record(actor, area, operation, target, outcome):
    try:
        with closing(connect()) as db, db:
            db.execute("INSERT INTO operations(created,actor,area,operation,target,outcome) VALUES (?,?,?,?,?,?)",
                       (datetime.now(timezone.utc).isoformat(), actor, area, operation, str(target or ""), outcome))
            db.execute("DELETE FROM operations WHERE id <= (SELECT max(id) - 2000 FROM operations)")
    except sqlite3.Error:
        logging.warning("SADM operation history unavailable")


def recent(area=None):
    try:
        with closing(connect()) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                "SELECT * FROM operations WHERE (? IS NULL OR area=?) ORDER BY id DESC LIMIT 300", (area, area))]
    except sqlite3.Error:
        return None
