import sqlite3

import pytest

from app import db
from app.main import app
from fastapi.testclient import TestClient
from test_login import add_worker, log_in


def row_id(table, name):
    conn = db.connect()
    try:
        column, value = ("code", name) if table == "sections" else ("name_key", db.text_key(name))
        return conn.execute(f"SELECT id FROM {table} WHERE {column} = ?", (value,)).fetchone()[0]
    finally:
        conn.close()


def add_bin(client, name="Pole 1", commodity="Żyto", section="H1"):
    return client.post(f"/sekcje/{row_id('sections', section)}/pola", data={
        "name": name, "commodity_id": row_id("commodities", commodity) if commodity else ""})


def switch(client, path, active):
    return client.post(path, data={"active": str(active).lower()})


def test_sections_and_commodities_are_there(server):
    html = server.get("/").text
    assert all(code in html for code in ("H1", "H2A", "H2B"))
    html = server.get("/gatunki").text
    assert all(name in html for name in ("Pszenica", "Żyto", "Owies", "Pszenżyto"))


def test_add_rename_and_disable_commodity(server):
    assert server.post("/gatunki", data={"name": "Kukurydza"}).status_code == 303
    cid = row_id("commodities", "kukurydza")
    assert server.post(f"/gatunki/{cid}", data={"name": "Kukurydza sucha", "max_moisture": "13,5"}).status_code == 303
    assert "Kukurydza sucha" in server.get("/").text
    switch(server, f"/gatunki/{cid}/aktywny", False)
    assert "Kukurydza sucha" not in server.get("/").text
    assert "już istnieje" in server.post("/gatunki", data={"name": "  ŻYTO "}).text
    assert server.post("/gatunki", data={"name": "  "}).status_code == 400


def test_bin_has_one_commodity_and_unique_name_in_section(server):
    assert add_bin(server).status_code == 303
    assert "o takiej nazwie" in add_bin(server, "POLE  1", "Owies").text
    assert add_bin(server, section="H2B").status_code == 303


def test_update_bin(server):
    add_bin(server)
    bin_id = row_id("bins", "Pole 1")
    owies = row_id("commodities", "Owies")
    assert server.post(f"/pola/{bin_id}", data={"name": "Lewe", "commodity_id": owies}).status_code == 303
    html = server.get("/").text
    assert "Lewe" in html and "<span>Owies</span>" in html
    server.post(f"/pola/{bin_id}", data={"name": "Lewe", "commodity_id": ""})
    assert "<span>Bez gatunku</span>" in server.get("/").text


def test_used_commodity_cannot_be_disabled(server):
    add_bin(server)
    path = f"/gatunki/{row_id('commodities', 'Żyto')}/aktywny"
    assert "przypisany do pola" in switch(server, path, False).text
    bin_path = f"/pola/{row_id('bins', 'Pole 1')}/aktywne"
    assert switch(server, bin_path, False).status_code == 303
    assert switch(server, path, False).status_code == 303
    assert "wyłączony" in switch(server, bin_path, True).text
    assert add_bin(server, "Inne").status_code == 400


@pytest.mark.parametrize("path,data", [
    ("/sekcje/99/pola", {"name": "x"}), ("/pola/99", {"name": "x"}), ("/pola/99/aktywne", {"active": "false"}),
    ("/gatunki/99", {"name": "x", "max_moisture": "14"}), ("/gatunki/99/aktywny", {"active": "false"}),
    ("/sekcje/1/pola", {"name": "x", "commodity_id": "99"}), ("/sekcje/1/pola", {"name": "x", "commodity_id": "abc"}),
])
def test_missing_rows(server, path, data):
    assert server.post(path, data=data).status_code == 400


def test_worker_can_look_but_not_change(server, computer):
    add_bin(server)
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    for path in ("/", "/gatunki"):
        html = other.get(path).text
        assert other.get(path).status_code == 200 and "Dodaj" not in html and "Zmień</summary>" not in html
    assert "Pole 1" in other.get("/").text
    for path in ("/gatunki", "/gatunki/1", "/gatunki/1/aktywny", "/sekcje/1/pola", "/pola/1", "/pola/1/aktywne"):
        assert other.post(path, data={"name": "x", "active": "false"}).status_code == 403


@pytest.mark.parametrize("path", ["/gatunki", "/sekcje/1/pola", "/pola/1"])
def test_login_needed(server, computer, path):
    assert computer().post(path, data={"name": "x"}).status_code == 303


def test_old_database_gets_tables_once_and_keeps_accounts(tmp_path):
    """Baza z kroku 3: konta zostają, a dane początkowe nie wracają po zmianach."""
    conn = sqlite3.connect(tmp_path / "test.db")
    conn.executescript(db.SCHEMA.split("CREATE TABLE IF NOT EXISTS commodities")[0])
    conn.execute("INSERT INTO users VALUES (1, 'szef', 'szef', 'Szef', 'x:y', 1, 1, 0)")
    conn.commit()
    conn.close()
    for _ in range(2):
        with TestClient(app):
            pass
    conn = db.connect()
    assert conn.execute("SELECT name FROM users").fetchone()[0] == "Szef"
    assert conn.execute("SELECT COUNT(*) FROM sections").fetchone()[0] == 3
    conn.execute("UPDATE commodities SET name_key = 'zmienione' WHERE id = 1")
    with TestClient(app):
        pass
    assert conn.execute("SELECT COUNT(*) FROM commodities").fetchone()[0] == 4
    conn.close()
