"""Rozliczenia ważeń i płatności. Kwoty w groszach, bez VAT i faktur."""
import time
from datetime import date

from . import stock, weighings
from .db import transaction
from .errors import UserError
from .money import parse_money
from .web import format_money

KINDS = {"zakup": "Zakup", "sprzedaz": "Sprzedaż", "gazowanie": "Opłata za gazowanie"}
MAX_PAYMENT = 1_000_000_000  # 10 mln zł w groszach

QUERY = """
    SELECT r.*, w.direction, w.status AS weighing_status, w.vehicle, w.partner_id, p.name AS partner,
           c.name AS commodity, k.number AS contract, u1.name AS created_name, u2.name AS cancelled_name,
           COALESCE((SELECT SUM(amount) FROM payments WHERE settlement_id = r.id AND cancelled_at IS NULL), 0) AS paid
    FROM settlements r JOIN weighings w ON w.id = r.weighing_id JOIN partners p ON p.id = w.partner_id
    JOIN commodities c ON c.id = w.commodity_id LEFT JOIN contracts k ON k.id = w.contract_id
    JOIN users u1 ON u1.id = r.created_by LEFT JOIN users u2 ON u2.id = r.cancelled_by
"""

# zamknięte ważenia oraz gazowania zboża, którego ostatecznie nie przyjęliśmy
PENDING = """
    SELECT w.*, p.name AS partner, c.name AS commodity, k.number AS contract, k.price AS contract_price,
           COALESCE(f.fee, 0) AS fee,
           CASE WHEN w.status = 'zamkniete' THEN CASE w.direction WHEN 'przyjecie' THEN 'zakup' ELSE 'sprzedaz' END
                ELSE 'gazowanie' END AS kind
    FROM weighings w JOIN partners p ON p.id = w.partner_id JOIN commodities c ON c.id = w.commodity_id
    LEFT JOIN contracts k ON k.id = w.contract_id LEFT JOIN fumigations f ON f.weighing_id = w.id
    WHERE (w.status = 'zamkniete' OR (w.status IN ('zwrot', 'wycofane') AND f.fee > 0))
      AND NOT EXISTS (SELECT 1 FROM settlements r WHERE r.weighing_id = w.id AND r.cancelled_at IS NULL)
"""


def describe(row) -> dict:
    """Dodaje kierunek płatności i to, ile zostało."""
    row = dict(row)
    row["total"] = abs(row["amount"])
    row["left"] = row["total"] - row["paid"]
    row["we_pay"] = row["kind"] == "zakup" and row["amount"] > 0
    if row["cancelled_at"]:
        row["state"] = "Anulowane"
    elif row["left"] == 0:
        row["state"] = "Zapłacone"
    else:
        row["state"] = "Częściowo zapłacone" if row["paid"] else "Niezapłacone"
    return row


def get(conn, settlement_id: int) -> dict:
    row = conn.execute(QUERY + " WHERE r.id = ?", (settlement_id,)).fetchone()
    if row is None:
        raise UserError("Nie ma takiego rozliczenia.")
    return describe(row)


def listing(conn, everything: bool = False) -> list[dict]:
    rows = [describe(r) for r in conn.execute(QUERY + " ORDER BY r.id DESC")]
    return rows if everything else [r for r in rows if r["left"] and not r["cancelled_at"]]


def pending(conn):
    return conn.execute(PENDING + " ORDER BY w.id").fetchall()


def get_pending(conn, weighing_id: int):
    row = conn.execute(PENDING + " AND w.id = ?", (weighing_id,)).fetchone()
    if row is None:
        raise UserError("To ważenie jest już rozliczone albo nie nadaje się do rozliczenia.")
    return row


def for_weighing(conn, weighing) -> dict | None:
    """Link do rozliczenia na stronie ważenia."""
    row = conn.execute(
        "SELECT id FROM settlements WHERE weighing_id = ? AND cancelled_at IS NULL", (weighing["id"],)
    ).fetchone()
    if row:
        found = get(conn, row["id"])
        return {"url": f"/rozliczenia/{row['id']}", "text": f"{format_money(found['total'])}, {found['state'].lower()}"}
    if conn.execute(PENDING + " AND w.id = ?", (weighing["id"],)).fetchone():
        return {"url": f"/rozliczenia/nowe/{weighing['id']}", "text": "Rozlicz"}
    return None


def balance(conn) -> dict:
    rows = listing(conn)
    return {
        "we_pay": sum(r["left"] for r in rows if r["we_pay"]),
        "they_pay": sum(r["left"] for r in rows if not r["we_pay"]),
    }


def grain_value(net_kg: int, price: int) -> int:
    """Wartość zboża w groszach, zaokrąglona do najbliższego grosza."""
    return (net_kg * price + 500) // 1000


def create(conn, user_id: int, weighing_id: int, data: dict) -> int:
    fumigation = parse_money(data["fumigation"] or "0")
    deduction = parse_money(data["deduction"] or "0", MAX_PAYMENT)
    notes = weighings.clean_text(data["notes"], 300)
    if not 16 <= len(data["form_key"]) <= 64:
        raise UserError("Odśwież stronę i spróbuj ponownie.")
    with transaction(conn):
        saved = conn.execute("SELECT id FROM settlements WHERE form_key = ?", (data["form_key"],)).fetchone()
        if saved:
            return saved["id"]
        row = get_pending(conn, weighing_id)
        kind = row["kind"]
        net_kg, price, value = 0, 0, 0
        if kind != "gazowanie":
            net_kg = row["net_kg"]
            if row["contract_price"]:
                price = row["contract_price"]
                if data["contract_price"] != str(price):
                    raise UserError("Cena w kontrakcie zmieniła się w międzyczasie. Sprawdź kwotę jeszcze raz.")
            else:
                price = parse_money(data["price"])
            if price == 0:
                raise UserError("Cena musi być większa od zera.")
            value = grain_value(net_kg, price)
        if kind == "sprzedaz":
            fumigation = 0
        if kind == "gazowanie":
            deduction = 0
        if kind != "sprzedaz" and fumigation and not row["fee"]:
            raise UserError("To zboże nie było gazowane.")
        if fumigation != row["fee"] and kind != "sprzedaz" and not notes:
            raise UserError("Opłata za gazowanie jest inna niż zapisana. Podaj powód w uwagach.")
        if deduction and not notes:
            raise UserError("Podaj w uwagach, skąd są inne potrącenia.")
        amount = fumigation if kind == "gazowanie" else value - fumigation - deduction
        if kind == "sprzedaz" and amount < 0:
            raise UserError("Potrącenia są większe niż wartość zboża.")
        return conn.execute(
            "INSERT INTO settlements (form_key, weighing_id, kind, net_kg, price, grain_value, fumigation, deduction,"
            " amount, notes, created_at, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (data["form_key"], weighing_id, kind, net_kg, price, value, fumigation, deduction, amount, notes,
             int(time.time()), user_id),
        ).lastrowid


def cancel(conn, user_id: int, settlement_id: int, reason: str) -> None:
    reason = stock.clean_reason(reason, required=True)
    with transaction(conn):
        row = get(conn, settlement_id)
        if row["cancelled_at"]:
            raise UserError("To rozliczenie jest już anulowane.")
        if row["paid"]:
            raise UserError("Rozliczenie ma płatności. Najpierw je anuluj.")
        conn.execute(
            "UPDATE settlements SET cancelled_at = ?, cancelled_by = ?, cancel_reason = ? WHERE id = ?",
            (int(time.time()), user_id, reason, settlement_id),
        )


# --- płatności ---

def payments(conn, settlement_id: int):
    return conn.execute(
        "SELECT y.*, u1.name AS created_name, u2.name AS cancelled_name FROM payments y"
        " JOIN users u1 ON u1.id = y.created_by LEFT JOIN users u2 ON u2.id = y.cancelled_by"
        " WHERE settlement_id = ? ORDER BY y.id", (settlement_id,)
    ).fetchall()


def pay(conn, user_id: int, settlement_id: int, amount: str, paid_on: str, notes: str, form_key: str) -> None:
    grosze = parse_money(amount, MAX_PAYMENT)
    notes = weighings.clean_text(notes, 200)
    if grosze == 0:
        raise UserError("Kwota musi być większa od zera.")
    try:
        day = date.fromisoformat(paid_on)
    except ValueError:
        raise UserError("Podaj datę płatności.")
    if not date(2000, 1, 1) <= day <= date.today():
        raise UserError("Data płatności nie może być w przyszłości.")
    if not 16 <= len(form_key) <= 64:
        raise UserError("Odśwież stronę i spróbuj ponownie.")
    with transaction(conn):
        if conn.execute("SELECT 1 FROM payments WHERE form_key = ?", (form_key,)).fetchone():
            return
        row = get(conn, settlement_id)
        if row["cancelled_at"]:
            raise UserError("To rozliczenie jest anulowane.")
        if grosze > row["left"]:
            raise UserError(f"Do zapłaty zostało tylko {format_money(row['left'])}.")
        conn.execute(
            "INSERT INTO payments (form_key, settlement_id, amount, paid_on, notes, created_at, created_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (form_key, settlement_id, grosze, day.isoformat(), notes, int(time.time()), user_id),
        )


def cancel_payment(conn, user_id: int, payment_id: int, reason: str) -> int:
    """Anuluje błędny wpis. Zwraca numer rozliczenia."""
    reason = stock.clean_reason(reason, required=True)
    with transaction(conn):
        row = conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
        if row is None or row["cancelled_at"]:
            raise UserError("Tej płatności nie można anulować.")
        conn.execute(
            "UPDATE payments SET cancelled_at = ?, cancelled_by = ?, cancel_reason = ? WHERE id = ?",
            (int(time.time()), user_id, reason, payment_id),
        )
        return row["settlement_id"]
