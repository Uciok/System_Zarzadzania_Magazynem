"""Dokumenty do druku: kwit wagowy (KW), PZ i WZ. Wystawiane z zamkniętego ważenia, bez cen."""
import json
import time
from datetime import datetime

from . import intake, partners, stock, weighings
from .db import transaction
from .errors import UserError

TYPES = {"KW": "kwit wagowy", "PZ": "PZ", "WZ": "WZ"}
TITLES = {"KW": "Kwit wagowy", "PZ": "PZ – przyjęcie zewnętrzne", "WZ": "WZ – wydanie zewnętrzne"}
PAGE = 100

QUERY = """
    SELECT d.*, w.status AS weighing_status, w.end_reason AS weighing_reason, p.name AS partner,
           u.name AS cancelled_name
    FROM documents d JOIN weighings w ON w.id = d.weighing_id JOIN partners p ON p.id = w.partner_id
    LEFT JOIN users u ON u.id = d.cancelled_by
"""


# --- dane firmy ---

def company(conn):
    return conn.execute("SELECT * FROM company WHERE id = 1").fetchone()


def save_company(conn, data: dict) -> None:
    values = {name: weighings.clean_text(data[name], 150) for name in ("name", "street", "postal_code", "city", "phone")}
    if not all(values[name] for name in ("name", "street", "postal_code", "city")):
        raise UserError("Podaj nazwę, ulicę, kod pocztowy i miejscowość.")
    values["nip"] = partners.parse_nip(data["nip"])
    with transaction(conn):
        conn.execute(
            f"INSERT OR REPLACE INTO company (id, {', '.join(values)}) VALUES (1, {', '.join('?' * len(values))})",
            list(values.values()),
        )


# --- wystawianie ---

def types_for(weighing) -> list[str]:
    if weighing["status"] not in ("zamkniete", "wycofane"):
        return []
    return ["KW", "PZ" if weighing["direction"] == "przyjecie" else "WZ"]


def number(row) -> str:
    return f"{row['type']}/{row['seq']}/{row['year']}"


def for_weighing(conn, weighing) -> list[dict]:
    """Wystawione dokumenty oraz te, które można jeszcze wystawić."""
    found = {
        row["type"]: row for row in conn.execute(
            "SELECT * FROM documents WHERE weighing_id = ? AND cancelled_at IS NULL", (weighing["id"],))
    }
    result = []
    for kind in types_for(weighing):
        if kind in found:
            result.append({"type": kind, "id": found[kind]["id"], "number": number(found[kind])})
        elif weighing["status"] == "zamkniete":
            result.append({"type": kind, "id": None})
    return result


def _snapshot(conn, weighing, issued_by: str, issued_at: int) -> dict:
    firm = company(conn)
    if firm is None:
        raise UserError("Brakuje danych firmy. Administrator uzupełnia je w zakładce Firma.")
    partner = partners.get(conn, weighing["partner_id"])
    fields = ("name", "nip", "street", "postal_code", "city")
    incoming = weighing["direction"] == "przyjecie"
    first = {"kg": weighing["first_kg"], "at": weighing["first_at"], "user": weighing["first_user"]}
    second = {"kg": weighing["second_kg"], "at": weighing["second_at"], "user": weighing["second_user"]}
    exams = intake.exams(conn, weighing["id"])
    return {
        "company": {f: firm[f] for f in (*fields, "phone")},
        "partner": {f: partner[f] for f in fields},
        "direction": weighing["direction"], "commodity": weighing["commodity"], "contract": weighing["contract"],
        "vehicle": weighing["vehicle"], "driver": weighing["driver"], "notes": weighing["notes"],
        "gross": first if incoming else second, "tare": second if incoming else first,
        "net_kg": weighing["net_kg"], "bin": f"{weighing['section']} / {weighing['bin']}",
        "moisture": exams[-1]["moisture"] if exams else None,
        "weighing_id": weighing["id"], "issued_at": issued_at, "issued_by": issued_by,
    }


def issue(conn, user, weighing_id: int, kind: str) -> int:
    """Wystawia dokument. Jeśli już jest wystawiony, zwraca istniejący."""
    now = int(time.time())
    year = datetime.fromtimestamp(now).year
    with transaction(conn):
        weighing = weighings.get(conn, weighing_id)
        if kind not in types_for(weighing):
            raise UserError("Tego dokumentu nie można wystawić dla tego ważenia.")
        saved = conn.execute(
            "SELECT id FROM documents WHERE type = ? AND weighing_id = ? AND cancelled_at IS NULL", (kind, weighing_id)
        ).fetchone()
        if saved:
            return saved["id"]
        if weighing["status"] != "zamkniete":
            raise UserError("Dokument można wystawić tylko dla zamkniętego ważenia.")
        content = _snapshot(conn, weighing, user["name"], now)
        seq = 1 + conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM documents WHERE type = ? AND year = ?", (kind, year)
        ).fetchone()[0]
        return conn.execute(
            "INSERT INTO documents (type, year, seq, weighing_id, content, created_at, created_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (kind, year, seq, weighing_id, json.dumps(content, ensure_ascii=False), now, user["id"]),
        ).lastrowid


def _describe(row) -> dict:
    row = dict(row)
    row["number"] = number(row)
    row["void"] = None
    if row["cancelled_at"]:
        row["void"] = row["cancel_reason"]
    elif row["weighing_status"] == "wycofane":
        row["void"] = f"ważenie wycofane: {row['weighing_reason']}"
    return row


def get(conn, document_id: int) -> dict:
    row = conn.execute(QUERY + " WHERE d.id = ?", (document_id,)).fetchone()
    if row is None:
        raise UserError("Nie ma takiego dokumentu.")
    return {**_describe(row), "content": json.loads(row["content"])}


def listing(conn, kind: str = "", before: int | None = None):
    rows = conn.execute(
        QUERY + " WHERE (:kind = '' OR d.type = :kind) AND (:before IS NULL OR d.id < :before)"
        " ORDER BY d.id DESC LIMIT :limit",
        {"kind": kind if kind in TYPES else "", "before": before, "limit": PAGE + 1},
    ).fetchall()
    return [_describe(r) for r in rows[:PAGE]], rows[PAGE - 1]["id"] if len(rows) > PAGE else None


def cancel(conn, user_id: int, document_id: int, reason: str) -> None:
    """Anuluje dokument. Numer zostaje zajęty, a dla ważenia można wystawić nowy."""
    reason = stock.clean_reason(reason, required=True)
    with transaction(conn):
        if get(conn, document_id)["cancelled_at"]:
            raise UserError("Ten dokument jest już anulowany.")
        conn.execute(
            "UPDATE documents SET cancelled_at = ?, cancelled_by = ?, cancel_reason = ? WHERE id = ?",
            (int(time.time()), user_id, reason, document_id),
        )
