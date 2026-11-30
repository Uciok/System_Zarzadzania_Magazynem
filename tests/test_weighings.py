import sqlite3
import threading

import pytest

from app import db, stock, weighings
from app.errors import UserError
from test_login import add_worker, log_in
from test_partners import add as add_partner
from test_stock import bins, conn, correct, key, kg  # noqa: F401
from test_warehouse import add_bin, row_id, switch


@pytest.fixture
def ready(server, bins):  # noqa: F811
    """Magazyn z polami, dostawcą i odbiorcą."""
    add_partner(server, "Rolnik Testowy")
    add_partner(server, "Młyn Testowy", is_supplier="", is_recipient="true")
    return bins


def start(client, direction="przyjecie", commodity="Żyto", vehicle="EL 12345", first="30 000", partner=None,
          exam=True, **extra):
    """Ważenie 1, a przy przyjęciu od razu dobre badanie."""
    partner = partner or ("Rolnik Testowy" if direction == "przyjecie" else "Młyn Testowy")
    response = client.post(f"/wazenia/nowe/{direction}", data={
        "partner_id": row_id("partners", partner), "commodity_id": row_id("commodities", commodity),
        "vehicle": vehicle, "first_kg": first, "form_key": key(), **extra})
    if exam and direction == "przyjecie" and response.status_code == 303:
        examine(client, number(response))
    return response


def examine(client, n, moisture="14", dirty="0", pests="0"):
    return client.post(f"/wazenia/{n}/badanie", data={"moisture": moisture, "dirty": dirty, "pests": pests})


def number(response):
    assert response.status_code == 303, response.text
    return int(response.headers["location"].split("nr=")[1])


def finish(client, n, second, bin_id, form_key=None):
    return client.post(f"/wazenia/{n}/zamknij", data={"second_kg": second, "bin_id": bin_id, "form_key": form_key or key()})


def end(client, n, action, reason="pomyłka"):
    return client.post(f"/wazenia/{n}/{action}", data={"reason": reason, "form_key": key()})


def test_intake_and_issue(server, conn, ready):  # noqa: F811
    n = number(start(server))
    assert kg(conn, ready["A"]) == 0
    assert "EL 12345" in server.get("/wazenia").text
    assert finish(server, n, "10 500", ready["A"]).status_code == 303
    assert kg(conn, ready["A"]) == 19500
    assert "19 500 kg" in server.get(f"/wazenia/{n}").text

    m = number(start(server, "wydanie", first="9000"))
    assert finish(server, m, "14000", ready["A"]).status_code == 303
    assert kg(conn, ready["A"]) == 14500
    html = server.get("/ruchy").text
    assert "Przyjęcie" in html and "Wydanie" in html and f"Ważenie {n}" in html
    assert [tuple(r) for r in stock.totals(conn)] == [("Żyto", 14500)]


def test_issue_never_below_zero(server, conn, ready):  # noqa: F811
    correct(server, ready["A"], "1000")
    n = number(start(server, "wydanie", first="9000"))
    assert "nie ma tyle" in finish(server, n, "10001", ready["A"]).text
    assert kg(conn, ready["A"]) == 1000
    assert finish(server, n, "10000", ready["A"]).status_code == 303
    assert kg(conn, ready["A"]) == 0


@pytest.mark.parametrize("direction,second", [
    ("przyjecie", "30000"), ("przyjecie", "30001"), ("wydanie", "30000"), ("wydanie", "29999"),
    ("przyjecie", ""), ("przyjecie", "0"), ("przyjecie", "10,5"), ("wydanie", "100001"),
])
def test_bad_second_mass(server, conn, ready, direction, second):  # noqa: F811
    correct(server, ready["A"], "90000")
    n = number(start(server, direction))
    assert finish(server, n, second, ready["A"]).status_code == 400
    assert kg(conn, ready["A"]) == 90000
    assert weighings.get(conn, n)["status"] == "otwarte"


@pytest.mark.parametrize("extra,message", [
    ({"first": "0"}, "większa od zera"), ({"first": "100001"}, "za duża"), ({"first": "12.500"}, "całych"),
    ({"vehicle": " - "}, "rejestracyjny"), ({"partner": "Młyn Testowy"}, "Wybierz dostawcę"),
    ({"partner_id": "99"}, "Wybierz dostawcę"), ({"partner_id": ""}, "Wybierz dostawcę"),
    ({"commodity_id": "99"}, "Wybierz gatunek"), ({"form_key": "x"}, "Odśwież"), ({"notes": "x" * 301}, "za długie"),
])
def test_bad_first_weighing(server, conn, ready, extra, message):  # noqa: F811
    response = start(server, **extra)
    assert response.status_code == 400 and message in response.text
    assert weighings.open_list(conn) == []


def test_issue_needs_recipient(server, ready):
    assert "Wybierz odbiorcę" in start(server, "wydanie", partner="Rolnik Testowy").text


def test_disabled_partner_and_commodity(server, ready):
    switch(server, f"/kontrahenci/{row_id('partners', 'Rolnik Testowy')}/aktywny", False)
    assert "Wybierz dostawcę" in start(server).text
    server.post("/gatunki", data={"name": "Kukurydza"})
    switch(server, f"/gatunki/{row_id('commodities', 'Kukurydza')}/aktywny", False)
    assert "Wybierz gatunek" in start(server, "wydanie", commodity="Kukurydza").text


def test_one_open_weighing_per_vehicle(server, ready):
    n = number(start(server))
    assert "już otwarte" in start(server, vehicle="el-12345").text
    finish(server, n, "10000", ready["A"])
    assert start(server).status_code == 303


def test_waiting_vehicle_does_not_block_others(server, computer, conn, ready):  # noqa: F811
    correct(server, ready["B"], "50000")
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    a = number(start(server, vehicle="POJAZD A"))
    b = number(start(other, vehicle="POJAZD B", first="20000"))
    c = number(start(server, "wydanie", vehicle="POJAZD C", first="9000"))
    html = server.get("/wazenia").text
    assert "ważenie 2 (3)" in html and all(f"POJAZD {x}" in html for x in "ABC")
    # kończą w innej kolejności, niż wjechały; A i B do tego samego pola
    assert finish(server, c, "19000", ready["B"]).status_code == 303
    assert finish(other, b, "12000", ready["A"]).status_code == 303
    assert "POJAZD A" in server.get("/wazenia").text
    assert finish(server, a, "10000", ready["A"]).status_code == 303
    assert (kg(conn, ready["A"]), kg(conn, ready["B"])) == (28000, 40000)
    assert [weighings.get(conn, n)["net_kg"] for n in (a, b, c)] == [20000, 8000, 10000]


def test_wrong_bin(server, conn, ready):  # noqa: F811
    n = number(start(server))
    assert "inny gatunek" in finish(server, n, "10000", ready["C"]).text
    assert finish(server, n, "10000", 99).status_code == 400
    assert "H2A / C" not in server.get(f"/wazenia/{n}").text
    switch(server, f"/pola/{ready['A']}/aktywne", False)
    assert "wyłączone" in finish(server, n, "10000", ready["A"]).text


def test_double_click_saves_once(server, conn, ready):  # noqa: F811
    same = key()
    assert number(start(server, form_key=same)) == number(start(server, form_key=same))
    n = weighings.open_list(conn)[0]["id"]
    same = key()
    for _ in range(2):
        assert finish(server, n, "10000", ready["A"], same).status_code == 303
    assert kg(conn, ready["A"]) == 20000
    assert "już zakończone" in finish(server, n, "10000", ready["A"]).text


def test_cancel_open(server, conn, ready):  # noqa: F811
    n = number(start(server))
    assert "Podaj powód" in end(server, n, "anuluj", " ").text
    assert end(server, n, "anuluj").status_code == 303
    assert end(server, n, "anuluj").status_code == 400
    assert finish(server, n, "10000", ready["A"]).status_code == 400
    assert kg(conn, ready["A"]) == 0
    assert "Anulowane" in server.get("/wazenia").text


def test_reverse_closed(server, conn, ready):  # noqa: F811
    n = number(start(server))
    assert end(server, n, "wycofaj").status_code == 400
    finish(server, n, "10000", ready["A"])
    assert end(server, n, "anuluj").status_code == 400
    assert "Podaj powód" in end(server, n, "wycofaj", "").text
    assert end(server, n, "wycofaj", "zła tara").status_code == 303
    assert kg(conn, ready["A"]) == 0
    assert end(server, n, "wycofaj").status_code == 400
    assert "zła tara" in server.get("/ruchy").text and "Wycofane" in server.get(f"/wazenia/{n}").text

    correct(server, ready["A"], "5000")
    m = number(start(server, "wydanie", first="9000"))
    finish(server, m, "12000", ready["A"])
    assert end(server, m, "wycofaj").status_code == 303
    assert kg(conn, ready["A"]) == 5000


def test_reverse_when_grain_is_gone(server, conn, ready):  # noqa: F811
    n = number(start(server))
    finish(server, n, "10000", ready["A"])
    correct(server, ready["A"], "500", seen=20000)
    assert "nie ma już" in end(server, n, "wycofaj").text
    correct(server, ready["A"], "0", seen=500)
    server.post(f"/pola/{ready['A']}", data={"name": "A", "commodity_id": row_id("commodities", "Owies")})
    assert "inny gatunek" in end(server, n, "wycofaj").text


def test_database_protects_weighings(server, conn, ready):  # noqa: F811
    n, m = number(start(server)), number(start(server, vehicle="X 1"))
    finish(server, n, "10000", ready["A"])
    for sql in (f"UPDATE weighings SET net_kg = 1 WHERE id = {n}", f"UPDATE weighings SET status = 'otwarte' WHERE id = {n}",
                f"UPDATE weighings SET first_kg = 1 WHERE id = {m}", f"DELETE FROM weighings WHERE id = {m}",
                f"UPDATE weighings SET status = 'zamkniete' WHERE id = {m}"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)


def test_worker_weighs_but_does_not_reverse(server, computer, conn, ready):  # noqa: F811
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    n = number(start(other))
    assert finish(other, n, "10000", ready["A"]).status_code == 303
    assert "Wycofaj" not in other.get(f"/wazenia/{n}").text
    assert end(other, n, "wycofaj").status_code == 403
    assert kg(conn, ready["A"]) == 20000


def test_parallel_issues_do_not_overdraw(server, conn, ready):  # noqa: F811
    correct(server, ready["A"], "100")
    numbers = [number(start(server, "wydanie", vehicle=f"X {i}", first="9000")) for i in range(5)]
    results = []

    def run(n):
        c = db.connect()
        try:
            weighings.finish(c, 1, n, "9060", ready["A"], key())
            results.append("ok")
        except UserError:
            results.append("odmowa")
        finally:
            c.close()

    threads = [threading.Thread(target=run, args=(n,)) for n in numbers]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["odmowa"] * 4 + ["ok"]
    assert kg(conn, ready["A"]) == 40


def test_list_pages(server, conn, ready):  # noqa: F811
    for i in range(weighings.PAGE + 3):
        end(server, number(start(server)), "anuluj")
    html = server.get("/wazenia").text
    assert html.count("<td>Anulowane</td>") == weighings.PAGE
    assert server.get("/wazenia?przed=4").text.count("<td>Anulowane</td>") == 3


def test_no_partners_and_no_bins(server):
    assert "Dodaj kontrahenta" in server.get("/wazenia/nowe/przyjecie").text
    add_partner(server, "Rolnik Testowy")
    n = number(start(server, commodity="Pszenica"))
    assert "Nie ma aktywnego pola" in server.get(f"/wazenia/{n}").text


def test_missing(server, ready):
    for path in ("/wazenia/99", "/wazenia/nowe/inne"):
        assert server.get(path).status_code == 404
    assert finish(server, 99, "5", 1).status_code == 404
    assert start(server, "inne", partner="Rolnik Testowy").status_code == 404


@pytest.mark.parametrize("method,path", [
    ("get", "/wazenia"), ("get", "/wazenia/1"), ("get", "/wazenia/nowe/przyjecie"), ("post", "/wazenia/nowe/przyjecie"),
    ("post", "/wazenia/1/zamknij"), ("post", "/wazenia/1/anuluj"), ("post", "/wazenia/1/wycofaj"),
])
def test_login_needed(server, computer, method, path):
    assert getattr(computer(), method)(path).headers.get("location") == "/logowanie"
