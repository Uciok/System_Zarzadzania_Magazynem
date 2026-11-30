import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app import db, intake, weighings
from app.web import format_money, format_percent
from test_login import add_worker, log_in, user_id
from test_stock import bins, conn, key, kg  # noqa: F401
from test_warehouse import row_id
from test_weighings import end, examine, finish, number, ready, start  # noqa: F401


def begin(client, vehicle="EL 12345", **extra):
    return number(start(client, vehicle=vehicle, exam=False, **extra))


def gas(client, n, hours=24, who="szef"):
    planned = (datetime.now() + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M")
    return client.post(f"/wazenia/{n}/gazowanie", data={"planned_end": planned, "responsible_id": user_id(who)})


def confirm(client, n, fee="250,50", note="krócej", **extra):
    data = {"ended": "true", "aired": "true", "fee": fee, "note": note, **extra}
    return client.post(f"/wazenia/{n}/koniec-gazowania", data=data)


def reweigh(client, n, first="29 900"):
    return client.post(f"/wazenia/{n}/ponownie", data={"first_kg": first})


def back(client, n, reason="dostawca zabiera"):
    return client.post(f"/wazenia/{n}/zwrot", data={"reason": reason})


def state(conn, n):  # noqa: F811
    row = weighings.get(conn, n)
    return row["status"], row["stage"]


def to_second_exam(client):
    n = begin(client)
    examine(client, n, pests="1")
    assert gas(client, n).status_code == 303
    assert confirm(client, n).status_code == 303
    assert reweigh(client, n).status_code == 303
    return n


# --- pierwsze badanie ---

def test_good_exam_opens_second_weighing(server, conn, ready):  # noqa: F811
    n = begin(server)
    assert "dobry wynik badania" in finish(server, n, "10000", ready["A"]).text
    response = examine(server, n)
    assert response.headers["location"] == "/wazenia?ok=dobre"
    assert finish(server, n, "10000", ready["A"]).status_code == 303
    assert kg(conn, ready["A"]) == 20000


@pytest.mark.parametrize("moisture,dirty,pests,status,stage", [
    ("14", "0", "0", "otwarte", "wazenie2"), ("14,00", "0", "0", "otwarte", "wazenie2"),
    ("14.01", "0", "0", "odmowa", "badanie"), ("14,1", "0", "0", "odmowa", "badanie"),
    ("12", "1", "0", "odmowa", "badanie"), ("12", "0", "1", "otwarte", "gazowanie"),
    ("15", "0", "1", "odmowa", "badanie"), ("12", "1", "1", "odmowa", "badanie"),
])
def test_first_exam_results(server, conn, ready, moisture, dirty, pests, status, stage):  # noqa: F811
    n = begin(server)
    assert examine(server, n, moisture, dirty, pests).status_code == 303
    assert state(conn, n) == (status, stage)
    assert kg(conn, ready["A"]) == 0


def test_refusal_keeps_reason_and_frees_the_vehicle(server, conn, ready):  # noqa: F811
    n = begin(server)
    examine(server, n, "16,5", dirty="1")
    html = server.get(f"/wazenia/{n}").text
    assert "Odmowa przyjęcia" in html and "Za wysoka wilgotność, dużo zanieczyszczeń" in html and "16,5%" in html
    assert finish(server, n, "10000", ready["A"]).status_code == 400
    assert end(server, n, "anuluj").status_code == 400
    assert examine(server, n).status_code == 400
    assert begin(server)


@pytest.mark.parametrize("moisture,dirty,pests", [
    ("", "0", "0"), ("abc", "0", "0"), ("-1", "0", "0"), ("101", "0", "0"), ("13,555", "0", "0"),
    ("13", "", "0"), ("13", "0", ""), ("13", "2", "0"), ("١٣", "0", "0"),
])
def test_bad_exam_form(server, conn, ready, moisture, dirty, pests):  # noqa: F811
    n = begin(server)
    assert examine(server, n, moisture, dirty, pests).status_code == 400
    assert state(conn, n) == ("otwarte", "badanie")


def test_limit_per_commodity(server, conn, ready):  # noqa: F811
    path = f"/gatunki/{row_id('commodities', 'Żyto')}"
    assert server.post(path, data={"name": "Żyto", "max_moisture": "0"}).status_code == 400
    assert server.post(path, data={"name": "Żyto", "max_moisture": "13,5"}).status_code == 303
    assert "13,5%" in server.get("/gatunki").text
    n = begin(server)
    examine(server, n, "13,6")
    assert state(conn, n)[0] == "odmowa"
    m = begin(server, commodity="Owies")
    examine(server, m, "13,6")
    assert state(conn, m) == ("otwarte", "wazenie2")
    server.post(path, data={"name": "Żyto", "max_moisture": "20"})
    assert "próg 13,5%" in server.get(f"/wazenia/{n}").text


def test_issue_needs_no_exam(server, conn, ready):  # noqa: F811
    n = number(start(server, "wydanie", first="9000"))
    assert state(conn, n) == ("otwarte", "wazenie2")
    assert examine(server, n).status_code == 400


# --- gazowanie ---

def test_whole_gassing_path(server, conn, ready):  # noqa: F811
    n = begin(server)
    examine(server, n, pests="1")
    assert "Nie rozpoczęto" in server.get("/wazenia").text
    assert finish(server, n, "10000", ready["A"]).status_code == 400
    gas(server, n)
    html = server.get("/wazenia").text
    assert "Gazowanie (1)" in html and "Szef Testowy" in html
    assert examine(server, n).status_code == 400 and reweigh(server, n).status_code == 400
    confirm(server, n)
    assert "wracają na wagę (1)" in server.get("/wazenia").text
    assert examine(server, n).status_code == 400
    assert finish(server, n, "10000", ready["A"]).status_code == 400
    reweigh(server, n)
    assert finish(server, n, "10000", ready["A"]).status_code == 400
    examine(server, n)
    assert finish(server, n, "10000", ready["A"]).status_code == 303
    assert kg(conn, ready["A"]) == 19900
    row = weighings.get(conn, n)
    assert (row["initial_kg"], row["first_kg"], row["net_kg"]) == (30000, 29900, 19900)
    html = server.get(f"/wazenia/{n}").text
    assert "250,50 zł" in html and "30 000 kg" in html and "Badanie 2" in html


@pytest.mark.parametrize("moisture,dirty,pests", [("14,5", "0", "0"), ("12", "1", "0"), ("12", "0", "1")])
def test_bad_second_exam_is_a_return(server, conn, ready, moisture, dirty, pests):  # noqa: F811
    n = to_second_exam(server)
    examine(server, n, moisture, dirty, pests)
    assert state(conn, n)[0] == "zwrot"
    assert kg(conn, ready["A"]) == 0
    assert intake.fumigation(conn, n)["fee"] == 25050
    assert finish(server, n, "10000", ready["A"]).status_code == 400


def test_only_responsible_person_confirms(server, computer, conn, ready):  # noqa: F811
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    n = begin(server)
    examine(server, n, pests="1")
    gas(server, n, who="żaneta")
    assert "tylko osoba odpowiedzialna" in confirm(server, n).text
    path = f"/wazenia/{n}/odpowiedzialny"
    assert other.post(path, data={"responsible_id": user_id("szef")}).status_code == 403
    assert server.post(path, data={"responsible_id": "99"}).status_code == 400
    assert server.post(path, data={"responsible_id": user_id("szef")}).status_code == 303
    assert confirm(other, n).status_code == 400
    assert confirm(server, n).status_code == 303
    assert server.post(path, data={"responsible_id": user_id("żaneta")}).status_code == 400


def test_early_end_needs_reason(server, conn, ready):  # noqa: F811
    n = begin(server)
    examine(server, n, pests="1")
    gas(server, n)
    assert "Planowany koniec jeszcze nie minął" in confirm(server, n, note=" ").text
    conn.execute("UPDATE fumigations SET planned_end = 1")
    assert "(minął)" in server.get("/wazenia").text
    assert confirm(server, n, note="").status_code == 303


@pytest.mark.parametrize("extra", [
    {"ended": ""}, {"aired": ""}, {"fee": ""}, {"fee": "-5"}, {"fee": "1,555"}, {"fee": "100001"}, {"fee": "abc"},
])
def test_bad_confirmation(server, conn, ready, extra):  # noqa: F811
    n = begin(server)
    examine(server, n, pests="1")
    gas(server, n)
    assert confirm(server, n, **extra).status_code == 400
    assert state(conn, n) == ("otwarte", "gazowanie")


@pytest.mark.parametrize("data", [
    {"planned_end": ""}, {"planned_end": "jutro"}, {"planned_end": "2020-01-01T10:00"},
    {"planned_end": "9999-01-01T10:00"}, {"responsible_id": "99"}, {"responsible_id": ""},
])
def test_bad_gassing_start(server, conn, ready, data):  # noqa: F811
    n = begin(server)
    examine(server, n, pests="1")
    good = {"planned_end": (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"), "responsible_id": "1"}
    assert server.post(f"/wazenia/{n}/gazowanie", data={**good, **data}).status_code == 400
    assert intake.fumigation(conn, n) is None


def test_gassing_only_after_pests_and_once(server, conn, ready):  # noqa: F811
    n = begin(server)
    assert gas(server, n).status_code == 400
    assert confirm(server, n).status_code == 400
    examine(server, n, pests="1")
    assert confirm(server, n).status_code == 400
    assert gas(server, n).status_code == 303
    assert "już rozpoczęte" in gas(server, n).text
    assert confirm(server, n).status_code == 303
    assert confirm(server, n).status_code == 400
    assert reweigh(server, n).status_code == 303
    assert reweigh(server, n).status_code == 400


def test_cancel_and_return(server, conn, ready):  # noqa: F811
    n = begin(server)
    assert back(server, n).status_code == 400
    examine(server, n, pests="1")
    assert end(server, n, "anuluj").status_code == 303  # gazowanie jeszcze się nie zaczęło
    n = begin(server)
    examine(server, n, pests="1")
    gas(server, n)
    assert "Użyj zwrotu" in end(server, n, "anuluj").text
    assert back(server, n).status_code == 400
    confirm(server, n)
    assert back(server, n, " ").status_code == 400
    assert back(server, n).status_code == 303
    assert state(conn, n)[0] == "zwrot"
    assert back(server, n).status_code == 400


def test_gassed_vehicle_does_not_block_others(server, conn, ready):  # noqa: F811
    a = begin(server, vehicle="A 1")
    examine(server, a, pests="1")
    gas(server, a)
    b = begin(server, vehicle="B 1")
    examine(server, b)
    assert finish(server, b, "10000", ready["A"]).status_code == 303
    assert state(conn, a) == ("otwarte", "gazowanie")
    assert start(server, vehicle="A 1").status_code == 400


def test_two_exams_at_different_vehicles(server, conn, ready):  # noqa: F811
    a, b = begin(server, vehicle="A 1"), begin(server, vehicle="B 1")
    assert "na badanie (2)" in server.get("/wazenia").text
    examine(server, b, "20")
    examine(server, a)
    assert (state(conn, a)[1], state(conn, b)[0]) == ("wazenie2", "odmowa")


# --- pilnowanie w bazie ---

def test_database_protects_exams(server, conn, ready):  # noqa: F811
    n = begin(server)
    cols = "weighing_id, nr, moisture, limit_value, dirty, pests, result, user_id, created_at"
    for values in (f"{n}, 1, 1500, 1400, 0, 0, 'ok', 1, 1", f"{n}, 2, 1200, 1400, 0, 0, 'ok', 1, 1",
                   f"{n}, 1, 1200, 1400, 0, 1, 'ok', 1, 1"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(f"INSERT INTO exams ({cols}) VALUES ({values})")
    with pytest.raises(sqlite3.IntegrityError, match="brak dobrego wyniku"):
        conn.execute(f"UPDATE weighings SET status = 'zamkniete' WHERE id = {n}")
    examine(server, n, pests="1")
    gas(server, n)
    confirm(server, n)
    for sql in ("UPDATE exams SET result = 'ok'", "DELETE FROM exams", "UPDATE fumigations SET fee = 0",
                "DELETE FROM fumigations", "UPDATE weighings SET first_kg = 1",
                "UPDATE weighings SET first_kg = 1, stage = 'badanie'"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)


@pytest.mark.parametrize("method,path", [
    ("post", f"/wazenia/1/{p}") for p in
    ("badanie", "gazowanie", "koniec-gazowania", "ponownie", "zwrot", "odpowiedzialny")
])
def test_login_needed(server, computer, method, path):
    assert getattr(computer(), method)(path).headers.get("location") == "/logowanie"


def test_missing_weighing(server):
    assert examine(server, 99).status_code == 404
    assert back(server, 99).status_code == 404


def test_formats():
    assert [format_percent(v) for v in (1400, 1350, 1325, 1000, 5)] == ["14%", "13,5%", "13,25%", "10%", "0,05%"]
    assert format_money(123456) == "1 234,56 zł"


# --- przebudowa bazy z kroku 7 ---

def test_upgrade_from_step_7(tmp_path):
    old = sqlite3.connect(tmp_path / "test.db")
    old.executescript((Path(__file__).parent / "schema_krok7.sql").read_text())
    old.executescript("""
        INSERT INTO users VALUES (1, 'szef', 'szef', 'Szef', 'x:y', 1, 1, 0);
        INSERT INTO sections VALUES (1, 'H1', ''); INSERT INTO commodities VALUES (1, 'Żyto', 'żyto', 1);
        INSERT INTO bins VALUES (1, 1, 'A', 'a', 1, 1);
        INSERT INTO partners (id, name, name_key, is_supplier, is_recipient) VALUES (1, 'R', 'r', 1, 1);
        INSERT INTO operations VALUES (1, 'k', 'przyjecie', 'Ważenie 1', 1, 5);
        INSERT INTO movements VALUES (1, 1, 1, 1, 20000);
        INSERT INTO weighings (id, form_key, direction, partner_id, commodity_id, vehicle, vehicle_key, first_kg,
            first_at, first_user_id) VALUES (1, 'a', 'przyjecie', 1, 1, 'A', 'A', 30000, 1, 1),
            (2, 'b', 'przyjecie', 1, 1, 'B', 'B', 30000, 1, 1), (3, 'c', 'wydanie', 1, 1, 'C', 'C', 9000, 1, 1),
            (4, 'd', 'przyjecie', 1, 1, 'D', 'D', 9000, 1, 1);
        UPDATE weighings SET status = 'zamkniete', second_kg = 10000, second_at = 2, second_user_id = 1,
            net_kg = 20000, bin_id = 1, operation_id = 1 WHERE id = 1;
        UPDATE weighings SET status = 'anulowane', end_reason = 'x', end_at = 3, end_user_id = 1 WHERE id = 4;
        PRAGMA user_version = 1;
    """)
    old.close()
    for _ in range(2):
        db.init()
    conn = db.connect()  # noqa: F811
    assert [(w["status"], w["stage"], w["net_kg"]) for w in conn.execute("SELECT * FROM weighings ORDER BY id")] == [
        ("zamkniete", "wazenie2", 20000), ("otwarte", "badanie", None), ("otwarte", "wazenie2", None),
        ("anulowane", "wazenie2", None)]
    assert conn.execute("SELECT max_moisture FROM commodities").fetchone()[0] == 1400
    assert kg(conn, 1) == 20000
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'weighings_old'").fetchone()
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    weighings.reverse(conn, 1, 1, "próba", "k" * 32)
    assert kg(conn, 1) == 0
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM weighings")
    conn.close()


def test_failed_upgrade_leaves_old_data(tmp_path, monkeypatch):
    old = sqlite3.connect(tmp_path / "test.db")
    old.executescript((Path(__file__).parent / "schema_krok7.sql").read_text())
    old.close()
    monkeypatch.setattr(db, "SCHEMA", db.SCHEMA + " CREATE BLAD;")
    with pytest.raises(sqlite3.OperationalError):
        db.init()
    monkeypatch.undo()
    old = sqlite3.connect(tmp_path / "test.db")
    names = {r[0] for r in old.execute("SELECT name FROM sqlite_master")}
    assert "weighings" in names and "exams" not in names and "weighings_no_delete" in names
    old.close()
