"""Badanie zboża na wadze, odmowa, gazowanie na pojeździe i zwrot."""
import re
import time
from datetime import datetime, timedelta

from . import stock, warehouse, weighings
from .db import transaction
from .errors import UserError

RESULTS = {"ok": "Dobre", "odmowa": "Odmowa przyjęcia", "gazowanie": "Do gazowania", "zwrot": "Zwrot do dostawcy"}
MAX_FEE = 10_000_000  # 100 000 zł w groszach


def exams(conn, weighing_id: int):
    return conn.execute(
        "SELECT e.*, u.name AS user FROM exams e JOIN users u ON u.id = e.user_id WHERE weighing_id = ? ORDER BY nr",
        (weighing_id,),
    ).fetchall()


def fumigation(conn, weighing_id: int):
    return conn.execute(
        "SELECT f.*, u1.name AS started_by, u2.name AS responsible FROM fumigations f"
        " JOIN users u1 ON u1.id = f.started_by_id JOIN users u2 ON u2.id = f.responsible_id WHERE weighing_id = ?",
        (weighing_id,),
    ).fetchone()


def gassing_list(conn):
    """Pojazdy w gazowaniu, także te czekające na jego rozpoczęcie."""
    return conn.execute(
        "SELECT w.id, w.vehicle, p.name AS partner, c.name AS commodity, f.started_at, f.planned_end,"
        " u.name AS responsible FROM weighings w JOIN partners p ON p.id = w.partner_id"
        " JOIN commodities c ON c.id = w.commodity_id LEFT JOIN fumigations f ON f.weighing_id = w.id"
        " LEFT JOIN users u ON u.id = f.responsible_id"
        " WHERE w.status = 'otwarte' AND w.stage = 'gazowanie' ORDER BY f.planned_end"
    ).fetchall()


def parse_money(text: str) -> int:
    match = re.fullmatch(r"([0-9]{1,9})(?:[.,]([0-9]{1,2}))?", "".join(text.split()).removesuffix("zł"))
    if not match:
        raise UserError("Wpisz kwotę w złotych, np. 250 albo 250,50.")
    grosze = int(match[1]) * 100 + int((match[2] or "").ljust(2, "0"))
    if grosze > MAX_FEE:
        raise UserError("Kwota jest za duża.")
    return grosze


def _open(conn, weighing_id: int, stage: str, message: str):
    row = weighings.get(conn, weighing_id)
    if row["status"] != "otwarte" or row["stage"] != stage:
        raise UserError(message)
    return row


def _set_stage(conn, weighing_id: int, stage: str) -> None:
    conn.execute("UPDATE weighings SET stage = ? WHERE id = ?", (stage, weighing_id))


def reasons(moisture: int, limit: int, dirty: bool, pests: bool) -> list[str]:
    found = []
    if moisture > limit:
        found.append("za wysoka wilgotność")
    if dirty:
        found.append("dużo zanieczyszczeń")
    if pests:
        found.append("robaki")
    return found


def examine(conn, user_id: int, weighing_id: int, moisture: str, dirty: str, pests: str, notes: str) -> str:
    """Zapisuje badanie i zwraca jego wynik. Mokre albo brudne zboże jest odrzucane, a nie gazowane."""
    value = warehouse.parse_percent(moisture)
    if dirty not in ("0", "1") or pests not in ("0", "1"):
        raise UserError("Zaznacz ocenę zanieczyszczeń i robaków.")
    is_dirty, has_pests = dirty == "1", pests == "1"
    notes = weighings.clean_text(notes, 300)
    with transaction(conn):
        row = _open(conn, weighing_id, "badanie", "To ważenie nie czeka na badanie.")
        limit = conn.execute("SELECT max_moisture FROM commodities WHERE id = ?", (row["commodity_id"],)).fetchone()[0]
        nr = 1 + conn.execute("SELECT COUNT(*) FROM exams WHERE weighing_id = ?", (weighing_id,)).fetchone()[0]
        bad = reasons(value, limit, is_dirty, has_pests)
        if not bad:
            result = "ok"
        elif nr == 2:
            result = "zwrot"
        else:
            result = "gazowanie" if bad == ["robaki"] else "odmowa"
        conn.execute(
            "INSERT INTO exams (weighing_id, nr, moisture, limit_value, dirty, pests, notes, result, user_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (weighing_id, nr, value, limit, is_dirty, has_pests, notes, result, user_id, int(time.time())),
        )
        if result == "ok":
            _set_stage(conn, weighing_id, "wazenie2")
        elif result == "gazowanie":
            _set_stage(conn, weighing_id, "gazowanie")
        else:
            weighings.end(conn, weighing_id, result, ", ".join(bad).capitalize(), user_id)
        return result


def _responsible(conn, user_id: str) -> int:
    row = conn.execute("SELECT id FROM users WHERE id = ? AND active = 1", (user_id,)).fetchone()
    if row is None:
        raise UserError("Wybierz osobę odpowiedzialną.")
    return row["id"]


def start_fumigation(conn, user_id: int, weighing_id: int, planned_end: str, responsible_id: str, notes: str) -> None:
    now = int(time.time())
    try:
        end = datetime.strptime(planned_end[:16], "%Y-%m-%dT%H:%M")
    except ValueError:
        raise UserError("Podaj planowany koniec gazowania.")
    if not datetime.fromtimestamp(now) < end < datetime.fromtimestamp(now) + timedelta(days=60):
        raise UserError("Planowany koniec musi być w przyszłości, najdalej za 60 dni.")
    notes = weighings.clean_text(notes, 300)
    with transaction(conn):
        _open(conn, weighing_id, "gazowanie", "Ten pojazd nie czeka na gazowanie.")
        if fumigation(conn, weighing_id):
            raise UserError("Gazowanie jest już rozpoczęte.")
        conn.execute(
            "INSERT INTO fumigations (weighing_id, started_at, started_by_id, planned_end, responsible_id, notes)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (weighing_id, now, user_id, int(end.timestamp()), _responsible(conn, responsible_id), notes),
        )


def change_responsible(conn, weighing_id: int, responsible_id: str) -> None:
    with transaction(conn):
        row = fumigation(conn, weighing_id)
        if row is None or row["confirmed_at"]:
            raise UserError("Ten pojazd nie jest w trakcie gazowania.")
        conn.execute(
            "UPDATE fumigations SET responsible_id = ? WHERE weighing_id = ?",
            (_responsible(conn, responsible_id), weighing_id),
        )


def confirm_fumigation(conn, user_id: int, weighing_id: int, ended: bool, aired: bool, fee: str, note: str) -> None:
    """Koniec potwierdza tylko osoba odpowiedzialna. Przed planowanym końcem musi podać powód."""
    now = int(time.time())
    grosze = parse_money(fee)
    note = weighings.clean_text(note, 300)
    if not (ended and aired):
        raise UserError("Potwierdź koniec gazowania i przewietrzenie.")
    with transaction(conn):
        _open(conn, weighing_id, "gazowanie", "Ten pojazd nie jest w trakcie gazowania.")
        row = fumigation(conn, weighing_id)
        if row is None:
            raise UserError("Gazowanie nie zostało rozpoczęte.")
        if row["responsible_id"] != user_id:
            raise UserError("Koniec gazowania może potwierdzić tylko osoba odpowiedzialna.")
        if now < row["planned_end"] and not note:
            raise UserError("Planowany koniec jeszcze nie minął. Podaj w uwagach powód wcześniejszego zakończenia.")
        conn.execute(
            "UPDATE fumigations SET confirmed_at = ?, confirm_note = ?, fee = ? WHERE weighing_id = ?",
            (now, note, grosze, weighing_id),
        )
        _set_stage(conn, weighing_id, "powrot")


def reweigh(conn, user_id: int, weighing_id: int, first_kg: str) -> None:
    """Ważenie 1 od nowa po gazowaniu. Poprzednie zostaje w historii."""
    kg = weighings.vehicle_kg(first_kg)
    with transaction(conn):
        row = _open(conn, weighing_id, "powrot", "Ten pojazd nie czeka na ponowne ważenie.")
        conn.execute(
            "UPDATE weighings SET initial_kg = first_kg, initial_at = first_at, initial_user_id = first_user_id,"
            " first_kg = ?, first_at = ?, first_user_id = ?, stage = 'badanie' WHERE id = ?",
            (kg, int(time.time()), user_id, row["id"]),
        )


def give_back(conn, user_id: int, weighing_id: int, reason: str) -> None:
    """Zwrot po gazowaniu bez dokończenia przyjęcia. Opłata za gazowanie zostaje."""
    reason = stock.clean_reason(reason, required=True)
    with transaction(conn):
        row = weighings.get(conn, weighing_id)
        gassing = fumigation(conn, weighing_id)
        if row["status"] != "otwarte" or gassing is None or not gassing["confirmed_at"]:
            raise UserError("Zwrot jest możliwy po zakończeniu gazowania.")
        weighings.end(conn, weighing_id, "zwrot", reason, user_id)
