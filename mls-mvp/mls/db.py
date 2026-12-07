"""SQLite storage for the prototype. The schema mirrors PRD section 12, so a
move to PostgreSQL is a driver change."""
import json, sqlite3, threading, time
from contextlib import contextmanager

from .config import DB_PATH

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
  id INTEGER PRIMARY KEY, name TEXT, client TEXT, claimant TEXT, date_of_injury TEXT,
  status TEXT, message TEXT, created_at REAL, output_path TEXT);
CREATE TABLE IF NOT EXISTS source_files (
  id INTEGER PRIMARY KEY, case_id INTEGER, file_name TEXT, path TEXT, page_count INTEGER, sha256 TEXT);
CREATE TABLE IF NOT EXISTS pages (
  id INTEGER PRIMARY KEY, file_id INTEGER, page_index INTEGER, page_label TEXT,
  has_text_layer INTEGER, ocr INTEGER, text TEXT, ocr_confidence REAL,
  low_conf_words TEXT, handwritten INTEGER, image_path TEXT, text_hash TEXT,
  UNIQUE(file_id, page_index));
CREATE TABLE IF NOT EXISTS reports (
  id INTEGER PRIMARY KEY, case_id INTEGER, file_id INTEGER, output_section TEXT, report_no INTEGER,
  report_type TEXT, doctor TEXT, service_date TEXT, start_page INTEGER, end_page INTEGER,
  boundary_confidence REAL, duplicate_of INTEGER, boundary_confirmed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS review_rows (
  id INTEGER PRIMARY KEY, report_id INTEGER, case_id INTEGER, rulebook_section TEXT, rule TEXT,
  extraction_complete INTEGER, incomplete_reason TEXT, output_total TEXT, output_summary TEXT,
  source_pages TEXT, flags TEXT, low_conf_words TEXT, edited_output TEXT,
  include_flag INTEGER DEFAULT 1, exclude_reason TEXT, review_complete INTEGER DEFAULT 0,
  reviewed_by TEXT, reviewed_at REAL, version INTEGER DEFAULT 1,
  rulebook_version TEXT, model_version TEXT, ord INTEGER);
CREATE TABLE IF NOT EXISTS edit_log (
  id INTEGER PRIMARY KEY, row_id INTEGER, field TEXT, old_value TEXT, new_value TEXT, user TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, ts REAL, user TEXT, case_id INTEGER, action TEXT, detail TEXT);
"""


def connect():
    con = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


@contextmanager
def tx():
    with _lock:
        con = connect()
        try:
            yield con
            con.commit()
        finally:
            con.close()


def init():
    with tx() as con:
        con.executescript(SCHEMA)


def rows(sql, args=()):
    con = connect()
    try:
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()


def one(sql, args=()):
    r = rows(sql, args)
    return r[0] if r else None


def audit(case_id, action, detail=None, user="agent"):
    with tx() as con:
        con.execute("INSERT INTO audit(ts,user,case_id,action,detail) VALUES(?,?,?,?,?)",
                    (time.time(), user, case_id, action, json.dumps(detail) if detail is not None else None))
