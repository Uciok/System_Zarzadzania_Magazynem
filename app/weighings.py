"""Ważenie pojazdów. Netto to różnica dwóch ważeń, a zamknięcie zmienia stan pola."""
import sqlite3
import time

from . import contracts, stock, warehouse
from .db import transaction
from .errors import UserError

DIRECTIONS = {"przyjecie": "Przyjęcie", "wydanie": "Wydanie"}
STATUSES = {
    "otwarte": "Otwarte", "zamkniete": "Zamknięte", "anulowane": "Anulowane", "wycofane": "Wycofane",
    "odmowa": "Odmowa przyjęcia", "zwrot": "Zwrot do dostawcy",
}
# przyjęcie: pełny pojazd, potem pusty; wydanie: pusty, potem pełny
LABELS = {
    "przyjecie": ("Ważenie 1, pełny pojazd (brutto)", "Ważenie 2, pusty pojazd (tara)"),
    "wydanie": ("Ważenie 1, pusty pojazd (tara)", "Ważenie 2, pełny pojazd (brutto)"),
}
ROLE = {"przyjecie": "is_supplier", "wydanie": "is_recipient"}
MAX_VEHICLE_KG = 100_000
PAGE = 50

QUERY = """
    SELECT w.*, p.name AS partner, c.name AS commodity, k.number AS contract, b.name AS bin, s.code AS section,
           u0.name AS initial_user, u1.name AS first_user, u2.name AS second_user, u3.name AS end_user
    FROM weighings w JOIN partners p ON p.id = w.partner_id JOIN commodities c ON c.id = w.commodity_id
    JOIN users u1 ON u1.id = w.first_user_id
    LEFT JOIN contracts k ON k.id = w.contract_id
    LEFT JOIN users u0 ON u0.id = w.initial_user_id
    LEFT JOIN users u2 ON u2.id = w.second_user_id LEFT JOIN users u3 ON u3.id = w.end_user_id
    LEFT JOIN bins b ON b.id = w.bin_id LEFT JOIN sections s ON s.id = b.section_id
"""


def get(conn, weighing_id: int):
    row = conn.execute(QUERY + " WHERE w.id = ?", (weighing_id,)).fetchone()
    if row is None:
        raise UserError("Nie ma takiego ważenia.")
    return row


def open_list(conn):
    return conn.execute(QUERY + " WHERE w.status = 'otwarte' ORDER BY w.id").fetchall()


def finished_list(conn, before: int | None = None):
    """Najnowsze zakończone ważenia oraz numer, od którego zaczyna się następna strona."""
    rows = conn.execute(
        QUERY + " WHERE w.status <> 'otwarte' AND (:before IS NULL OR w.id < :before) ORDER BY w.id DESC LIMIT :limit",
        {"before": before, "limit": PAGE + 1},
    ).fetchall()
    return rows[:PAGE], rows[PAGE - 1]["id"] if len(rows) > PAGE else None


def partners_for(conn, direction: str):
    rows = conn.execute(f"SELECT * FROM partners WHERE active = 1 AND {ROLE[direction]} = 1").fetchall()
    return sorted(rows, key=lambda r: (r["name_key"], r["city_key"]))


def bins_for(conn, weighing):
    """Pola pasujące do ważenia. Wydać można tylko z pola, w którym coś jest."""
    rows = conn.execute(
        warehouse.BIN_QUERY + " WHERE b.active = 1 AND b.commodity_id = ? ORDER BY b.section_id, b.name_key",
        (weighing["commodity_id"],),
    ).fetchall()
    return [r for r in rows if r["kg"] or weighing["direction"] == "przyjecie"]


def vehicle_kg(text: str) -> int:
    kg = stock.parse_kg(text)
    if kg > MAX_VEHICLE_KG:
        raise UserError("Masa pojazdu jest za duża. Sprawdź, czy nie ma pomyłki.")
    return kg


def _vehicle(text: str) -> tuple[str, str]:
    vehicle = " ".join(text.split()).upper()
    vehicle_key = "".join(c for c in vehicle if c.isalnum())
    if not vehicle_key:
        raise UserError("Podaj numer rejestracyjny pojazdu.")
    if len(vehicle) > 30:
        raise UserError("Numer rejestracyjny jest za długi.")
    return vehicle, vehicle_key


def clean_text(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) > limit:
        raise UserError("Jedno z pól jest za długie.")
    return text


def start(conn, user_id: int, direction: str, data: dict) -> int:
    """Ważenie 1. Zwraca numer ważenia."""
    if direction not in DIRECTIONS:
        raise UserError("Nie ma takiego rodzaju ważenia.")
    vehicle, vehicle_key = _vehicle(data["vehicle"])
    first_kg = vehicle_kg(data["first_kg"])
    driver, notes = clean_text(data["driver"], 100), clean_text(data["notes"], 300)
    if not 16 <= len(data["form_key"]) <= 64:
        raise UserError("Odśwież stronę i spróbuj ponownie.")
    with transaction(conn):
        saved = conn.execute("SELECT id FROM weighings WHERE form_key = ?", (data["form_key"],)).fetchone()
        if saved:
            return saved["id"]
        partner = conn.execute("SELECT * FROM partners WHERE id = ?", (data["partner_id"],)).fetchone()
        if partner is None or not partner["active"] or not partner[ROLE[direction]]:
            raise UserError("Wybierz dostawcę." if direction == "przyjecie" else "Wybierz odbiorcę.")
        commodity = conn.execute("SELECT * FROM commodities WHERE id = ?", (data["commodity_id"],)).fetchone()
        if commodity is None or not commodity["active"]:
            raise UserError("Wybierz gatunek.")
        contract_id = contracts.check_for_weighing(
            conn, data["contract_id"], direction, partner["id"], commodity["id"]
        )
        try:
            return conn.execute(
                "INSERT INTO weighings (form_key, direction, stage, partner_id, commodity_id, vehicle, vehicle_key, driver,"
                " notes, first_kg, first_at, first_user_id, contract_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (data["form_key"], direction, "badanie" if direction == "przyjecie" else "wazenie2", partner["id"], commodity["id"], vehicle, vehicle_key, driver, notes,
                 first_kg, int(time.time()), user_id, contract_id),
            ).lastrowid
        except sqlite3.IntegrityError:
            raise UserError("Ten pojazd ma już otwarte ważenie.")


def finish(conn, user_id: int, weighing_id: int, second_kg: str, bin_id: int, form_key: str) -> None:
    """Ważenie 2: liczy netto i zmienia stan pola."""
    second = vehicle_kg(second_kg)
    with transaction(conn):
        if stock.already_saved(conn, form_key):
            return
        row = get(conn, weighing_id)
        if row["status"] != "otwarte":
            raise UserError("To ważenie jest już zakończone.")
        if row["stage"] != "wazenie2":
            raise UserError("Najpierw potrzebny jest dobry wynik badania.")
        incoming = row["direction"] == "przyjecie"
        net = row["first_kg"] - second if incoming else second - row["first_kg"]
        if net <= 0:
            raise UserError(
                "Pusty pojazd musi ważyć mniej niż pełny. Sprawdź masę z wyświetlacza."
            )
        target = stock.active_bin(conn, bin_id)
        if target["commodity_id"] != row["commodity_id"]:
            raise UserError("W tym polu jest inny gatunek.")
        if not incoming and net > target["kg"]:
            raise UserError("W polu nie ma tyle zboża.")
        operation_id = stock.record(
            conn, form_key, row["direction"], f"Ważenie {weighing_id}", user_id, [(target, net if incoming else -net)]
        )
        conn.execute(
            "UPDATE weighings SET status = 'zamkniete', second_kg = ?, second_at = ?, second_user_id = ?, net_kg = ?,"
            " bin_id = ?, operation_id = ? WHERE id = ?",
            (second, int(time.time()), user_id, net, target["id"], operation_id, weighing_id),
        )


def set_contract(conn, weighing_id: int, contract_id: str) -> None:
    """Zmienia kontrakt otwartego ważenia. Pusta wartość oznacza ważenie bez kontraktu."""
    with transaction(conn):
        row = get(conn, weighing_id)
        if row["status"] != "otwarte":
            raise UserError("Kontrakt można zmienić tylko w otwartym ważeniu.")
        new = contracts.check_for_weighing(
            conn, contract_id, row["direction"], row["partner_id"], row["commodity_id"]
        )
        conn.execute("UPDATE weighings SET contract_id = ? WHERE id = ?", (new, weighing_id))


def cancel(conn, user_id: int, weighing_id: int, reason: str) -> None:
    """Anuluje otwarte ważenie. Stan się nie zmienia."""
    reason = stock.clean_reason(reason, required=True)
    with transaction(conn):
        if get(conn, weighing_id)["status"] != "otwarte":
            raise UserError("Anulować można tylko otwarte ważenie.")
        if conn.execute("SELECT 1 FROM fumigations WHERE weighing_id = ?", (weighing_id,)).fetchone():
            raise UserError("Po rozpoczęciu gazowania nie można anulować, bo dostawca za nie płaci. Użyj zwrotu.")
        end(conn, weighing_id, "anulowane", reason, user_id)


def reverse(conn, user_id: int, weighing_id: int, reason: str, form_key: str) -> None:
    """Wycofuje zamknięte ważenie ruchem przeciwnym."""
    reason = stock.clean_reason(reason, required=True)
    with transaction(conn):
        if stock.already_saved(conn, form_key):
            return
        row = get(conn, weighing_id)
        if row["status"] != "zamkniete":
            raise UserError("Wycofać można tylko zamknięte ważenie.")
        if conn.execute(
            "SELECT 1 FROM settlements WHERE weighing_id = ? AND cancelled_at IS NULL", (weighing_id,)
        ).fetchone():
            raise UserError("Ważenie jest rozliczone. Najpierw anuluj rozliczenie.")
        target = warehouse.get_bin(conn, row["bin_id"])
        if not target["active"] or target["commodity_id"] != row["commodity_id"]:
            raise UserError("Pole z tego ważenia jest wyłączone albo ma teraz inny gatunek.")
        change = -row["net_kg"] if row["direction"] == "przyjecie" else row["net_kg"]
        if target["kg"] + change < 0:
            raise UserError("Nie można wycofać: tego zboża nie ma już w polu.")
        stock.record(conn, form_key, "wycofanie", f"Ważenie {weighing_id}: {reason}", user_id, [(target, change)])
        end(conn, weighing_id, "wycofane", reason, user_id)


def end(conn, weighing_id, status, reason, user_id) -> None:
    conn.execute(
        "UPDATE weighings SET status = ?, end_reason = ?, end_at = ?, end_user_id = ? WHERE id = ?",
        (status, reason, int(time.time()), user_id, weighing_id),
    )
