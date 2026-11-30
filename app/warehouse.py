"""Sekcje, pola i gatunki."""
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


def save_commodity(conn, name: str, commodity_id: int | None = None) -> None:
    name = _name(name, 60)
    try:
        with transaction(conn):
            if commodity_id is None:
                conn.execute("INSERT INTO commodities (name, name_key) VALUES (?, ?)", (name, text_key(name)))
            else:
                _get(conn, "commodities", commodity_id, "Nie ma takiego gatunku.")
                conn.execute(
                    "UPDATE commodities SET name = ?, name_key = ? WHERE id = ?", (name, text_key(name), commodity_id)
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

def sections(conn):
    """Sekcje razem z polami."""
    bins = conn.execute(
        "SELECT b.*, c.name AS commodity FROM bins b LEFT JOIN commodities c ON c.id = b.commodity_id"
        " ORDER BY b.active DESC, b.name_key"
    ).fetchall()
    return [
        {**dict(s), "bins": [b for b in bins if b["section_id"] == s["id"]]}
        for s in conn.execute("SELECT * FROM sections ORDER BY id")
    ]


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
            row = _get(conn, "bins", bin_id, "Nie ma takiego pola.")
            _check_commodity(conn, commodity_id, row["commodity_id"] if row["active"] else None)
            conn.execute(
                "UPDATE bins SET name = ?, name_key = ?, commodity_id = ? WHERE id = ?",
                (name, text_key(name), commodity_id, bin_id),
            )
    except sqlite3.IntegrityError:
        raise UserError("W tej sekcji jest już pole o takiej nazwie.")


def set_bin_active(conn, bin_id: int, active: bool) -> None:
    with transaction(conn):
        row = _get(conn, "bins", bin_id, "Nie ma takiego pola.")
        if active:
            _check_commodity(conn, row["commodity_id"])
        conn.execute("UPDATE bins SET active = ? WHERE id = ?", (int(active), bin_id))
