"""Kontrakty zakupu i sprzedaży oraz ich realizacja. Ilości w kg, ceny w groszach za tonę netto."""
import sqlite3
import time
from datetime import date

from . import stock
from .db import text_key, transaction
from .errors import UserError
from .money import parse_money
from .web import format_date, format_kg, format_money

KINDS = {"zakup": "Zakup", "sprzedaz": "Sprzedaż"}
KIND_FOR = {"przyjecie": "zakup", "wydanie": "sprzedaz"}
ROLE = {"zakup": "is_supplier", "sprzedaz": "is_recipient"}

# realizacja = suma netto zamkniętych (niewycofanych) ważeń z tym kontraktem
QUERY = """
    SELECT k.*, p.name AS partner, c.name AS commodity, d.done_kg, d.open_count,
           k.quantity_kg - d.done_kg AS left_kg
    FROM contracts k JOIN partners p ON p.id = k.partner_id JOIN commodities c ON c.id = k.commodity_id
    JOIN (SELECT x.id, COALESCE(SUM(CASE WHEN w.status = 'zamkniete' THEN w.net_kg END), 0) AS done_kg,
                 COUNT(CASE WHEN w.status = 'otwarte' THEN 1 END) AS open_count
          FROM contracts x LEFT JOIN weighings w ON w.contract_id = x.id GROUP BY x.id) d ON d.id = k.id
"""


def get(conn, contract_id: int):
    row = conn.execute(QUERY + " WHERE k.id = ?", (contract_id,)).fetchone()
    if row is None:
        raise UserError("Nie ma takiego kontraktu.")
    return row


def listing(conn, kind: str = "", only_open: bool = False):
    rows = conn.execute(QUERY).fetchall()
    if kind in KINDS:
        rows = [r for r in rows if r["kind"] == kind]
    if only_open:
        rows = [r for r in rows if r["is_open"]]
    return sorted(rows, key=lambda r: (not r["is_open"], r["deadline"], r["number_key"]))


def for_weighing(conn, direction: str, weighing=None):
    """Otwarte kontrakty do wyboru. Dla istniejącego ważenia tylko pasujące do niego."""
    rows = listing(conn, KIND_FOR[direction], only_open=True)
    if weighing is not None:
        return [r for r in rows if r["partner_id"] == weighing["partner_id"]
                and r["commodity_id"] == weighing["commodity_id"]]
    usable = {r[0] for r in conn.execute("SELECT id FROM partners WHERE active = 1")}
    grains = {r[0] for r in conn.execute("SELECT id FROM commodities WHERE active = 1")}
    return [r for r in rows if r["partner_id"] in usable and r["commodity_id"] in grains]


def check_for_weighing(conn, contract_id: str, direction: str, partner_id: int, commodity_id: int) -> int | None:
    if not contract_id:
        return None
    row = conn.execute("SELECT * FROM contracts WHERE id = ?", (contract_id,)).fetchone()
    if row is None or not row["is_open"]:
        raise UserError("Ten kontrakt jest zakończony albo nie istnieje.")
    if row["kind"] != KIND_FOR[direction] or row["partner_id"] != partner_id or row["commodity_id"] != commodity_id:
        raise UserError("Kontrakt jest na innego kontrahenta albo inny gatunek.")
    return row["id"]


def weighings_of(conn, contract_id: int):
    return conn.execute(
        "SELECT * FROM weighings WHERE contract_id = ? ORDER BY id DESC", (contract_id,)
    ).fetchall()


def changes(conn, contract_id: int):
    return conn.execute(
        "SELECT h.*, u.name AS user FROM contract_changes h JOIN users u ON u.id = h.user_id"
        " WHERE contract_id = ? ORDER BY h.id DESC", (contract_id,)
    ).fetchall()


def is_used(conn, contract_id: int) -> bool:
    return conn.execute("SELECT 1 FROM weighings WHERE contract_id = ? LIMIT 1", (contract_id,)).fetchone() is not None


def _log(conn, contract_id, user_id, description) -> None:
    conn.execute(
        "INSERT INTO contract_changes (contract_id, user_id, created_at, description) VALUES (?, ?, ?, ?)",
        (contract_id, user_id, int(time.time()), description),
    )


def _clean(data: dict) -> dict:
    number = " ".join(data["number"].split())
    notes = " ".join(data["notes"].split())
    if not number:
        raise UserError("Podaj numer kontraktu.")
    if len(number) > 40 or len(notes) > 500:
        raise UserError("Numer albo uwagi są za długie.")
    if data["kind"] not in KINDS:
        raise UserError("Wybierz rodzaj kontraktu.")
    try:
        deadline = date.fromisoformat(data["deadline"])
    except ValueError:
        raise UserError("Podaj termin.")
    if not 2000 <= deadline.year <= 2100:
        raise UserError("Termin jest nieprawidłowy.")
    price = parse_money(data["price"])
    if price == 0:
        raise UserError("Cena musi być większa od zera.")
    return dict(
        number=number, number_key=text_key(number), kind=data["kind"], quantity_kg=stock.parse_kg(data["quantity"]),
        price=price, deadline=deadline.isoformat(), notes=notes,
    )


def _check_parties(conn, values: dict, data: dict, old=None) -> None:
    """Uzupełnia kontrahenta i gatunek. Wyłączone są dozwolone tylko, jeśli już były w kontrakcie."""
    partner = conn.execute("SELECT * FROM partners WHERE id = ?", (data["partner_id"],)).fetchone()
    same = old is not None and partner is not None and partner["id"] == old["partner_id"] and old["kind"] == values["kind"]
    if partner is None or not (same or (partner["active"] and partner[ROLE[values["kind"]]])):
        raise UserError("Wybierz dostawcę." if values["kind"] == "zakup" else "Wybierz odbiorcę.")
    grain = conn.execute("SELECT * FROM commodities WHERE id = ?", (data["commodity_id"],)).fetchone()
    same = old is not None and grain is not None and grain["id"] == old["commodity_id"]
    if grain is None or not (same or grain["active"]):
        raise UserError("Wybierz gatunek.")
    values["partner_id"], values["commodity_id"] = partner["id"], grain["id"]


def add(conn, user_id: int, data: dict) -> int:
    values = _clean(data)
    try:
        with transaction(conn):
            _check_parties(conn, values, data)
            values.update(created_at=int(time.time()), created_by=user_id)
            return conn.execute(
                f"INSERT INTO contracts ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                list(values.values()),
            ).lastrowid
    except sqlite3.IntegrityError:
        raise UserError("Kontrakt o tym numerze już istnieje.")


def update(conn, user_id: int, contract_id: int, data: dict) -> None:
    """Zmienia kontrakt i zapisuje, co się zmieniło."""
    values = _clean(data)
    try:
        with transaction(conn):
            old = get(conn, contract_id)
            _check_parties(conn, values, data, old)
            locked = ("kind", "partner_id", "commodity_id")
            if is_used(conn, contract_id) and any(values[c] != old[c] for c in locked):
                raise UserError("Kontrakt ma już ważenia, więc nie można zmienić rodzaju, kontrahenta ani gatunku.")
            conn.execute(
                f"UPDATE contracts SET {', '.join(c + ' = ?' for c in values)} WHERE id = ?",
                [*values.values(), contract_id],
            )
            new = get(conn, contract_id)
            shown = [
                ("numer", "number", str), ("rodzaj", "kind", KINDS.get), ("kontrahent", "partner", str),
                ("gatunek", "commodity", str), ("ilość", "quantity_kg", format_kg), ("cena za tonę", "price", format_money),
                ("termin", "deadline", format_date), ("uwagi", "notes", str),
            ]
            # kontrahenta porównujemy po numerze, bo dwie osoby mogą nazywać się tak samo
            differs = lambda c: new[c] != old[c] or (c == "partner" and new["partner_id"] != old["partner_id"])
            parts = [f"{label}: {show(old[c]) or 'brak'} → {show(new[c]) or 'brak'}" for label, c, show in shown if differs(c)]
            if parts:
                _log(conn, contract_id, user_id, "; ".join(parts))
    except sqlite3.IntegrityError:
        raise UserError("Kontrakt o tym numerze już istnieje.")


def set_open(conn, user_id: int, contract_id: int, is_open: bool) -> None:
    with transaction(conn):
        row = get(conn, contract_id)
        if bool(row["is_open"]) == is_open:
            return
        if not is_open and row["open_count"]:
            raise UserError("Kontrakt ma otwarte ważenia. Najpierw je zakończ albo zmień w nich kontrakt.")
        conn.execute("UPDATE contracts SET is_open = ? WHERE id = ?", (int(is_open), contract_id))
        _log(conn, contract_id, user_id, "otwarty ponownie" if is_open else "zakończony")
