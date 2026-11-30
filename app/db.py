"""Baza SQLite: jedno połączenie na żądanie, zapisy w transakcjach."""
import os
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).parent.parent

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    login         TEXT NOT NULL,
    login_key     TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    is_admin      INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
    active        INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS commodities (
    id       INTEGER PRIMARY KEY,
    name     TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    active   INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
);
CREATE TABLE IF NOT EXISTS sections (
    id          INTEGER PRIMARY KEY,
    code        TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bins (
    id           INTEGER PRIMARY KEY,
    section_id   INTEGER NOT NULL REFERENCES sections(id),
    name         TEXT NOT NULL,
    name_key     TEXT NOT NULL,
    commodity_id INTEGER REFERENCES commodities(id),
    active       INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    UNIQUE (section_id, name_key)
);
"""

SECTIONS = [
    ("H1", "Wjazd z przodu i z tyłu"),
    ("H2A", "Za płytami betonowymi, wjazd tylko z przodu"),
    ("H2B", "Wjazd z przodu i z tyłu"),
]
COMMODITIES = ["Pszenica", "Żyto", "Owies", "Pszenżyto"]


def text_key(text: str) -> str:
    """Klucz do porównań. NOCASE w SQLite nie obejmuje polskich liter."""
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def _seed(conn) -> None:
    """Dane początkowe wpisywane tylko raz, potem rządzą zmiany z panelu."""
    with transaction(conn):
        if conn.execute("PRAGMA user_version").fetchone()[0] >= 1:
            return
        conn.executemany("INSERT INTO sections (code, description) VALUES (?, ?)", SECTIONS)
        conn.executemany(
            "INSERT INTO commodities (name, name_key) VALUES (?, ?)", [(n, text_key(n)) for n in COMMODITIES]
        )
        conn.execute("PRAGMA user_version = 1")


def db_path() -> Path:
    return Path(os.environ.get("MAGAZYN_DB") or ROOT / "data" / "magazyn.db")


def connect() -> sqlite3.Connection:
    # FastAPI może obsłużyć jedno żądanie w kilku wątkach, ale nigdy równocześnie.
    conn = sqlite3.connect(db_path(), isolation_level=None, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init() -> None:
    path = db_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _seed(conn)
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def get_db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
