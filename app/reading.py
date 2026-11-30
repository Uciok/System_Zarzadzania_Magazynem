"""Odczyt danych dla Claude (MCP) i asystenta na stronie. Połączenie nie pozwala niczego zmienić."""
import sqlite3
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Literal

from . import contracts, db, documents, intake, settlements, stock, warehouse, weighings
from .errors import UserError
from .web import format_date, format_money, format_percent, format_time

LIMIT = 200

# Tych kolumn odczyt nigdy nie odda: w ich miejscu baza zwraca NULL.
HIDDEN = {
    "users": {"login", "login_key", "name", "password_hash"},
    "partners": {"nip", "street", "postal_code", "phone", "email", "notes"},
    "weighings": {"driver", "notes"},
    "exams": {"notes"},
    "fumigations": {"notes", "confirm_note"},
    "contracts": {"notes"},
    "settlements": {"notes"},
    "payments": {"notes"},
    "documents": {"content"},
}
# Tych tabel nie czyta wcale.
CLOSED = {"sessions", "company", "contract_changes"}
STAGES = {
    "badanie": "czeka na badanie", "gazowanie": "gazowanie", "powrot": "po gazowaniu, wraca na wagę",
    "wazenie2": "czeka na ważenie 2",
}

def _authorize(action, first, second, *_):
    if action == sqlite3.SQLITE_READ:
        if first in CLOSED:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_IGNORE if second in HIDDEN.get(first, ()) else sqlite3.SQLITE_OK
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_TRANSACTION):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def connect() -> sqlite3.Connection:
    """Połączenie, którym nie da się niczego zmienić ani odczytać ukrytych danych."""
    path = db.db_path().resolve()
    if not path.is_file():
        raise UserError("Nie ma bazy danych. Najpierw uruchom aplikację.")
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    conn.set_authorizer(_authorize)
    return conn


@contextmanager
def reading():
    """Jedna spójna migawka danych na czas jednego pytania."""
    try:
        conn = connect()
        try:
            conn.execute("BEGIN")
            yield conn
        finally:
            conn.close()
    except sqlite3.Error:
        raise UserError("Nie można odczytać bazy. Uruchom aplikację w aktualnej wersji i spróbuj ponownie.")


def _plain(text: str) -> str:
    return text.replace(" ", " ")


def _zl(grosze: int) -> str:
    return _plain(format_money(grosze))


def _day(text: str) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise UserError("Podaj datę jako RRRR-MM-DD.")


def _range(od: str, do: str) -> tuple[int, int]:
    """Znaczniki czasu: od początku pierwszego dnia do początku dnia po ostatnim."""
    start, end = _day(od), _day(do)
    if start and end and start > end:
        raise UserError("Data początkowa jest po końcowej.")
    try:
        first = int(datetime.combine(start, datetime.min.time()).timestamp()) if start else 0
        last = int(datetime.combine(end + timedelta(days=1), datetime.min.time()).timestamp()) if end else 2**53
    except (OverflowError, ValueError, OSError):
        raise UserError("Data jest poza zakresem.")
    return first, last


def _limit(value: int) -> int:
    return max(1, min(value, LIMIT))


def _cut(rows: list, limit: int) -> dict:
    return {"liczba_pokazanych": len(rows[:limit]), "jest_wiecej": len(rows) > limit, "pozycje": rows[:limit]}


def _has(text: str, *values) -> bool:
    words = db.text_key(text).split()
    content = db.text_key(" ".join(v or "" for v in values))
    return all(word in content for word in words)


def _weighing(w) -> dict:
    return {
        "nr": w["id"], "rodzaj": weighings.DIRECTIONS[w["direction"]], "stan": weighings.STATUSES[w["status"]],
        "etap": STAGES[w["stage"]] if w["status"] == "otwarte" else None,
        "kontrahent": w["partner"], "gatunek": w["commodity"], "pojazd": w["vehicle"], "kontrakt": w["contract"],
        "wazenie_1_masa_pojazdu_kg": w["first_kg"], "wazenie_1_czas": format_time(w["first_at"]),
        "wazenie_2_masa_pojazdu_kg": w["second_kg"], "wazenie_2_czas": format_time(w["second_at"]) if w["second_at"] else None,
        "netto_kg": w["net_kg"],  # masa samego zboża, znana po ważeniu 2
        "pole": f"{w['section']} / {w['bin']}" if w["bin"] else None,
        "powod_zakonczenia": w["end_reason"] or None,
        "czas_zakonczenia": format_time(w["end_at"]) if w["end_at"] else None,
    }


def _contract(k) -> dict:
    late = bool(k["is_open"]) and k["deadline"] < date.today().isoformat() and k["left_kg"] > 0
    return {
        "numer": k["number"], "rodzaj": contracts.KINDS[k["kind"]], "kontrahent": k["partner"],
        "gatunek": k["commodity"], "cena_za_tone": _zl(k["price"]), "termin": format_date(k["deadline"]),
        "po_terminie": late, "ilosc_kg": k["quantity_kg"], "zrealizowano_kg": k["done_kg"],
        "zostalo_kg": max(k["left_kg"], 0), "przekroczono_o_kg": max(-k["left_kg"], 0),
        "procent_realizacji": k["done_kg"] * 100 // k["quantity_kg"], "otwarty": bool(k["is_open"]),
        "wazenia_w_trakcie": k["open_count"],
    }


def stan_magazynu() -> dict:
    """Aktualny stan: zapas razem i według gatunków oraz ilość w każdym polu. Podaje też próg wilgotności gatunków."""
    with reading() as conn:
        totals = stock.totals(conn)
        return {
            "czas": format_time(int(time.time())),
            "razem_kg": sum(t["kg"] for t in totals),
            "wedlug_gatunkow": [{"gatunek": t["name"], "kg": t["kg"]} for t in totals],
            "sekcje": [{
                "sekcja": s["code"], "opis": s["description"],
                "pola": [{"pole": b["name"], "gatunek": b["commodity"], "kg": b["kg"], "aktywne": bool(b["active"])}
                         for b in s["bins"]],
            } for s in warehouse.sections(conn)],
            "gatunki": [{"gatunek": c["name"], "najwyzsza_wilgotnosc": format_percent(c["max_moisture"]),
                         "aktywny": bool(c["active"])} for c in warehouse.commodities(conn)],
        }


def obrot(od: str = "", do: str = "") -> dict:
    """Ile zboża przyjęto i wydano według gatunków (suma netto zamkniętych ważeń). Daty są włącznie, puste = bez granicy.

    Liczy się dzień zamknięcia ważenia. Nie obejmuje korekt, przesunięć ani ważeń wycofanych.
    """
    first, last = _range(od, do)
    with reading() as conn:
        rows = conn.execute(
            "SELECT c.name, SUM(CASE WHEN w.direction = 'przyjecie' THEN w.net_kg ELSE 0 END) AS incoming,"
            " SUM(CASE WHEN w.direction = 'wydanie' THEN w.net_kg ELSE 0 END) AS outgoing,"
            " SUM(w.direction = 'przyjecie') AS n_in, SUM(w.direction = 'wydanie') AS n_out"
            " FROM weighings w JOIN commodities c ON c.id = w.commodity_id"
            " WHERE w.status = 'zamkniete' AND w.second_at >= ? AND w.second_at < ? GROUP BY c.id ORDER BY c.id",
            (first, last),
        ).fetchall()
        return {
            "od": od or None, "do": do or None,
            "przyjeto_razem_kg": sum(r["incoming"] for r in rows), "wydano_razem_kg": sum(r["outgoing"] for r in rows),
            "wedlug_gatunkow": [{
                "gatunek": r["name"], "przyjeto_kg": r["incoming"], "liczba_przyjec": r["n_in"],
                "wydano_kg": r["outgoing"], "liczba_wydan": r["n_out"],
            } for r in rows],
        }


def wazenia(
    stan: Literal["wszystkie", "otwarte", "zamkniete", "odmowa", "zwrot", "anulowane", "wycofane"] = "wszystkie",
    rodzaj: Literal["wszystkie", "przyjecie", "wydanie"] = "wszystkie",
    szukaj: str = "", od: str = "", do: str = "", limit: int = 50,
) -> dict:
    """Lista ważeń od najnowszych. Pojazdy w trakcie (także w gazowaniu): stan="otwarte", pole "etap" mówi, na co czekają.

    szukaj: kontrahent, gatunek, pojazd albo numer kontraktu. od/do: dzień ważenia 1, włącznie.
    """
    first, last = _range(od, do)
    limit = _limit(limit)
    with reading() as conn:
        rows = conn.execute(
            weighings.QUERY + " WHERE w.first_at >= :first AND w.first_at < :last"
            " AND (:status = 'wszystkie' OR w.status = :status) AND (:kind = 'wszystkie' OR w.direction = :kind)"
            " ORDER BY w.id DESC",
            {"first": first, "last": last, "status": stan, "kind": rodzaj},
        )
        found = [w for w in rows if _has(szukaj, w["partner"], w["commodity"], w["vehicle"], w["contract"])]
        return {"znaleziono": len(found), **_cut([_weighing(w) for w in found[:limit + 1]], limit)}


def wazenie(nr: int) -> dict:
    """Szczegóły jednego ważenia: masy, badania, gazowanie, pole, rozliczenie i dokumenty."""
    with reading() as conn:
        if not 0 < nr < 2**63:
            raise UserError("Nie ma takiego ważenia.")
        w = weighings.get(conn, nr)
        gas = intake.fumigation(conn, nr)
        paid = conn.execute(
            settlements.QUERY + " WHERE r.weighing_id = ? AND r.cancelled_at IS NULL", (nr,)
        ).fetchone()
        return {
            **_weighing(w),
            "wazenie_1_przed_gazowaniem_masa_pojazdu_kg": w["initial_kg"],
            "badania": [{
                "nr": e["nr"], "wynik": intake.RESULTS[e["result"]], "wilgotnosc": format_percent(e["moisture"]),
                "prog": format_percent(e["limit_value"]), "duze_zanieczyszczenia": bool(e["dirty"]),
                "robaki": bool(e["pests"]), "czas": format_time(e["created_at"]),
            } for e in intake.exams(conn, nr)],
            "gazowanie": {
                "poczatek": format_time(gas["started_at"]), "planowany_koniec": format_time(gas["planned_end"]),
                "potwierdzony_koniec": format_time(gas["confirmed_at"]) if gas["confirmed_at"] else None,
                "oplata": _zl(gas["fee"]) if gas["fee"] is not None else None,
            } if gas else None,
            "rozliczenie": _settlement(settlements.describe(paid)) if paid else None,
            "dokumenty": [documents.number(d) for d in conn.execute(
                documents.QUERY + " WHERE d.weighing_id = ? AND d.cancelled_at IS NULL ORDER BY d.id", (nr,)
            )] if w["status"] == "zamkniete" else [],
        }


def kontrakty(
    rodzaj: Literal["wszystkie", "zakup", "sprzedaz"] = "wszystkie", tylko_otwarte: bool = True, szukaj: str = "",
) -> dict:
    """Kontrakty z realizacją: ile zrobiono, ile zostało, czy przekroczone albo po terminie. szukaj: numer, kontrahent, gatunek."""
    with reading() as conn:
        rows = [k for k in contracts.listing(conn, rodzaj, tylko_otwarte)
                if _has(szukaj, k["number"], k["partner"], k["commodity"])]
        return {"znaleziono": len(rows), **_cut([_contract(k) for k in rows], LIMIT)}


def kontrakt(numer: str) -> dict:
    """Jeden kontrakt po numerze, razem z jego ważeniami."""
    with reading() as conn:
        row = conn.execute("SELECT id FROM contracts WHERE number_key = ?", (db.text_key(numer),)).fetchone()
        if row is None:
            raise UserError("Nie ma kontraktu o takim numerze. Sprawdź listę: kontrakty(tylko_otwarte=false).")
        rows = conn.execute(weighings.QUERY + " WHERE w.contract_id = ? ORDER BY w.id DESC", (row["id"],)).fetchall()
        return {
            **_contract(contracts.get(conn, row["id"])),
            "wazenia": {"znaleziono": len(rows), **_cut([_weighing(w) for w in rows], LIMIT)},
        }


def _settlement(r: dict) -> dict:
    return {
        "nr": r["id"], "wazenie": r["weighing_id"], "rodzaj": settlements.KINDS[r["kind"]], "kontrahent": r["partner"],
        "gatunek": r["commodity"], "netto_kg": r["net_kg"], "kontrakt": r["contract"],
        "cena_za_tone": _zl(r["price"]), "wartosc_zboza": _zl(r["grain_value"]), "gazowanie": _zl(r["fumigation"]),
        "potracenia": _zl(r["deduction"]), "kto_placi": "my" if r["we_pay"] else "kontrahent",
        "kwota": _zl(r["total"]), "zaplacono": _zl(r["paid"]),
        "zostalo": None if r["cancelled_at"] else _zl(r["left"]), "stan": r["state"],
        "data": format_time(r["created_at"]),
    }


def rozliczenia(tylko_niezaplacone: bool = True, szukaj: str = "", limit: int = 50) -> dict:
    """Rozliczenia i płatności: ile mamy zapłacić, ile mamy dostać i co czeka na rozliczenie. szukaj: kontrahent, gatunek, kontrakt.

    Salda dotyczą wszystkich rozliczeń, niezależnie od "szukaj".
    """
    limit = _limit(limit)
    with reading() as conn:
        rows = [r for r in settlements.listing(conn, not tylko_niezaplacone)
                if _has(szukaj, r["partner"], r["commodity"], r["contract"])]
        waiting = [w for w in settlements.pending(conn) if _has(szukaj, w["partner"], w["commodity"], w["contract"])]
        balance = settlements.balance(conn)
        return {
            "do_zaplaty_przez_nas": _zl(balance["we_pay"]), "do_otrzymania": _zl(balance["they_pay"]),
            "znaleziono": len(rows), "suma_do_zaplaty_dla_znalezionych": _zl(
                sum(r["left"] for r in rows if r["we_pay"] and not r["cancelled_at"])),
            "suma_do_otrzymania_dla_znalezionych": _zl(
                sum(r["left"] for r in rows if not r["we_pay"] and not r["cancelled_at"])),
            **_cut([_settlement(r) for r in rows], limit),
            "czeka_na_rozliczenie": {"znaleziono": len(waiting), **_cut([{
                "wazenie": w["id"], "rodzaj": settlements.KINDS[w["kind"]], "kontrahent": w["partner"],
                "gatunek": w["commodity"], "netto_kg": w["net_kg"] if w["kind"] != "gazowanie" else None,
                "kontrakt": w["contract"], "oplata_za_gazowanie": _zl(w["fee"]),
            } for w in waiting], LIMIT)},
        }


def ruchy(od: str = "", do: str = "", szukaj: str = "", limit: int = 50) -> dict:
    """Ruchy stanu od najnowszych: przyjęcia, wydania, przesunięcia, korekty, wycofania. szukaj: pole, sekcja, gatunek, rodzaj."""
    first, last = _range(od, do)
    limit = _limit(limit)
    with reading() as conn:
        rows = conn.execute(
            "SELECT m.kg, o.kind, o.reason, o.created_at, c.name AS commodity, b.name AS bin, s.code AS section"
            " FROM movements m JOIN operations o ON o.id = m.operation_id JOIN commodities c ON c.id = m.commodity_id"
            " JOIN bins b ON b.id = m.bin_id JOIN sections s ON s.id = b.section_id"
            " WHERE o.created_at >= ? AND o.created_at < ? ORDER BY m.id DESC",
            (first, last),
        )
        found = [r for r in rows if _has(szukaj, r["bin"], r["section"], r["commodity"], stock.KINDS.get(r["kind"]))]
        return {"znaleziono": len(found), **_cut([{
            "czas": format_time(r["created_at"]), "rodzaj": stock.KINDS.get(r["kind"], r["kind"]),
            "pole": f"{r['section']} / {r['bin']}", "gatunek": r["commodity"], "zmiana_kg": r["kg"],
            "powod": r["reason"] or None,
        } for r in found[:limit + 1]], limit)}


def kontrahenci(szukaj: str = "", rola: Literal["wszyscy", "dostawcy", "odbiorcy"] = "wszyscy") -> dict:
    """Kontrahenci: nazwa, miejscowość, rola i czy są aktywni. Bez NIP, adresu i danych kontaktowych."""
    with reading() as conn:
        rows = conn.execute("SELECT name, name_key, city, is_supplier, is_recipient, active FROM partners").fetchall()
        rows = sorted((
            r for r in rows if _has(szukaj, r["name"], r["city"])
            and (rola == "wszyscy" or r["is_supplier" if rola == "dostawcy" else "is_recipient"])
        ), key=lambda r: (not r["active"], r["name_key"]))
        return {"znaleziono": len(rows), **_cut([{
            "nazwa": r["name"], "miejscowosc": r["city"] or None, "dostawca": bool(r["is_supplier"]),
            "odbiorca": bool(r["is_recipient"]), "aktywny": bool(r["active"]),
        } for r in rows], LIMIT)}


def dokumenty(rodzaj: Literal["wszystkie", "KW", "PZ", "WZ"] = "wszystkie", szukaj: str = "", limit: int = 50) -> dict:
    """Wystawione dokumenty (KW = kwit wagowy, PZ, WZ) od najnowszych, bez treści. szukaj: numer albo kontrahent."""
    limit = _limit(limit)
    with reading() as conn:
        rows = [documents._describe(d) for d in conn.execute(documents.QUERY + " ORDER BY d.id DESC")]
        rows = [d for d in rows if rodzaj in ("wszystkie", d["type"]) and _has(szukaj, d["number"], d["partner"])]
        return {"znaleziono": len(rows), **_cut([{
            "numer": d["number"], "data": format_time(d["created_at"]), "kontrahent": d["partner"],
            "wazenie": d["weighing_id"], "wazny": d["void"] is None, "powod_anulowania": d["void"],
        } for d in rows[:limit + 1]], limit)}


TOOLS = [stan_magazynu, obrot, wazenia, wazenie, kontrakty, kontrakt, rozliczenia, ruchy, kontrahenci, dokumenty]
