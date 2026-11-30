import sqlite3
from pathlib import Path

import pytest

from app import contracts, db
from test_login import add_worker, log_in
from test_partners import add as add_partner
from test_stock import bins, conn, correct, kg  # noqa: F401
from test_warehouse import row_id, switch
from test_weighings import end, finish, number, ready, start  # noqa: F401


def form(no="K/1", kind="zakup", partner=None, commodity="Żyto", **extra):
    partner = partner or ("Rolnik Testowy" if kind == "zakup" else "Młyn Testowy")
    return {"number": no, "kind": kind, "partner_id": row_id("partners", partner),
            "commodity_id": row_id("commodities", commodity), "quantity": "50 000", "price": "712,50",
            "deadline": "2030-12-31", **extra}


def add(client, *args, **extra):
    response = client.post("/kontrakty/nowy", data=form(*args, **extra))
    assert response.status_code == 303, response.text
    return int(response.headers["location"].split("/")[-1].split("?")[0])


def edit(client, k, **extra):
    return client.post(f"/kontrakty/{k}", data=form(**extra))


def set_open(client, k, value):
    return client.post(f"/kontrakty/{k}/otwarty", data={"is_open": str(value).lower()})


def deliver(server, bin_id, k, net, vehicle="EL 12345"):
    n = number(start(server, contract_id=k, first=str(net + 10000), vehicle=vehicle))
    assert finish(server, n, "10000", bin_id).status_code == 303
    return n


def test_new_contract_page_opens(server, ready):
    html = server.get("/kontrakty/nowy").text
    assert "Nowy kontrakt" in html and "Rolnik Testowy" in html


def test_progress(server, conn, ready):  # noqa: F811
    k = add(server)
    deliver(server, ready["A"], k, 20000)
    row = contracts.get(conn, k)
    assert (row["done_kg"], row["left_kg"], row["open_count"]) == (20000, 30000, 0)
    html = server.get("/kontrakty").text
    assert "K/1" in html and "20 000 kg (40%)" in html and "30 000 kg" in html
    assert "712,50 zł" in server.get(f"/kontrakty/{k}").text


def test_only_closed_weighings_count(server, conn, ready):  # noqa: F811
    k = add(server)
    n = number(start(server, contract_id=k))
    assert contracts.get(conn, k)["open_count"] == 1 and contracts.get(conn, k)["done_kg"] == 0
    end(server, n, "anuluj")
    m = deliver(server, ready["A"], k, 20000)
    end(server, m, "wycofaj")
    row = contracts.get(conn, k)
    assert (row["done_kg"], row["open_count"]) == (0, 0)


def test_weighing_without_contract(server, conn, ready):  # noqa: F811
    k = add(server)
    n = number(start(server))
    finish(server, n, "10000", ready["A"])
    assert contracts.get(conn, k)["done_kg"] == 0
    assert "bez kontraktu" in server.get(f"/wazenia/{n}").text


def test_sale(server, conn, ready):  # noqa: F811
    correct(server, ready["A"], "50000")
    k = add(server, "S/1", "sprzedaz")
    n = number(start(server, "wydanie", first="9000", contract_id=k))
    finish(server, n, "19000", ready["A"])
    assert contracts.get(conn, k)["done_kg"] == 10000


def test_over_quantity_warns_but_works(server, conn, ready):  # noqa: F811
    k = add(server, quantity="15000")
    n = deliver(server, ready["A"], k, 20000)
    for path in ("/kontrakty", f"/kontrakty/{k}", f"/wazenia/{n}"):
        html = server.get(path).text
        assert "przekrocz" in html and "5 000 kg" in html
    assert kg(conn, ready["A"]) == 20000
    assert "przekroczony" in server.get("/wazenia/nowe/przyjecie").text


def test_contract_must_match_weighing(server, conn, ready):  # noqa: F811
    add_partner(server, "Inny Rolnik")
    k, s = add(server), add(server, "S/1", "sprzedaz")
    assert "innego kontrahenta" in start(server, contract_id=k, partner="Inny Rolnik").text
    assert "inny gatunek" in start(server, contract_id=k, commodity="Owies").text
    assert start(server, contract_id=s).status_code == 400
    assert "nie istnieje" in start(server, contract_id="99").text
    assert "nie istnieje" in start(server, contract_id="abc").text
    n = number(start(server))
    for bad in (s, 99):
        assert server.post(f"/wazenia/{n}/kontrakt", data={"contract_id": bad}).status_code == 400
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE weighings SET contract_id = ? WHERE id = ?", (bad, n))


def test_change_contract_of_open_weighing(server, conn, ready):  # noqa: F811
    k = add(server)
    n = number(start(server))
    assert server.post(f"/wazenia/{n}/kontrakt", data={"contract_id": k}).status_code == 303
    assert contracts.get(conn, k)["open_count"] == 1
    assert server.post(f"/wazenia/{n}/kontrakt", data={"contract_id": ""}).status_code == 303
    assert contracts.get(conn, k)["open_count"] == 0
    finish(server, n, "10000", ready["A"])
    assert "otwartym ważeniu" in server.post(f"/wazenia/{n}/kontrakt", data={"contract_id": k}).text
    with pytest.raises(sqlite3.IntegrityError, match="kontraktu zakończonego"):
        conn.execute("UPDATE weighings SET contract_id = ? WHERE id = ?", (k, n))


def test_close_and_reopen(server, conn, ready):  # noqa: F811
    k = add(server)
    n = number(start(server, contract_id=k))
    assert "otwarte ważenia" in set_open(server, k, False).text
    end(server, n, "anuluj")
    assert set_open(server, k, False).status_code == 303
    assert "zakończony" in start(server, contract_id=k).text
    assert "K/1" not in server.get("/kontrakty").text and "K/1" in server.get("/kontrakty?wszystkie=true").text
    assert "K/1" not in server.get("/wazenia/nowe/przyjecie").text
    assert set_open(server, k, True).status_code == 303
    assert start(server, contract_id=k).status_code == 303
    html = server.get(f"/kontrakty/{k}").text
    assert "zakończony" in html and "otwarty ponownie" in html


def test_edit_is_logged(server, conn, ready):  # noqa: F811
    k = add(server)
    assert edit(server, k).status_code == 303
    assert contracts.changes(conn, k) == []
    assert edit(server, k, no="K/2", quantity="60000", price="800", deadline="2031-01-15").status_code == 303
    text = contracts.changes(conn, k)[0]["description"]
    assert "K/1 → K/2" in text and "60 000 kg" in text and "712,50 zł → 800,00 zł" in text
    assert "15.01.2031" in text
    assert "Szef Testowy" in server.get(f"/kontrakty/{k}").text


def test_used_contract_is_locked(server, conn, ready):  # noqa: F811
    k = add(server)
    assert edit(server, k, commodity="Owies").status_code == 303
    assert edit(server, k).status_code == 303
    deliver(server, ready["A"], k, 20000)
    assert "ma już ważenia" in edit(server, k, commodity="Owies").text
    assert "ma już ważenia" in edit(server, k, kind="sprzedaz").text
    assert edit(server, k, price="900").status_code == 303
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE contracts SET commodity_id = 3")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM contracts")


def test_disabled_partner(server, conn, ready):  # noqa: F811
    k = add(server)
    switch(server, f"/kontrahenci/{row_id('partners', 'Rolnik Testowy')}/aktywny", False)
    assert "K/1" not in server.get("/wazenia/nowe/przyjecie").text
    assert edit(server, k, price="900").status_code == 303
    assert server.post("/kontrakty/nowy", data=form("K/9")).status_code == 400


@pytest.mark.parametrize("extra,message", [
    ({"no": " "}, "Podaj numer"), ({"no": "x" * 41}, "za długie"), ({"kind": "inny", "partner": "Rolnik Testowy"}, "rodzaj"),
    ({"quantity": "0"}, "większa od zera"), ({"quantity": "1,5"}, "całych"), ({"price": "0"}, "Cena"),
    ({"price": "abc"}, "kwotę"), ({"deadline": ""}, "termin"), ({"deadline": "2030-13-01"}, "termin"),
    ({"deadline": "0001-01-01"}, "Termin"), ({"partner_id": "99"}, "dostawcę"), ({"commodity_id": "99"}, "gatunek"),
    ({"partner": "Młyn Testowy"}, "Wybierz dostawcę"), ({"kind": "sprzedaz", "partner": "Rolnik Testowy"}, "odbiorcę"),
])
def test_bad_contract(server, conn, ready, extra, message):  # noqa: F811
    response = server.post("/kontrakty/nowy", data=form(**extra))
    assert response.status_code == 400 and message in response.text
    assert contracts.listing(conn) == []


def test_unique_number(server, ready):
    add(server, "K/1")
    assert "już istnieje" in server.post("/kontrakty/nowy", data=form(" k/1 ")).text
    k = add(server, "K/2")
    assert "już istnieje" in edit(server, k, no="K/1").text


def test_list_filter_and_deadline(server, ready):
    add(server, "K/1", deadline="2020-01-01")
    add(server, "S/1", "sprzedaz")
    html = server.get("/kontrakty?rodzaj=zakup").text
    assert "K/1" in html and "S/1" not in html and "minął" in html
    assert "minął" not in server.get("/kontrakty?rodzaj=sprzedaz").text


def test_worker_sees_and_uses_but_does_not_edit(server, computer, conn, ready):  # noqa: F811
    k = add(server)
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    assert "K/1" in other.get("/kontrakty").text
    html = other.get(f"/kontrakty/{k}").text
    assert "Zmień kontrakt" not in html and "Zakończ kontrakt" not in html
    assert other.get("/kontrakty/nowy").status_code == 403
    assert other.post("/kontrakty/nowy", data=form("K/2")).status_code == 403
    assert edit(other, k, price="1").status_code == 403
    assert set_open(other, k, False).status_code == 403
    assert start(other, contract_id=k).status_code == 303


@pytest.mark.parametrize("method,path", [
    ("get", "/kontrakty"), ("get", "/kontrakty/1"), ("get", "/kontrakty/nowy"), ("post", "/kontrakty/nowy"),
    ("post", "/kontrakty/1"), ("post", "/kontrakty/1/otwarty"), ("post", "/wazenia/1/kontrakt"),
])
def test_login_needed(server, computer, method, path):
    assert getattr(computer(), method)(path).headers.get("location") == "/logowanie"


def test_missing(server, ready):
    assert server.get("/kontrakty/99").status_code == 404
    assert edit(server, 99).status_code == 404
    assert set_open(server, 99, False).status_code == 404


def test_upgrade_from_step_8(tmp_path):
    old = sqlite3.connect(tmp_path / "test.db")
    old.executescript((Path(__file__).parent / "schema_krok8.sql").read_text())
    old.executescript("""
        INSERT INTO users VALUES (1, 'szef', 'szef', 'Szef', 'x:y', 1, 1, 0);
        INSERT INTO commodities VALUES (1, 'Żyto', 'żyto', 1, 1350);
        INSERT INTO partners (id, name, name_key, is_supplier, is_recipient) VALUES (1, 'R', 'r', 1, 1);
        INSERT INTO weighings (id, form_key, direction, stage, partner_id, commodity_id, vehicle, vehicle_key, first_kg,
            first_at, first_user_id) VALUES (1, 'a', 'przyjecie', 'badanie', 1, 1, 'A', 'A', 30000, 1, 1);
        PRAGMA user_version = 1;
    """)
    old.close()
    for _ in range(2):
        db.init()
    conn = db.connect()  # noqa: F811
    row = conn.execute("SELECT * FROM weighings").fetchone()
    assert (row["first_kg"], row["stage"], row["contract_id"]) == (30000, "badanie", None)
    assert conn.execute("SELECT max_moisture FROM commodities").fetchone()[0] == 1350
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()
