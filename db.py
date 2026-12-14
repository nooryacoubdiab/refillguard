import sqlite3
from contextlib import contextmanager
import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE, key TEXT, shelf_qty INTEGER, store_qty INTEGER,
  shelf_target INTEGER, incoming_qty INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS patients(id INTEGER PRIMARY KEY, code TEXT UNIQUE, phone TEXT);
CREATE TABLE IF NOT EXISTS dispensing(patient_id INTEGER, item_id INTEGER, date TEXT, packs INTEGER);
CREATE TABLE IF NOT EXISTS approvals(
  id INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT, qty INTEGER, supplier_id TEXT, rationale TEXT,
  evidence TEXT, status TEXT DEFAULT 'pending', created_at TEXT, decided_at TEXT, decided_by TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY AUTOINCREMENT, approval_id INTEGER, item TEXT, qty INTEGER, supplier_id TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, channel TEXT, recipient TEXT, text TEXT, status TEXT, created_at TEXT);
"""


@contextmanager
def conn():
    c = sqlite3.connect(config.DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with conn() as c:
        c.executescript(SCHEMA)


def reset():
    if config.DB_PATH.exists():
        config.DB_PATH.unlink()
    init()
