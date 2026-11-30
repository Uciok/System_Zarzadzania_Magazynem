"""Kontrahenci: dostawcy i odbiorcy."""
import sqlite3

from .db import text_key, transaction
from .errors import UserError

KINDS = {  # wybór w formularzu -> (dostawca, odbiorca)
    "dostawca": (1, 0), "odbiorca": (0, 1), "oba": (1, 1),
}
ROLES = {"dostawcy": "is_supplier", "odbiorcy": "is_recipient"}
LIMITS = {"name": 150, "street": 120, "postal_code": 12, "city": 80, "phone": 40, "email": 120, "notes": 500}


class Duplicate(UserError):
    """Taki kontrahent już jest w bazie."""

    def __init__(self, text: str, row):
        super().__init__(text)
        self.row = row


def parse_nip(text: str) -> str | None:
    digits = "".join(text.split()).replace("-", "").upper().removeprefix("PL")
    if not digits:
        return None
    if not (digits.isascii() and digits.isdigit() and len(digits) == 10):
        raise UserError("NIP musi mieć 10 cyfr.")
    check = sum(int(d) * w for d, w in zip(digits, (6, 5, 7, 2, 3, 4, 5, 6, 7))) % 11
    if check != int(digits[9]) or digits == "0" * 10:
        raise UserError("NIP jest nieprawidłowy. Sprawdź, czy nie ma w nim pomyłki.")
    return digits


def get(conn, partner_id: int):
    row = conn.execute("SELECT * FROM partners WHERE id = ?", (partner_id,)).fetchone()
    if row is None:
        raise UserError("Nie ma takiego kontrahenta.")
    return row


def search(conn, text: str = "", role: str = ""):
    words = text_key(text).split()
    rows = conn.execute("SELECT * FROM partners").fetchall()
    if role in ROLES:
        rows = [r for r in rows if r[ROLES[role]]]
    found = []
    for row in rows:
        content = f"{row['name_key']} {row['city_key']} {row['nip'] or ''} {row['phone']}"
        if all(word in content or (word.replace("-", "") or word) in content for word in words):
            found.append(row)
    return sorted(found, key=lambda r: (not r["active"], r["name_key"], r["city_key"]))


def save(conn, data: dict, partner_id: int | None = None) -> None:
    values = {}
    for field, limit in LIMITS.items():
        values[field] = " ".join(data[field].split())
        if len(values[field]) > limit:
            raise UserError("Jedno z pól jest za długie.")
    if not values["name"]:
        raise UserError("Podaj nazwę albo imię i nazwisko.")
    if data["role"] not in KINDS:
        raise UserError("Zaznacz, czy to dostawca, odbiorca, czy jedno i drugie.")
    if values["email"] and ("@" not in values["email"] or " " in values["email"]):
        raise UserError("Adres e-mail jest nieprawidłowy.")
    values["is_supplier"], values["is_recipient"] = KINDS[data["role"]]
    values["nip"] = parse_nip(data["nip"])
    values["name_key"], values["city_key"] = text_key(values["name"]), text_key(values["city"])

    columns = list(values)
    try:
        with transaction(conn):
            if partner_id is None:
                conn.execute(
                    f"INSERT INTO partners ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                    list(values.values()),
                )
            else:
                get(conn, partner_id)
                conn.execute(
                    f"UPDATE partners SET {', '.join(c + ' = ?' for c in columns)} WHERE id = ?",
                    [*values.values(), partner_id],
                )
    except sqlite3.IntegrityError as error:
        if "partners.nip" in str(error):
            row = conn.execute("SELECT * FROM partners WHERE nip = ?", (values["nip"],)).fetchone()
            raise Duplicate("Kontrahent z tym numerem NIP już istnieje.", row)
        row = conn.execute(
            "SELECT * FROM partners WHERE name_key = ? AND city_key = ?", (values["name_key"], values["city_key"])
        ).fetchone()
        raise Duplicate("Kontrahent o tej nazwie z tej miejscowości już istnieje.", row)


def role_of(row) -> str:
    return next(k for k, v in KINDS.items() if v == (row["is_supplier"], row["is_recipient"]))


def missing_role(row, role: str) -> str | None:
    """Rola z formularza, której istniejący kontrahent jeszcze nie ma."""
    if not row["active"] or role not in KINDS or role_of(row) in ("oba", role):
        return None
    return "odbiorca" if row["is_supplier"] else "dostawca"


def add_role(conn, partner_id: int, role: str) -> None:
    """Dodaje rolę, nie ruszając pozostałych danych."""
    if role not in ("dostawca", "odbiorca"):
        raise UserError("Nie ma takiej roli.")
    with transaction(conn):
        if not get(conn, partner_id)["active"]:
            raise UserError("Ten kontrahent jest wyłączony.")
        column = "is_supplier" if role == "dostawca" else "is_recipient"
        conn.execute(f"UPDATE partners SET {column} = 1 WHERE id = ?", (partner_id,))


def set_active(conn, partner_id: int, active: bool) -> None:
    with transaction(conn):
        get(conn, partner_id)
        conn.execute("UPDATE partners SET active = ? WHERE id = ?", (int(active), partner_id))
