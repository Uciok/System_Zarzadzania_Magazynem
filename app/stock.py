"""Stan magazynu: ruchy, przesunięcia i korekty. Wszystko w całych kilogramach."""
import time

from .db import transaction
from .errors import UserError
from .warehouse import BIN_QUERY, get_bin

MAX_KG = 99_999_999
PAGE = 100
KINDS = {
    "korekta": "Korekta", "przesuniecie": "Przesunięcie", "przyjecie": "Przyjęcie", "wydanie": "Wydanie",
    "wycofanie": "Wycofanie ważenia",
}


def parse_kg(text: str, allow_zero: bool = False) -> int:
    """Całe kilogramy. Spacje są dozwolone, kropka i przecinek nie, bo są niejednoznaczne."""
    digits = "".join(text.split())
    if not (digits.isascii() and digits.isdigit()):
        raise UserError("Wpisz masę w całych kilogramach, np. 12500.")
    kg = int(digits[:20])
    if kg > MAX_KG:
        raise UserError("Masa jest za duża.")
    if kg == 0 and not allow_zero:
        raise UserError("Masa musi być większa od zera.")
    return kg


def clean_reason(text: str, required: bool) -> str:
    text = " ".join(text.split())
    if required and not text:
        raise UserError("Podaj powód.")
    if len(text) > 200:
        raise UserError("Opis jest za długi.")
    return text


def active_bin(conn, bin_id: int):
    row = get_bin(conn, bin_id)
    if not row["active"]:
        raise UserError("To pole jest wyłączone.")
    if row["commodity_id"] is None:
        raise UserError(f"Pole {row['section']} / {row['name']} nie ma gatunku. Najpierw go ustaw.")
    return row


def already_saved(conn, form_key: str) -> bool:
    """Ten sam formularz wysłany drugi raz (podwójne kliknięcie) nie tworzy drugiej operacji."""
    if not 16 <= len(form_key) <= 64:
        raise UserError("Odśwież stronę i spróbuj ponownie.")
    return conn.execute("SELECT 1 FROM operations WHERE form_key = ?", (form_key,)).fetchone() is not None


def record(conn, form_key, kind, reason, user_id, moves) -> int:
    cursor = conn.execute(
        "INSERT INTO operations (form_key, kind, reason, user_id, created_at) VALUES (?, ?, ?, ?, ?)",
        (form_key, kind, reason, user_id, int(time.time())),
    )
    operation_id = cursor.lastrowid
    for row, kg in moves:
        conn.execute(
            "INSERT INTO movements (operation_id, bin_id, commodity_id, kg) VALUES (?, ?, ?, ?)",
            (operation_id, row["id"], row["commodity_id"], kg),
        )
    return operation_id


def correct(conn, user_id: int, bin_id: int, actual: str, seen: str, reason: str, form_key: str) -> None:
    """Ustawia stan na faktyczny. `seen` to stan, który użytkownik widział w formularzu."""
    actual_kg, seen_kg = parse_kg(actual, allow_zero=True), parse_kg(seen, allow_zero=True)
    reason = clean_reason(reason, required=True)
    with transaction(conn):
        if already_saved(conn, form_key):
            return
        row = active_bin(conn, bin_id)
        if row["kg"] != seen_kg:
            raise UserError("Stan pola zmienił się w międzyczasie. Sprawdź go i wpisz korektę jeszcze raz.")
        if actual_kg == row["kg"]:
            raise UserError("Podany stan jest taki sam jak obecny.")
        record(conn, form_key, "korekta", reason, user_id, [(row, actual_kg - row["kg"])])


def transfer(conn, user_id: int, from_id: int, to_id: int, kg: str, reason: str, form_key: str) -> None:
    amount = parse_kg(kg)
    reason = clean_reason(reason, required=False)
    with transaction(conn):
        if already_saved(conn, form_key):
            return
        source, target = active_bin(conn, from_id), active_bin(conn, to_id)
        if from_id == to_id:
            raise UserError("Wybierz inne pole docelowe.")
        if source["commodity_id"] != target["commodity_id"]:
            raise UserError("Pola mają różne gatunki zboża.")
        if amount > source["kg"]:
            raise UserError("W polu nie ma tyle zboża.")
        record(conn, form_key, "przesuniecie", reason, user_id, [(source, -amount), (target, amount)])


def totals(conn):
    return conn.execute(
        "SELECT c.id, c.name, SUM(m.kg) AS kg FROM movements m JOIN commodities c ON c.id = m.commodity_id"
        " GROUP BY c.id HAVING SUM(m.kg) <> 0 ORDER BY c.id"
    ).fetchall()


def targets(conn, source):
    """Pola, do których można przesunąć zboże z podanego pola."""
    return conn.execute(
        BIN_QUERY + " WHERE b.active = 1 AND b.commodity_id = ? AND b.id <> ? ORDER BY b.section_id, b.name_key",
        (source["commodity_id"], source["id"]),
    ).fetchall()


def history(conn, bin_id: int | None = None, before: int | None = None):
    """Najnowsze ruchy oraz numer, od którego zaczyna się następna strona."""
    rows = conn.execute(
        "SELECT m.id, m.kg, o.kind, o.reason, o.created_at, u.name AS user, m.commodity_id, c.name AS commodity,"
        " b.name AS bin, s.code AS section"
        " FROM movements m JOIN operations o ON o.id = m.operation_id JOIN users u ON u.id = o.user_id"
        " JOIN commodities c ON c.id = m.commodity_id JOIN bins b ON b.id = m.bin_id"
        " JOIN sections s ON s.id = b.section_id"
        " WHERE (:bin IS NULL OR m.bin_id = :bin) AND (:before IS NULL OR m.id < :before)"
        " ORDER BY m.id DESC LIMIT :limit",
        {"bin": bin_id, "before": before, "limit": PAGE + 1},
    ).fetchall()
    more = rows[PAGE - 1]["id"] if len(rows) > PAGE else None
    return rows[:PAGE], more
