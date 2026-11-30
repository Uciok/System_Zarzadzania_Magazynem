import re
import sqlite3
import threading

import pytest

from app import db, stock
from app.errors import UserError
from test_login import add_worker, log_in
from test_warehouse import add_bin, row_id, switch

KEY = iter(range(10**15, 10**16))


def key():
    return f"{next(KEY):032d}"


@pytest.fixture
def conn(server):
    c = db.connect()
    yield c
    c.close()


@pytest.fixture
def bins(server):
    add_bin(server, "A", "Żyto", "H1")
    add_bin(server, "B", "Żyto", "H2B")
    add_bin(server, "C", "Owies", "H2A")
    return {n: row_id("bins", n) for n in "ABC"}


def kg(conn, bin_id):
    from app.warehouse import get_bin
    return get_bin(conn, bin_id)["kg"]


def correct(client, bin_id, actual, seen=0, reason="stan początkowy", form_key=None):
    return client.post(f"/pola/{bin_id}/korekta", data={
        "actual": actual, "seen": seen, "reason": reason, "form_key": form_key or key()})


def move(client, a, b, amount, form_key=None):
    return client.post(f"/pola/{a}/przesuniecie", data={"to_id": b, "kg": amount, "form_key": form_key or key()})


def test_correction_and_transfer_keep_the_sum(server, conn, bins):
    assert correct(server, bins["A"], "12 500").status_code == 303
    assert move(server, bins["A"], bins["B"], "2500").status_code == 303
    assert (kg(conn, bins["A"]), kg(conn, bins["B"])) == (10000, 2500)
    assert [(r["name"], r["kg"]) for r in stock.totals(conn)] == [("Żyto", 12500)]
    html = server.get("/").text
    assert "10 000 kg" in html and "12 500 kg" in html
    assert correct(server, bins["A"], "9000", seen=10000, reason="inwentura").status_code == 303
    html = server.get("/ruchy").text
    assert "inwentura" in html and "−1 000 kg" in html and "Szef Testowy" in html
    assert "inwentura" not in server.get(f"/ruchy?pole={bins['B']}").text


def test_stock_never_below_zero(server, conn, bins):
    correct(server, bins["A"], "100")
    assert "nie ma tyle" in move(server, bins["A"], bins["B"], "101").text
    assert move(server, bins["A"], bins["B"], "100").status_code == 303
    assert kg(conn, bins["A"]) == 0
    with pytest.raises(sqlite3.IntegrityError, match="poniżej zera"):
        conn.execute("INSERT INTO movements VALUES (NULL, 1, ?, ?, -1)", (bins["A"], row_id("commodities", "Żyto")))


def test_transfer_only_between_same_commodity(server, conn, bins):
    correct(server, bins["A"], "100")
    assert "różne gatunki" in move(server, bins["A"], bins["C"], "10").text
    assert "inne pole" in move(server, bins["A"], bins["A"], "10").text
    add_bin(server, "Puste", None)
    assert "nie ma gatunku" in move(server, bins["A"], row_id("bins", "Puste"), "10").text
    html = server.get(f"/pola/{bins['A']}/przesuniecie").text
    assert "H2B / B" in html and "H2A / C" not in html
    assert kg(conn, bins["A"]) == 100


def test_double_click_saves_once(server, conn, bins):
    same = key()
    for _ in range(2):
        assert correct(server, bins["A"], "100", form_key=same).status_code == 303
    same = key()
    for _ in range(2):
        assert move(server, bins["A"], bins["B"], "40", same).status_code == 303
    assert (kg(conn, bins["A"]), kg(conn, bins["B"])) == (60, 40)
    assert move(server, bins["A"], bins["B"], "1", "krotki").status_code == 400


def test_correction_of_changed_stock_is_rejected(server, conn, bins):
    correct(server, bins["A"], "100")
    assert "zmienił się" in correct(server, bins["A"], "50", seen=0).text
    assert kg(conn, bins["A"]) == 100


@pytest.mark.parametrize("text", ["", "abc", "-5", "1,5", "12.500", "1e3", "²", "999999999", "9" * 5000])
def test_bad_mass(server, conn, bins, text):
    correct(server, bins["A"], "100")
    assert correct(server, bins["A"], text, seen=100).status_code == 400
    assert move(server, bins["A"], bins["B"], text).status_code == 400
    assert kg(conn, bins["A"]) == 100


def test_zero_and_reason(server, conn, bins):
    correct(server, bins["A"], "100")
    assert move(server, bins["A"], bins["B"], "0").status_code == 400
    assert "Podaj powód" in correct(server, bins["A"], "0", seen=100, reason=" ").text
    assert "taki sam" in correct(server, bins["A"], "100", seen=100).text
    assert correct(server, bins["A"], "0", seen=100).status_code == 303
    assert kg(conn, bins["A"]) == 0


def test_full_bin_is_locked(server, conn, bins):
    correct(server, bins["A"], "100")
    owies = row_id("commodities", "Owies")
    assert "W polu jest zboże" in server.post(f"/pola/{bins['A']}", data={"name": "A", "commodity_id": owies}).text
    assert "W polu jest zboże" in switch(server, f"/pola/{bins['A']}/aktywne", False).text
    zyto = row_id("commodities", "Żyto")
    assert server.post(f"/pola/{bins['A']}", data={"name": "Nowa", "commodity_id": zyto}).status_code == 303
    for change in (f"commodity_id = {owies}", "active = 0"):
        with pytest.raises(sqlite3.IntegrityError, match="w polu jest zboże"):
            conn.execute(f"UPDATE bins SET {change} WHERE id = ?", (bins["A"],))
    correct(server, bins["A"], "0", seen=100)
    assert server.post(f"/pola/{bins['A']}", data={"name": "A", "commodity_id": owies}).status_code == 303
    assert "Żyto" in server.get(f"/ruchy?pole={bins['A']}").text


def test_disabled_bin_takes_no_grain(server, conn, bins):
    correct(server, bins["A"], "100")
    switch(server, f"/pola/{bins['B']}/aktywne", False)
    assert "wyłączone" in move(server, bins["A"], bins["B"], "10").text
    assert "wyłączone" in correct(server, bins["B"], "10").text


def test_history_cannot_be_changed(server, conn, bins):
    correct(server, bins["A"], "100")
    for sql in ("UPDATE movements SET kg = 5", "DELETE FROM movements",
                "UPDATE operations SET reason = 'x'", "DELETE FROM operations"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)


def test_worker_moves_but_does_not_correct(server, computer, conn, bins):
    correct(server, bins["A"], "100")
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    assert "/korekta" not in other.get("/").text
    assert other.get(f"/pola/{bins['A']}/korekta").status_code == 403
    assert correct(other, bins["A"], "5", seen=100).status_code == 403
    assert move(other, bins["A"], bins["B"], "30").status_code == 303
    assert "Pracownik" in server.get("/ruchy").text


@pytest.mark.parametrize("method,path", [
    ("get", "/ruchy"), ("get", "/pola/1/przesuniecie"), ("post", "/pola/1/przesuniecie"),
    ("get", "/pola/1/korekta"), ("post", "/pola/1/korekta"),
])
def test_login_needed(server, computer, method, path):
    assert getattr(computer(), method)(path).status_code == 303


def test_missing_bin(server):
    for path in ("/ruchy?pole=99", "/pola/99/przesuniecie", "/pola/99/korekta"):
        assert server.get(path).status_code == 404
    assert correct(server, 99, "5").status_code == 404


def test_parallel_transfers_do_not_overdraw(server, conn, bins):
    correct(server, bins["A"], "100")
    results = []

    def run():
        c = db.connect()
        try:
            stock.transfer(c, 1, bins["A"], bins["B"], "60", "", key())
            results.append("ok")
        except UserError:
            results.append("odmowa")
        finally:
            c.close()

    threads = [threading.Thread(target=run) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["odmowa"] * 5 + ["ok"]
    assert (kg(conn, bins["A"]), kg(conn, bins["B"])) == (40, 60)


def test_history_pages(server, conn, bins):
    for i in range(stock.PAGE + 5):
        stock.correct(conn, 1, bins["A"], str(i + 1), str(i), f"nr {i}", key())
    html = server.get("/ruchy").text
    assert html.count("<td>Korekta</td>") == stock.PAGE
    older = re.search(r'href="(/ruchy\?przed=\d+)"', html)[1]
    assert server.get(older).text.count("<td>Korekta</td>") == 5
