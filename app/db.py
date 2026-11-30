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
    active   INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    -- najwyższa przyjmowana wilgotność w setnych procenta: 1400 = 14%
    max_moisture INTEGER NOT NULL DEFAULT 1400 CHECK (max_moisture BETWEEN 1 AND 10000)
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
                   CHECK (status IN ('otwarte', 'zamkniete', 'anulowane', 'wycofane', 'odmowa', 'zwrot')),
    -- przyjęcie: badanie -> wazenie2 albo badanie -> gazowanie -> powrot -> badanie; wydanie: od razu wazenie2
    stage          TEXT NOT NULL CHECK (stage IN ('badanie', 'gazowanie', 'powrot', 'wazenie2')),
    partner_id     INTEGER NOT NULL REFERENCES partners(id),
    commodity_id   INTEGER NOT NULL REFERENCES commodities(id),
    vehicle        TEXT NOT NULL,
    vehicle_key    TEXT NOT NULL,
    driver         TEXT NOT NULL DEFAULT '',
    notes          TEXT NOT NULL DEFAULT '',
    first_kg       INTEGER NOT NULL CHECK (typeof(first_kg) = 'integer' AND first_kg > 0),
    first_at       INTEGER NOT NULL,
    first_user_id  INTEGER NOT NULL REFERENCES users(id),
    -- ważenie 1 sprzed gazowania, jeśli było powtórzone
    initial_kg      INTEGER,
    initial_at      INTEGER,
    initial_user_id INTEGER REFERENCES users(id),
    second_kg      INTEGER CHECK (typeof(second_kg) IN ('integer', 'null') AND second_kg > 0),
    second_at      INTEGER,
    second_user_id INTEGER REFERENCES users(id),
    net_kg         INTEGER CHECK (net_kg > 0),
    bin_id         INTEGER REFERENCES bins(id),
    operation_id   INTEGER UNIQUE REFERENCES operations(id),
    contract_id    INTEGER REFERENCES contracts(id),
    end_reason     TEXT NOT NULL DEFAULT '',
    end_at         INTEGER,
    end_user_id    INTEGER REFERENCES users(id),
    CHECK (status NOT IN ('zamkniete', 'wycofane') OR (second_kg IS NOT NULL AND second_at IS NOT NULL
        AND second_user_id IS NOT NULL AND bin_id IS NOT NULL AND operation_id IS NOT NULL
        AND net_kg IS CASE direction WHEN 'przyjecie' THEN first_kg - second_kg ELSE second_kg - first_kg END))
);
-- jeden pojazd może mieć tylko jedno otwarte ważenie
CREATE UNIQUE INDEX IF NOT EXISTS one_open_weighing ON weighings (vehicle_key) WHERE status = 'otwarte';
CREATE TRIGGER IF NOT EXISTS first_weighing_is_final BEFORE UPDATE ON weighings
WHEN NEW.direction <> OLD.direction OR NEW.partner_id <> OLD.partner_id
  OR NEW.commodity_id <> OLD.commodity_id OR NEW.vehicle <> OLD.vehicle
  OR ((NEW.first_kg <> OLD.first_kg OR NEW.first_at <> OLD.first_at OR NEW.first_user_id <> OLD.first_user_id
       OR NEW.initial_kg IS NOT OLD.initial_kg OR NEW.initial_at IS NOT OLD.initial_at
       OR NEW.initial_user_id IS NOT OLD.initial_user_id)
      AND NOT (OLD.stage = 'powrot' AND NEW.stage = 'badanie' AND OLD.initial_kg IS NULL
               AND NEW.initial_kg IS OLD.first_kg AND NEW.initial_at IS OLD.first_at
               AND NEW.initial_user_id IS OLD.first_user_id))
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

CREATE TABLE IF NOT EXISTS exams (
    id          INTEGER PRIMARY KEY,
    weighing_id INTEGER NOT NULL REFERENCES weighings(id),
    nr          INTEGER NOT NULL CHECK (nr IN (1, 2)),
    moisture    INTEGER NOT NULL CHECK (moisture BETWEEN 0 AND 10000),
    limit_value INTEGER NOT NULL,
    dirty       INTEGER NOT NULL CHECK (dirty IN (0, 1)),
    pests       INTEGER NOT NULL CHECK (pests IN (0, 1)),
    notes       TEXT NOT NULL DEFAULT '',
    result      TEXT NOT NULL CHECK (result IN ('ok', 'odmowa', 'gazowanie', 'zwrot')),
    user_id     INTEGER NOT NULL REFERENCES users(id),
    created_at  INTEGER NOT NULL,
    UNIQUE (weighing_id, nr),
    CHECK (result <> 'ok' OR (moisture <= limit_value AND dirty = 0 AND pests = 0)),
    CHECK ((nr = 1 AND result <> 'zwrot') OR (nr = 2 AND result IN ('ok', 'zwrot')))
);
CREATE TABLE IF NOT EXISTS fumigations (
    weighing_id    INTEGER PRIMARY KEY REFERENCES weighings(id),
    started_at     INTEGER NOT NULL,
    started_by_id  INTEGER NOT NULL REFERENCES users(id),
    planned_end    INTEGER NOT NULL,
    responsible_id INTEGER NOT NULL REFERENCES users(id),
    notes          TEXT NOT NULL DEFAULT '',
    confirmed_at   INTEGER,
    confirm_note   TEXT NOT NULL DEFAULT '',
    fee            INTEGER CHECK (fee >= 0),  -- w groszach
    CHECK ((confirmed_at IS NULL) = (fee IS NULL))
);
CREATE TRIGGER IF NOT EXISTS exams_no_update BEFORE UPDATE ON exams
BEGIN SELECT RAISE(ABORT, 'badań się nie zmienia'); END;
CREATE TRIGGER IF NOT EXISTS exams_no_delete BEFORE DELETE ON exams
BEGIN SELECT RAISE(ABORT, 'badań się nie usuwa'); END;
CREATE TRIGGER IF NOT EXISTS fumigation_is_final BEFORE UPDATE ON fumigations WHEN OLD.confirmed_at IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'zakończonego gazowania się nie zmienia'); END;
CREATE TRIGGER IF NOT EXISTS fumigations_no_delete BEFORE DELETE ON fumigations
BEGIN SELECT RAISE(ABORT, 'gazowań się nie usuwa'); END;
CREATE TRIGGER IF NOT EXISTS second_exam_after_fumigation BEFORE INSERT ON exams
WHEN NEW.nr = 2 AND NOT EXISTS (
    SELECT 1 FROM fumigations WHERE weighing_id = NEW.weighing_id AND confirmed_at IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'gazowanie nie jest zakończone'); END;
CREATE TRIGGER IF NOT EXISTS intake_needs_good_exam BEFORE UPDATE ON weighings
WHEN NEW.status = 'zamkniete' AND OLD.status = 'otwarte' AND NEW.direction = 'przyjecie'
 AND COALESCE((SELECT result FROM exams WHERE weighing_id = NEW.id ORDER BY nr DESC LIMIT 1), '') <> 'ok'
BEGIN SELECT RAISE(ABORT, 'brak dobrego wyniku badania'); END;

CREATE TABLE IF NOT EXISTS contracts (
    id           INTEGER PRIMARY KEY,
    number       TEXT NOT NULL,
    number_key   TEXT NOT NULL UNIQUE,
    kind         TEXT NOT NULL CHECK (kind IN ('zakup', 'sprzedaz')),
    partner_id   INTEGER NOT NULL REFERENCES partners(id),
    commodity_id INTEGER NOT NULL REFERENCES commodities(id),
    quantity_kg  INTEGER NOT NULL CHECK (typeof(quantity_kg) = 'integer' AND quantity_kg > 0),
    price        INTEGER NOT NULL CHECK (typeof(price) = 'integer' AND price > 0),  -- grosze za tonę netto
    deadline     TEXT NOT NULL,  -- RRRR-MM-DD
    notes        TEXT NOT NULL DEFAULT '',
    is_open      INTEGER NOT NULL DEFAULT 1 CHECK (is_open IN (0, 1)),
    created_at   INTEGER NOT NULL,
    created_by   INTEGER NOT NULL REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS contract_changes (
    id          INTEGER PRIMARY KEY,
    contract_id INTEGER NOT NULL REFERENCES contracts(id),
    user_id     INTEGER NOT NULL REFERENCES users(id),
    created_at  INTEGER NOT NULL,
    description TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS weighings_contract ON weighings (contract_id);
CREATE TRIGGER IF NOT EXISTS contract_matches_new_weighing BEFORE INSERT ON weighings
WHEN NEW.contract_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM contracts WHERE id = NEW.contract_id AND partner_id = NEW.partner_id
    AND commodity_id = NEW.commodity_id
    AND kind = CASE NEW.direction WHEN 'przyjecie' THEN 'zakup' ELSE 'sprzedaz' END)
BEGIN SELECT RAISE(ABORT, 'kontrakt nie pasuje do ważenia'); END;
CREATE TRIGGER IF NOT EXISTS contract_matches_weighing BEFORE UPDATE OF contract_id ON weighings
WHEN NEW.contract_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM contracts WHERE id = NEW.contract_id AND partner_id = NEW.partner_id
    AND commodity_id = NEW.commodity_id
    AND kind = CASE NEW.direction WHEN 'przyjecie' THEN 'zakup' ELSE 'sprzedaz' END)
BEGIN SELECT RAISE(ABORT, 'kontrakt nie pasuje do ważenia'); END;
CREATE TRIGGER IF NOT EXISTS weighing_contract_is_final BEFORE UPDATE OF contract_id ON weighings
WHEN OLD.status <> 'otwarte' AND NEW.contract_id IS NOT OLD.contract_id
BEGIN SELECT RAISE(ABORT, 'kontraktu zakończonego ważenia się nie zmienia'); END;
CREATE TRIGGER IF NOT EXISTS used_contract_is_locked BEFORE UPDATE ON contracts
WHEN (NEW.kind <> OLD.kind OR NEW.partner_id <> OLD.partner_id OR NEW.commodity_id <> OLD.commodity_id)
 AND EXISTS (SELECT 1 FROM weighings WHERE contract_id = OLD.id)
BEGIN SELECT RAISE(ABORT, 'kontrakt ma już ważenia'); END;
CREATE TRIGGER IF NOT EXISTS contracts_no_delete BEFORE DELETE ON contracts
BEGIN SELECT RAISE(ABORT, 'kontraktów się nie usuwa'); END;
CREATE TRIGGER IF NOT EXISTS contract_changes_no_update BEFORE UPDATE ON contract_changes
BEGIN SELECT RAISE(ABORT, 'historii się nie zmienia'); END;
CREATE TRIGGER IF NOT EXISTS contract_changes_no_delete BEFORE DELETE ON contract_changes
BEGIN SELECT RAISE(ABORT, 'historii się nie usuwa'); END;

-- Rozliczenie jednego ważenia, kwoty w groszach. zakup: płacimy dostawcy (ujemne: dostawca dopłaca nam),
-- sprzedaz: odbiorca płaci nam, gazowanie: dostawca płaci nam za gazowanie zboża, którego nie przyjęliśmy.
CREATE TABLE IF NOT EXISTS settlements (
    id            INTEGER PRIMARY KEY,
    form_key      TEXT NOT NULL UNIQUE,
    weighing_id   INTEGER NOT NULL REFERENCES weighings(id),
    kind          TEXT NOT NULL CHECK (kind IN ('zakup', 'sprzedaz', 'gazowanie')),
    net_kg        INTEGER NOT NULL CHECK (net_kg >= 0),
    price         INTEGER NOT NULL CHECK (price >= 0),
    grain_value   INTEGER NOT NULL CHECK (grain_value = (net_kg * price + 500) / 1000),
    fumigation    INTEGER NOT NULL CHECK (fumigation >= 0),
    deduction     INTEGER NOT NULL CHECK (deduction >= 0),
    amount        INTEGER NOT NULL,
    notes         TEXT NOT NULL DEFAULT '',
    created_at    INTEGER NOT NULL,
    created_by    INTEGER NOT NULL REFERENCES users(id),
    cancelled_at  INTEGER,
    cancelled_by  INTEGER REFERENCES users(id),
    cancel_reason TEXT NOT NULL DEFAULT '',
    CHECK (amount = CASE kind WHEN 'gazowanie' THEN fumigation ELSE grain_value - fumigation - deduction END),
    CHECK (kind <> 'sprzedaz' OR (fumigation = 0 AND amount >= 0)),
    CHECK (kind <> 'gazowanie' OR (net_kg = 0 AND price = 0 AND deduction = 0))
);
CREATE UNIQUE INDEX IF NOT EXISTS one_settlement ON settlements (weighing_id) WHERE cancelled_at IS NULL;
CREATE TABLE IF NOT EXISTS payments (
    id            INTEGER PRIMARY KEY,
    form_key      TEXT NOT NULL UNIQUE,
    settlement_id INTEGER NOT NULL REFERENCES settlements(id),
    amount        INTEGER NOT NULL CHECK (typeof(amount) = 'integer' AND amount > 0),
    paid_on       TEXT NOT NULL,
    notes         TEXT NOT NULL DEFAULT '',
    created_at    INTEGER NOT NULL,
    created_by    INTEGER NOT NULL REFERENCES users(id),
    cancelled_at  INTEGER,
    cancelled_by  INTEGER REFERENCES users(id),
    cancel_reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS payments_settlement ON payments (settlement_id);
CREATE TRIGGER IF NOT EXISTS settlement_matches_weighing BEFORE INSERT ON settlements
WHEN NOT EXISTS (SELECT 1 FROM weighings w WHERE w.id = NEW.weighing_id AND CASE NEW.kind
    WHEN 'zakup' THEN w.direction = 'przyjecie' AND w.status = 'zamkniete' AND w.net_kg = NEW.net_kg
    WHEN 'sprzedaz' THEN w.direction = 'wydanie' AND w.status = 'zamkniete' AND w.net_kg = NEW.net_kg
    ELSE w.status IN ('zwrot', 'wycofane') AND EXISTS (
        SELECT 1 FROM fumigations f WHERE f.weighing_id = w.id AND f.confirmed_at IS NOT NULL) END)
BEGIN SELECT RAISE(ABORT, 'rozliczenie nie pasuje do ważenia'); END;
CREATE TRIGGER IF NOT EXISTS settlement_is_final BEFORE UPDATE ON settlements
WHEN OLD.cancelled_at IS NOT NULL OR NEW.cancelled_at IS NULL OR NEW.weighing_id <> OLD.weighing_id
  OR NEW.kind <> OLD.kind OR NEW.amount <> OLD.amount OR NEW.net_kg <> OLD.net_kg OR NEW.price <> OLD.price
  OR NEW.fumigation <> OLD.fumigation OR NEW.deduction <> OLD.deduction OR NEW.notes <> OLD.notes
BEGIN SELECT RAISE(ABORT, 'rozliczenia się nie zmienia'); END;
CREATE TRIGGER IF NOT EXISTS paid_settlement_stays BEFORE UPDATE ON settlements
WHEN EXISTS (SELECT 1 FROM payments WHERE settlement_id = OLD.id AND cancelled_at IS NULL)
BEGIN SELECT RAISE(ABORT, 'rozliczenie ma płatności'); END;
CREATE TRIGGER IF NOT EXISTS settlements_no_delete BEFORE DELETE ON settlements
BEGIN SELECT RAISE(ABORT, 'rozliczeń się nie usuwa'); END;
CREATE TRIGGER IF NOT EXISTS payment_within_amount BEFORE INSERT ON payments
WHEN NEW.amount + COALESCE((SELECT SUM(amount) FROM payments
                            WHERE settlement_id = NEW.settlement_id AND cancelled_at IS NULL), 0)
   > COALESCE((SELECT ABS(amount) FROM settlements WHERE id = NEW.settlement_id AND cancelled_at IS NULL), 0)
BEGIN SELECT RAISE(ABORT, 'płatność większa niż pozostała kwota'); END;
CREATE TRIGGER IF NOT EXISTS payment_is_final BEFORE UPDATE ON payments
WHEN OLD.cancelled_at IS NOT NULL OR NEW.cancelled_at IS NULL OR NEW.amount <> OLD.amount
  OR NEW.settlement_id <> OLD.settlement_id OR NEW.paid_on <> OLD.paid_on OR NEW.notes <> OLD.notes
BEGIN SELECT RAISE(ABORT, 'płatności się nie zmienia'); END;
CREATE TRIGGER IF NOT EXISTS payments_no_delete BEFORE DELETE ON payments
BEGIN SELECT RAISE(ABORT, 'płatności się nie usuwa'); END;
CREATE TRIGGER IF NOT EXISTS settled_weighing_stays BEFORE UPDATE ON weighings
WHEN NEW.status <> OLD.status
 AND EXISTS (SELECT 1 FROM settlements WHERE weighing_id = OLD.id AND cancelled_at IS NULL)
BEGIN SELECT RAISE(ABORT, 'ważenie jest rozliczone'); END;

CREATE TABLE IF NOT EXISTS company (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    name        TEXT NOT NULL,
    nip         TEXT,
    street      TEXT NOT NULL,
    postal_code TEXT NOT NULL,
    city        TEXT NOT NULL,
    phone       TEXT NOT NULL DEFAULT ''
);
-- Treść dokumentu jest zapisana w chwili wystawienia i późniejsze zmiany danych jej nie ruszają.
CREATE TABLE IF NOT EXISTS documents (
    id            INTEGER PRIMARY KEY,
    type          TEXT NOT NULL CHECK (type IN ('KW', 'PZ', 'WZ')),
    year          INTEGER NOT NULL,
    seq           INTEGER NOT NULL CHECK (seq > 0),
    weighing_id   INTEGER NOT NULL REFERENCES weighings(id),
    content       TEXT NOT NULL,
    created_at    INTEGER NOT NULL,
    created_by    INTEGER NOT NULL REFERENCES users(id),
    cancelled_at  INTEGER,
    cancelled_by  INTEGER REFERENCES users(id),
    cancel_reason TEXT NOT NULL DEFAULT '',
    UNIQUE (type, year, seq)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_document ON documents (type, weighing_id) WHERE cancelled_at IS NULL;
CREATE TRIGGER IF NOT EXISTS document_matches_weighing BEFORE INSERT ON documents
WHEN NOT EXISTS (SELECT 1 FROM weighings w WHERE w.id = NEW.weighing_id AND w.status = 'zamkniete'
    AND (NEW.type = 'KW' OR w.direction = CASE NEW.type WHEN 'PZ' THEN 'przyjecie' ELSE 'wydanie' END))
BEGIN SELECT RAISE(ABORT, 'dokument nie pasuje do ważenia'); END;
CREATE TRIGGER IF NOT EXISTS document_is_final BEFORE UPDATE ON documents
WHEN OLD.cancelled_at IS NOT NULL OR NEW.cancelled_at IS NULL OR NEW.type <> OLD.type OR NEW.year <> OLD.year
  OR NEW.seq <> OLD.seq OR NEW.weighing_id <> OLD.weighing_id OR NEW.content <> OLD.content
  OR NEW.created_at <> OLD.created_at OR NEW.created_by <> OLD.created_by
BEGIN SELECT RAISE(ABORT, 'dokumentu się nie zmienia'); END;
CREATE TRIGGER IF NOT EXISTS documents_no_delete BEFORE DELETE ON documents
BEGIN SELECT RAISE(ABORT, 'dokumentów się nie usuwa'); END;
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


def _columns(conn, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _build(conn) -> None:
    """Tworzy brakujące tabele i przebudowuje starsze. Całość w jednej transakcji."""
    before = after = ""
    old = _columns(conn, "commodities")
    if old and "max_moisture" not in old:
        before += """
            ALTER TABLE commodities ADD COLUMN
                max_moisture INTEGER NOT NULL DEFAULT 1400 CHECK (max_moisture BETWEEN 1 AND 10000);
        """
    old = _columns(conn, "weighings")
    if old and "stage" not in old:
        # krok 7 -> 8: nowe etapy i wyniki; ważenia zakończone wcześniej zostają bez badania
        names = ", ".join(sorted(old))
        before += """
            DROP TRIGGER first_weighing_is_final;
            DROP TRIGGER closed_weighing_is_final;
            DROP TRIGGER weighings_no_delete;
            DROP INDEX one_open_weighing;
            ALTER TABLE weighings RENAME TO weighings_old;
        """
        after += f"""
            INSERT INTO weighings ({names}, stage)
                SELECT {names}, CASE WHEN status = 'otwarte' AND direction = 'przyjecie' THEN 'badanie'
                                     ELSE 'wazenie2' END FROM weighings_old;
            DROP TABLE weighings_old;
        """
    elif old and "contract_id" not in old:
        before += "ALTER TABLE weighings ADD COLUMN contract_id INTEGER REFERENCES contracts(id);"
    try:
        conn.executescript(f"BEGIN IMMEDIATE; {before} {SCHEMA} {after} COMMIT;")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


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
        _build(conn)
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
