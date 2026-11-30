import sqlite3
from datetime import date, timedelta

import pytest

from app import settlements
from app.web import format_money
from test_contracts import add as add_contract, deliver, edit
from test_intake import back, begin, confirm, gas, to_second_exam
from test_login import add_worker, log_in
from test_stock import bins, conn, correct, key, kg  # noqa: F401
from test_weighings import end, examine, finish, number, ready, start  # noqa: F401

TODAY = date.today().isoformat()


def settle(client, n, **extra):
    data = {"price": "", "contract_price": "", "fumigation": "", "deduction": "", "notes": "", "form_key": key(), **extra}
    return client.post(f"/rozliczenia/nowe/{n}", data=data)


def settled(client, n, **extra):
    response = settle(client, n, **extra)
    assert response.status_code == 303, response.text
    return int(response.headers["location"].split("/")[-1].split("?")[0])


def pay(client, s, amount, paid_on=TODAY, form_key=None):
    return client.post(f"/rozliczenia/{s}/platnosc", data={
        "amount": amount, "paid_on": paid_on, "form_key": form_key or key()})


def void(client, s, payment, reason="pomyłka"):
    return client.post(f"/rozliczenia/{s}/platnosc/{payment}/anuluj", data={"reason": reason})


def cancel(client, s, reason="pomyłka"):
    return client.post(f"/rozliczenia/{s}/anuluj", data={"reason": reason})


def intake(server, bin_id, **extra):
    """Zamknięte przyjęcie 20 000 kg bez kontraktu."""
    n = number(start(server, **extra))
    assert finish(server, n, "10000", bin_id).status_code == 303
    return n


def gassed_intake(server, bin_id, fee="350"):
    """Zamknięte przyjęcie 19 900 kg po gazowaniu."""
    n = begin(server)
    examine(server, n, pests="1")
    gas(server, n)
    confirm(server, n, fee=fee)
    server.post(f"/wazenia/{n}/ponownie", data={"first_kg": "29900"})
    examine(server, n)
    assert finish(server, n, "10000", bin_id).status_code == 303
    return n


# --- kwoty ---

def test_price_from_contract(server, conn, ready):  # noqa: F811
    k = add_contract(server)
    n = deliver(server, ready["A"], k, 20000)
    assert "14 250,00 zł" in server.get(f"/rozliczenia/nowe/{n}").text
    s = settled(server, n, contract_price="71250", price="9999")
    row = settlements.get(conn, s)
    assert (row["price"], row["amount"], row["we_pay"]) == (71250, 1425000, True)
    edit(server, k, price="900")
    assert settlements.get(conn, s)["amount"] == 1425000


def test_contract_price_changed_meanwhile(server, conn, ready):  # noqa: F811
    k = add_contract(server)
    n = deliver(server, ready["A"], k, 20000)
    edit(server, k, price="900")
    assert "zmieniła się" in settle(server, n, contract_price="71250").text


def test_price_without_contract(server, conn, ready):  # noqa: F811
    n = intake(server, ready["A"])
    for bad in ("", "0", "abc", "-5"):
        assert settle(server, n, price=bad).status_code == 400
    assert settlements.get(conn, settled(server, n, price="700"))["amount"] == 1400000


@pytest.mark.parametrize("net,price,value", [
    (20000, 71250, 1425000), (1, 49999, 50), (1, 499, 0), (1, 500, 1), (3, 333, 1), (24420, 71333, 1741952),
])
def test_rounding(net, price, value):
    assert settlements.grain_value(net, price) == value


def test_sale(server, conn, ready):  # noqa: F811
    correct(server, ready["A"], "50000")
    n = number(start(server, "wydanie", first="9000"))
    finish(server, n, "19000", ready["A"])
    assert "większe niż wartość" in settle(server, n, price="800", deduction="8000,01", notes="x").text
    s = settled(server, n, price="800", deduction="100", notes="transport")
    row = settlements.get(conn, s)
    assert (row["amount"], row["we_pay"]) == (790000, False)
    assert "Kontrahent płaci nam" in server.get(f"/rozliczenia/{s}").text


# --- gazowanie ---

def test_fumigation_is_deducted(server, conn, ready):  # noqa: F811
    n = gassed_intake(server, ready["A"])
    s = settled(server, n, price="700", fumigation="350")
    row = settlements.get(conn, s)
    assert (row["grain_value"], row["fumigation"], row["amount"]) == (1393000, 35000, 1358000)
    html = server.get(f"/rozliczenia/{s}").text
    assert "−350,00 zł" in html and "13 580,00 zł" in html


def test_changed_fee_needs_note(server, conn, ready):  # noqa: F811
    n = gassed_intake(server, ready["A"])
    for fee in ("300", "0", ""):
        assert "Podaj powód" in settle(server, n, price="700", fumigation=fee).text
    assert settlements.get(conn, settled(server, n, price="700", fumigation="300", notes="rabat"))["fumigation"] == 30000


def test_no_fee_without_gassing(server, ready):
    n = intake(server, ready["A"])
    assert "nie było gazowane" in settle(server, n, price="700", fumigation="10", notes="x").text


def test_fee_bigger_than_grain(server, conn, ready):  # noqa: F811
    n = gassed_intake(server, ready["A"], fee="5000")
    s = settled(server, n, price="100", fumigation="5000")
    row = settlements.get(conn, s)
    assert (row["amount"], row["total"], row["we_pay"]) == (-301000, 301000, False)
    assert pay(server, s, "3010").status_code == 303


def test_return_is_a_receivable(server, conn, ready):  # noqa: F811
    n = to_second_exam(server)
    examine(server, n, pests="1")
    assert f"/rozliczenia/nowe/{n}" in server.get("/rozliczenia").text
    s = settled(server, n, fumigation="250,50", deduction="5", price="9")
    row = settlements.get(conn, s)
    assert (row["kind"], row["amount"], row["we_pay"], row["deduction"]) == ("gazowanie", 25050, False, 0)
    assert settlements.balance(conn) == {"we_pay": 0, "they_pay": 25050}


def test_return_without_second_exam_and_reversed_intake(server, conn, ready):  # noqa: F811
    n = begin(server)
    examine(server, n, pests="1")
    gas(server, n)
    confirm(server, n)
    back(server, n)
    m = gassed_intake(server, ready["A"])
    end(server, m, "wycofaj")
    assert [(p["id"], p["kind"]) for p in settlements.pending(conn)] == [(n, "gazowanie"), (m, "gazowanie")]


def test_nothing_to_settle(server, conn, ready):  # noqa: F811
    refused, cancelled, reversed_ = begin(server, vehicle="A"), begin(server, vehicle="B"), None
    examine(server, refused, "20")
    end(server, cancelled, "anuluj")
    reversed_ = intake(server, ready["A"], vehicle="C")
    end(server, reversed_, "wycofaj")
    opened = begin(server, vehicle="D")
    free = begin(server, vehicle="E")
    examine(server, free, pests="1")
    gas(server, free)
    confirm(server, free, fee="0")
    back(server, free)
    assert settlements.pending(conn) == []
    for n in (refused, cancelled, reversed_, opened, free, 99):
        assert settle(server, n, price="700").status_code == 404
        assert server.get(f"/rozliczenia/nowe/{n}").status_code == 404


# --- jedno rozliczenie na ważenie ---

def test_settled_once(server, conn, ready):  # noqa: F811
    n = intake(server, ready["A"])
    same = key()
    assert settled(server, n, price="700", form_key=same) == settled(server, n, price="700", form_key=same)
    assert settle(server, n, price="700").status_code == 404
    assert settlements.pending(conn) == []


def test_deduction_needs_note(server, conn, ready):  # noqa: F811
    n = intake(server, ready["A"])
    assert "skąd są" in settle(server, n, price="700", deduction="50").text
    assert settlements.get(conn, settled(server, n, price="700", deduction="50", notes="worki"))["amount"] == 1395000


def test_cancel_and_settle_again(server, conn, ready):  # noqa: F811
    n = intake(server, ready["A"])
    s = settled(server, n, price="700")
    assert "Podaj powód" in cancel(server, s, " ").text
    assert cancel(server, s).status_code == 303
    assert cancel(server, s).status_code == 400
    assert pay(server, s, "1").status_code == 400
    again = settled(server, n, price="710")
    assert settlements.get(conn, again)["amount"] == 1420000
    assert "Anulowane" in server.get("/rozliczenia?wszystkie=true").text


def test_settled_weighing_cannot_be_reversed(server, conn, ready):  # noqa: F811
    n = intake(server, ready["A"])
    s = settled(server, n, price="700")
    assert "jest rozliczone" in end(server, n, "wycofaj").text
    assert kg(conn, ready["A"]) == 20000
    cancel(server, s)
    assert end(server, n, "wycofaj").status_code == 303
    assert kg(conn, ready["A"]) == 0


# --- płatności ---

def test_payments(server, conn, ready):  # noqa: F811
    s = settled(server, intake(server, ready["A"]), price="700")
    assert settlements.balance(conn)["we_pay"] == 1400000
    assert pay(server, s, "4 000,50").status_code == 303
    row = settlements.get(conn, s)
    assert (row["state"], row["left"]) == ("Częściowo zapłacone", 999950)
    assert "zostało tylko" in pay(server, s, "9999,51").text
    assert "ma płatności" in cancel(server, s).text
    assert pay(server, s, "9999,50").status_code == 303
    assert settlements.get(conn, s)["state"] == "Zapłacone"
    assert settlements.listing(conn) == [] and settlements.balance(conn)["we_pay"] == 0
    assert pay(server, s, "0,01").status_code == 400


def test_void_payment(server, conn, ready):  # noqa: F811
    s = settled(server, intake(server, ready["A"]), price="700")
    pay(server, s, "14000")
    assert void(server, s, 1, " ").status_code == 400
    assert void(server, s, 1).status_code == 303
    assert void(server, s, 1).status_code == 400 and void(server, s, 99).status_code == 400
    assert settlements.get(conn, s)["left"] == 1400000
    assert "Anulowana" in server.get(f"/rozliczenia/{s}").text
    assert cancel(server, s).status_code == 303


def test_payment_saved_once(server, conn, ready):  # noqa: F811
    s = settled(server, intake(server, ready["A"]), price="700")
    same = key()
    for _ in range(2):
        assert pay(server, s, "5000", form_key=same).status_code == 303
    assert settlements.get(conn, s)["paid"] == 500000


@pytest.mark.parametrize("amount,day", [
    ("0", TODAY), ("-5", TODAY), ("abc", TODAY), ("", TODAY), ("1,555", TODAY), ("100", ""), ("100", "jutro"),
    ("100", (date.today() + timedelta(days=1)).isoformat()), ("100", "1999-12-31"),
])
def test_bad_payment(server, conn, ready, amount, day):  # noqa: F811
    s = settled(server, intake(server, ready["A"]), price="700")
    assert pay(server, s, amount, day).status_code == 400
    assert settlements.get(conn, s)["paid"] == 0


def test_large_settlement_can_be_paid_at_once(server, conn, ready):  # noqa: F811
    n = number(start(server, first="90000"))
    finish(server, n, "10000", ready["A"])
    s = settled(server, n, price="2000")
    assert pay(server, s, "160000").status_code == 303


# --- baza i uprawnienia ---

def test_database_protects_settlements(server, conn, ready):  # noqa: F811
    n = intake(server, ready["A"])
    s = settled(server, n, price="700")
    pay(server, s, "14000")
    cols = "form_key, weighing_id, kind, net_kg, price, grain_value, fumigation, deduction, amount, created_at, created_by"
    for sql in ("UPDATE settlements SET amount = 1", "DELETE FROM settlements", "UPDATE settlements SET cancelled_at = 1",
                "UPDATE payments SET amount = 1", "DELETE FROM payments",
                "INSERT INTO payments (form_key, settlement_id, amount, paid_on, created_at, created_by) "
                "VALUES ('x', 1, 1, '2026-01-01', 1, 1)",
                f"UPDATE weighings SET status = 'wycofane' WHERE id = {n}",
                f"INSERT INTO settlements ({cols}) VALUES ('y', {n}, 'zakup', 20000, 70000, 1400000, 0, 0, 1400000, 1, 1)"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)
    m = intake(server, ready["A"], vehicle="X 9")
    for values in (f"'z', {m}, 'zakup', 1, 70000, 70, 0, 0, 70, 1, 1",
                   f"'z', {m}, 'sprzedaz', 20000, 70000, 1400000, 0, 0, 1400000, 1, 1",
                   f"'z', {m}, 'gazowanie', 0, 0, 0, 500, 0, 500, 1, 1",
                   f"'z', {m}, 'zakup', 20000, 70000, 1400000, 0, 0, 1500000, 1, 1"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(f"INSERT INTO settlements ({cols}) VALUES ({values})")


def test_worker_has_no_access(server, computer, conn, ready):  # noqa: F811
    n = intake(server, ready["A"])
    s = settled(server, n, price="700")
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    for path in ("/rozliczenia", f"/rozliczenia/{s}", f"/rozliczenia/nowe/{n}"):
        assert other.get(path).status_code == 403
    for response in (settle(other, n, price="1"), pay(other, s, "1"), cancel(other, s), void(other, s, 1)):
        assert response.status_code == 403
    assert "ozliczeni" not in other.get(f"/wazenia/{n}").text
    assert f"/rozliczenia/{s}" in server.get(f"/wazenia/{n}").text


@pytest.mark.parametrize("method,path", [
    ("get", "/rozliczenia"), ("get", "/rozliczenia/1"), ("get", "/rozliczenia/nowe/1"), ("post", "/rozliczenia/nowe/1"),
    ("post", "/rozliczenia/1/platnosc"), ("post", "/rozliczenia/1/anuluj"), ("post", "/rozliczenia/1/platnosc/1/anuluj"),
])
def test_login_needed(server, computer, method, path):
    assert getattr(computer(), method)(path).headers.get("location") == "/logowanie"


def test_missing(server, ready):
    assert server.get("/rozliczenia/99").status_code == 404
    assert pay(server, 99, "5").status_code == 404
    assert cancel(server, 99).status_code == 404


def test_money_format():
    assert [format_money(v) for v in (0, 5, -5, -123456, 100000000)] == [
        "0,00 zł", "0,05 zł", "−0,05 zł", "−1 234,56 zł", "1 000 000,00 zł"]
