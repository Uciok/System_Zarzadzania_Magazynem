import asyncio
import hashlib
import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client

from app import db
from app import reading as m
from app.errors import UserError
from test_contracts import add as add_contract
from test_settlements import pay, settled
from test_stock import bins  # noqa: F401
from test_weighings import finish, number, ready, start  # noqa: F401

ROOT = Path(__file__).parent.parent
TOOLS = {"stan_magazynu", "obrot", "wazenia", "wazenie", "kontrakty", "kontrakt", "rozliczenia", "ruchy",
         "kontrahenci", "dokumenty"}


@pytest.fixture
def closed(server, ready):  # noqa: F811
    """Jedno zamknięte przyjęcie: 30 000 - 10 000 = 20 000 kg żyta."""
    n = number(start(server, driver="Tajny Kierowca", notes="tajna uwaga"))
    assert finish(server, n, "10000", ready["A"]).status_code == 303
    return n


def test_stock_and_turnover(closed):
    data = m.stan_magazynu()
    assert data["razem_kg"] == sum(t["kg"] for t in data["wedlug_gatunkow"])
    assert data["razem_kg"] == sum(b["kg"] for s in data["sekcje"] for b in s["pola"])
    today = date.today().isoformat()
    for limits in ({}, {"od": today, "do": today}):
        result = m.obrot(**limits)
        assert result["przyjeto_razem_kg"] == 20000 and result["wydano_razem_kg"] == 0
        assert result["wedlug_gatunkow"][0]["gatunek"] == "Żyto"
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    assert m.obrot(od=tomorrow)["przyjeto_razem_kg"] == 0


def test_reversed_weighing_is_not_turnover(server, closed):
    server.post(f"/wazenia/{closed}/wycofaj", data={"reason": "zła tara", "form_key": "k" * 20})
    assert m.obrot()["przyjeto_razem_kg"] == 0
    assert m.wazenia(stan="wycofane")["znaleziono"] == 1


def test_weighing_lists(server, closed):
    assert m.wazenie(closed)["netto_kg"] == 20000 and m.wazenie(closed)["badania"][0]["wilgotnosc"] == "14%"
    start(server, vehicle="WX 1", exam=False)
    waiting = m.wazenia(stan="otwarte")
    assert waiting["znaleziono"] == 1 and waiting["pozycje"][0]["etap"] == "czeka na badanie"
    assert m.wazenia(szukaj="ŻYTO rolnik")["znaleziono"] == 2 and m.wazenia(szukaj="nikt")["znaleziono"] == 0
    short = m.wazenia(limit=1)
    assert short["znaleziono"] == 2 and short["liczba_pokazanych"] == 1 and short["jest_wiecej"]
    assert m.wazenia(limit=-5)["liczba_pokazanych"] == 1


def test_contracts(server, ready):  # noqa: F811
    k = add_contract(server)
    finish(server, number(start(server, contract_id=k)), "10000", ready["A"])
    row = m.kontrakty()["pozycje"][0]
    assert row["numer"] == "K/1" and row["zrealizowano_kg"] == 20000 and row["procent_realizacji"] == 40
    assert m.kontrakt(" k/1 ")["wazenia"]["znaleziono"] == 1
    assert m.kontrakty(rodzaj="sprzedaz")["znaleziono"] == 0


def test_settlements(server, closed):
    assert m.rozliczenia()["czeka_na_rozliczenie"]["znaleziono"] == 1
    s = settled(server, closed, price="700")
    pay(server, s, "4000")
    data = m.rozliczenia()
    assert data["do_zaplaty_przez_nas"] == "10 000,00 zł" == data["pozycje"][0]["zostalo"]
    assert data["czeka_na_rozliczenie"]["znaleziono"] == 0
    assert data["suma_do_zaplaty_dla_znalezionych"] == "10 000,00 zł"
    assert m.rozliczenia(szukaj="nikt")["suma_do_zaplaty_dla_znalezionych"] == "0,00 zł"
    assert m.wazenie(closed)["rozliczenie"]["stan"] == "Częściowo zapłacone"


def everything(closed):
    return json.dumps([
        m.stan_magazynu(), m.obrot(), m.wazenia(), m.wazenie(closed), m.kontrakty(tylko_otwarte=False),
        m.rozliczenia(tylko_niezaplacone=False), m.ruchy(), m.kontrahenci(), m.dokumenty(),
    ], ensure_ascii=False)


def test_private_data_never_leaves(server, closed):
    conn = db.connect()
    conn.execute("UPDATE partners SET phone = 'tajny-telefon', email = 'tajny@x', street = 'tajna ulica',"
                 " notes = 'tajna notatka'")
    conn.close()
    text = everything(closed).casefold()
    assert "tajn" not in text and "scrypt" not in text and "szef" not in text
    assert "rolnik testowy" in text


@pytest.mark.parametrize("sql", [
    "INSERT INTO sections (code, description) VALUES ('X', 'x')", "UPDATE partners SET name = 'x'",
    "DELETE FROM movements", "DROP TABLE users", "CREATE TABLE x (a)", "PRAGMA query_only = OFF",
    "ATTACH DATABASE ':memory:' AS x", "SELECT * FROM sessions", "SELECT token_hash FROM sessions",
    "SELECT * FROM company",
])
def test_connection_refuses(server, sql):
    conn = m.connect()
    with pytest.raises(sqlite3.Error):
        conn.execute(sql)
    conn.close()


def test_hidden_columns_are_null(server, ready):  # noqa: F811
    conn = m.connect()
    for table, columns in m.HIDDEN.items():
        existing = {r[1] for r in db.connect().execute(f"PRAGMA table_info({table})")}
        assert columns <= existing, table
        for row in conn.execute(f"SELECT {', '.join(sorted(columns))} FROM {table}"):
            assert not any(row), table
    conn.close()


def test_reading_changes_nothing(server, closed):
    def dump():
        conn = db.connect()
        text = "\n".join(conn.iterdump())
        conn.close()
        return hashlib.sha256(text.encode()).hexdigest()

    before = dump()
    everything(closed)
    assert dump() == before


@pytest.mark.parametrize("call", [
    lambda: m.wazenie(99), lambda: m.wazenie(0), lambda: m.wazenie(10**30), lambda: m.kontrakt("nie ma"),
    lambda: m.obrot(od="wczoraj"), lambda: m.obrot(od="2026-02-02", do="2026-01-01"), lambda: m.ruchy(do="9999-12-31"),
])
def test_bad_questions(server, call):
    with pytest.raises(UserError):
        call()


def test_missing_and_old_database(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGAZYN_DB", str(tmp_path / "brak.db"))
    with pytest.raises(UserError, match="Nie ma bazy"):
        m.stan_magazynu()
    assert not (tmp_path / "brak.db").exists()
    sqlite3.connect(tmp_path / "pusta.db").execute("CREATE TABLE x (a)").connection.close()
    monkeypatch.setenv("MAGAZYN_DB", str(tmp_path / "pusta.db"))
    with pytest.raises(UserError, match="aktualnej wersji"):
        m.stan_magazynu()


def test_real_connection(server, closed, tmp_path):
    """Prawdziwy proces i protokół, tak jak łączy się Claude, z innego folderu."""
    async def run():
        params = StdioServerParameters(
            command=sys.executable, args=[str(ROOT / "mcp_server.py")], cwd=str(tmp_path),
            env={"MAGAZYN_DB": str(db.db_path())},
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert {t.name for t in tools} == TOOLS
            assert all(t.annotations.read_only_hint and not t.annotations.destructive_hint for t in tools)
            answer = await session.call_tool("wazenie", {"nr": closed})
            assert not answer.is_error and json.loads(answer.content[0].text)["netto_kg"] == 20000
            for name in TOOLS - {"wazenie", "kontrakt"}:
                assert not (await session.call_tool(name, {})).is_error, name
            wrong = await session.call_tool("wazenie", {"nr": 99})
            assert wrong.is_error and "Nie ma takiego ważenia" in wrong.content[0].text
            assert (await session.call_tool("wazenia", {"stan": "inny"})).is_error

    asyncio.run(run())
