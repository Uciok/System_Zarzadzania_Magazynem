"""Sekcje, pola, gatunki i stan."""
import re
import sqlite3

from .db import text_key, transaction
from .errors import UserError


def _name(name: str, limit: int) -> str:
    name = " ".join(name.split())
    if not name:
        raise UserError("Podaj nazwę.")
    if len(name) > limit:
        raise UserError("Nazwa jest za długa.")
    return name


def _get(conn, table: str, row_id: int, missing: str):
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
    if row is None:
        raise UserError(missing)
    return row


# --- gatunki ---

def commodities(conn, only_active=False):
    where = "WHERE active = 1" if only_active else ""
    rows = conn.execute(f"SELECT * FROM commodities {where}").fetchall()
    return sorted(rows, key=lambda r: (not r["active"], r["id"]))


def parse_percent(text: str) -> int:
    """Procent w setnych: "14" -> 1400, "13,5" -> 1350."""
    match = re.fullmatch(r"([0-9]{1,3})(?:[.,]([0-9]{1,2}))?", text.strip().removesuffix("%").strip())
    if not match:
        raise UserError("Wpisz wilgotność w procentach, np. 13,5.")
    value = int(match[1]) * 100 + int((match[2] or "").ljust(2, "0"))
    if value > 10000:
        raise UserError("Wilgotność nie może przekraczać 100%.")
    return value


def save_commodity(conn, name: str, max_moisture: str, commodity_id: int | None = None) -> None:
    name = _name(name, 60)
    limit = parse_percent(max_moisture)
    if limit == 0:
        raise UserError("Próg wilgotności musi być większy od zera.")
    try:
        with transaction(conn):
            if commodity_id is None:
                conn.execute("INSERT INTO commodities (name, name_key, max_moisture) VALUES (?, ?, ?)",
                             (name, text_key(name), limit))
            else:
                _get(conn, "commodities", commodity_id, "Nie ma takiego gatunku.")
                conn.execute(
                    "UPDATE commodities SET name = ?, name_key = ?, max_moisture = ? WHERE id = ?",
                    (name, text_key(name), limit, commodity_id),
                )
    except sqlite3.IntegrityError:
        raise UserError("Taki gatunek już istnieje.")


def set_commodity_active(conn, commodity_id: int, active: bool) -> None:
    with transaction(conn):
        _get(conn, "commodities", commodity_id, "Nie ma takiego gatunku.")
        used = conn.execute(
            "SELECT 1 FROM bins WHERE commodity_id = ? AND active = 1", (commodity_id,)
        ).fetchone()
        if not active and used:
            raise UserError("Gatunek jest przypisany do pola. Najpierw zmień gatunek tego pola.")
        conn.execute("UPDATE commodities SET active = ? WHERE id = ?", (int(active), commodity_id))


# --- sekcje i pola ---

BIN_QUERY = """
    SELECT b.*, s.code AS section, c.name AS commodity,
           COALESCE((SELECT SUM(kg) FROM movements m WHERE m.bin_id = b.id), 0) AS kg
    FROM bins b JOIN sections s ON s.id = b.section_id
    LEFT JOIN commodities c ON c.id = b.commodity_id
"""

def sections(conn):
    """Sekcje razem z polami."""
    bins = conn.execute(
        BIN_QUERY + " ORDER BY b.section_id, b.active DESC, b.name_key"
    ).fetchall()
    return [
        {**dict(s), "bins": [b for b in bins if b["section_id"] == s["id"]]}
        for s in conn.execute("SELECT * FROM sections ORDER BY id")
    ]


def get_bin(conn, bin_id: int):
    row = conn.execute(BIN_QUERY + " WHERE b.id = ?", (bin_id,)).fetchone()
    if row is None:
        raise UserError("Nie ma takiego pola.")
    return row


def _check_commodity(conn, commodity_id: int | None, current: int | None = None) -> None:
    if commodity_id is None or commodity_id == current:
        return
    if not _get(conn, "commodities", commodity_id, "Nie ma takiego gatunku.")["active"]:
        raise UserError("Ten gatunek jest wyłączony.")


def add_bin(conn, section_id: int, name: str, commodity_id: int | None) -> None:
    name = _name(name, 40)
    try:
        with transaction(conn):
            _get(conn, "sections", section_id, "Nie ma takiej sekcji.")
            _check_commodity(conn, commodity_id)
            conn.execute(
                "INSERT INTO bins (section_id, name, name_key, commodity_id) VALUES (?, ?, ?, ?)",
                (section_id, name, text_key(name), commodity_id),
            )
    except sqlite3.IntegrityError:
        raise UserError("W tej sekcji jest już pole o takiej nazwie.")


def update_bin(conn, bin_id: int, name: str, commodity_id: int | None) -> None:
    name = _name(name, 40)
    try:
        with transaction(conn):
            row = get_bin(conn, bin_id)
            if row["kg"] and commodity_id != row["commodity_id"]:
                raise UserError("W polu jest zboże. Gatunek można zmienić tylko w pustym polu.")
            _check_commodity(conn, commodity_id, row["commodity_id"] if row["active"] else None)
            conn.execute(
                "UPDATE bins SET name = ?, name_key = ?, commodity_id = ? WHERE id = ?",
                (name, text_key(name), commodity_id, bin_id),
            )
    except sqlite3.IntegrityError:
        raise UserError("W tej sekcji jest już pole o takiej nazwie.")


def set_bin_active(conn, bin_id: int, active: bool) -> None:
    with transaction(conn):
        row = get_bin(conn, bin_id)
        if row["kg"] and not active:
            raise UserError("W polu jest zboże. Wyłączyć można tylko puste pole.")
        if active:
            _check_commodity(conn, row["commodity_id"])
        conn.execute("UPDATE bins SET active = ? WHERE id = ?", (int(active), bin_id))
