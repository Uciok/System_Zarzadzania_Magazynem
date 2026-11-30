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
-- Operacja (korekta, przesunięcie) składa się z ruchów. Stan pola = suma jego ruchów.
CREATE TABLE IF NOT EXISTS operations (
    id         INTEGER PRIMARY KEY,
    form_key   TEXT NOT NULL UNIQUE,
    kind       TEXT NOT NULL,
    reason     TEXT NOT NULL,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS movements (
    id           INTEGER PRIMARY KEY,
    operation_id INTEGER NOT NULL REFERENCES operations(id),
    bin_id       INTEGER NOT NULL REFERENCES bins(id),
    commodity_id INTEGER NOT NULL REFERENCES commodities(id),
    kg           INTEGER NOT NULL CHECK (typeof(kg) = 'integer' AND kg <> 0)
);
CREATE INDEX IF NOT EXISTS movements_bin ON movements (bin_id);
CREATE INDEX IF NOT EXISTS movements_operation ON movements (operation_id);

CREATE TRIGGER IF NOT EXISTS movement_matches_bin BEFORE INSERT ON movements
WHEN NEW.commodity_id IS NOT (SELECT commodity_id FROM bins WHERE id = NEW.bin_id AND active = 1)
BEGIN SELECT RAISE(ABORT, 'gatunek ruchu inny niż gatunek pola'); END;
CREATE TRIGGER IF NOT EXISTS stock_not_negative AFTER INSERT ON movements
WHEN (SELECT SUM(kg) FROM movements WHERE bin_id = NEW.bin_id) < 0
BEGIN SELECT RAISE(ABORT, 'stan poniżej zera'); END;
CREATE TRIGGER IF NOT EXISTS movements_no_update BEFORE UPDATE ON movements
BEGIN SELECT RAISE(ABORT, 'ruchów się nie zmienia'); END;
CREATE TRIGGER IF NOT EXISTS movements_no_delete BEFORE DELETE ON movements
BEGIN SELECT RAISE(ABORT, 'ruchów się nie usuwa'); END;
CREATE TRIGGER IF NOT EXISTS operations_no_update BEFORE UPDATE ON operations
BEGIN SELECT RAISE(ABORT, 'operacji się nie zmienia'); END;
CREATE TRIGGER IF NOT EXISTS operations_no_delete BEFORE DELETE ON operations
BEGIN SELECT RAISE(ABORT, 'operacji się nie usuwa'); END;
CREATE TRIGGER IF NOT EXISTS full_bin_is_locked BEFORE UPDATE OF commodity_id, active ON bins
WHEN (NEW.commodity_id IS NOT OLD.commodity_id OR NEW.active < OLD.active)
 AND COALESCE((SELECT SUM(kg) FROM movements WHERE bin_id = OLD.id), 0) <> 0
BEGIN SELECT RAISE(ABORT, 'w polu jest zboże'); END;

CREATE TABLE IF NOT EXISTS partners (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    name_key     TEXT NOT NULL,
    is_supplier  INTEGER NOT NULL CHECK (is_supplier IN (0, 1)),
    is_recipient INTEGER NOT NULL CHECK (is_recipient IN (0, 1)),
    nip          TEXT UNIQUE,
    street       TEXT NOT NULL DEFAULT '',
    postal_code  TEXT NOT NULL DEFAULT '',
    city         TEXT NOT NULL DEFAULT '',
    city_key     TEXT NOT NULL DEFAULT '',
    phone        TEXT NOT NULL DEFAULT '',
    email        TEXT NOT NULL DEFAULT '',
    notes        TEXT NOT NULL DEFAULT '',
    active       INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    CHECK (is_supplier + is_recipient > 0),
    UNIQUE (name_key, city_key)
);

CREATE TABLE IF NOT EXISTS weighings (
    id             INTEGER PRIMARY KEY,
    form_key       TEXT NOT NULL UNIQUE,
    direction      TEXT NOT NULL CHECK (direction IN ('przyjecie', 'wydanie')),
    status         TEXT NOT NULL DEFAULT 'otwarte'
                   CHECK (status IN ('otwarte', 'zamkniete', 'anulowane', 'wycofane')),
    partner_id     INTEGER NOT NULL REFERENCES partners(id),
    commodity_id   INTEGER NOT NULL REFERENCES commodities(id),
    vehicle        TEXT NOT NULL,
    vehicle_key    TEXT NOT NULL,
    driver         TEXT NOT NULL DEFAULT '',
    notes          TEXT NOT NULL DEFAULT '',
    first_kg       INTEGER NOT NULL CHECK (typeof(first_kg) = 'integer' AND first_kg > 0),
    first_at       INTEGER NOT NULL,
    first_user_id  INTEGER NOT NULL REFERENCES users(id),
    second_kg      INTEGER CHECK (typeof(second_kg) IN ('integer', 'null') AND second_kg > 0),
    second_at      INTEGER,
    second_user_id INTEGER REFERENCES users(id),
    net_kg         INTEGER CHECK (net_kg > 0),
    bin_id         INTEGER REFERENCES bins(id),
    operation_id   INTEGER UNIQUE REFERENCES operations(id),
    end_reason     TEXT NOT NULL DEFAULT '',
    end_at         INTEGER,
    end_user_id    INTEGER REFERENCES users(id),
    CHECK (status IN ('otwarte', 'anulowane') OR (second_kg IS NOT NULL AND second_at IS NOT NULL
        AND second_user_id IS NOT NULL AND bin_id IS NOT NULL AND operation_id IS NOT NULL
        AND net_kg IS CASE direction WHEN 'przyjecie' THEN first_kg - second_kg ELSE second_kg - first_kg END))
);
-- jeden pojazd może mieć tylko jedno otwarte ważenie
CREATE UNIQUE INDEX IF NOT EXISTS one_open_weighing ON weighings (vehicle_key) WHERE status = 'otwarte';
CREATE TRIGGER IF NOT EXISTS first_weighing_is_final BEFORE UPDATE ON weighings
WHEN NEW.first_kg <> OLD.first_kg OR NEW.direction <> OLD.direction OR NEW.partner_id <> OLD.partner_id
  OR NEW.commodity_id <> OLD.commodity_id OR NEW.vehicle <> OLD.vehicle OR NEW.first_at <> OLD.first_at
  OR NEW.first_user_id <> OLD.first_user_id
BEGIN SELECT RAISE(ABORT, 'pierwszego ważenia się nie zmienia'); END;
CREATE TRIGGER IF NOT EXISTS closed_weighing_is_final BEFORE UPDATE ON weighings
WHEN OLD.status <> 'otwarte' AND NOT (
    OLD.status = 'zamkniete' AND NEW.status = 'wycofane' AND NEW.second_kg = OLD.second_kg
    AND NEW.second_at = OLD.second_at AND NEW.second_user_id = OLD.second_user_id AND NEW.net_kg = OLD.net_kg
    AND NEW.bin_id = OLD.bin_id AND NEW.operation_id = OLD.operation_id AND NEW.notes = OLD.notes
    AND NEW.driver = OLD.driver)
BEGIN SELECT RAISE(ABORT, 'zamkniętego ważenia się nie zmienia'); END;
CREATE TRIGGER IF NOT EXISTS weighings_no_delete BEFORE DELETE ON weighings
BEGIN SELECT RAISE(ABORT, 'ważeń się nie usuwa'); END;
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
