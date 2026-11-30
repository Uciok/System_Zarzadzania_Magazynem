import json
import sqlite3
import threading
from datetime import date

import pytest

from app import db, documents
from test_contracts import add as add_contract
from test_intake import begin
from test_login import add_worker, log_in
from test_settlements import intake
from test_stock import bins, conn, correct, key, kg  # noqa: F401
from test_warehouse import row_id
from test_weighings import end, examine, finish, number, ready, start  # noqa: F401

YEAR = date.today().year
FIRM = {"name": "Firma Testowa", "nip": "123-456-32-18", "street": "Polna 1", "postal_code": "00-001", "city": "Testowo",
        "phone": "600"}


@pytest.fixture
def firm(server, ready):  # noqa: F811
    assert server.post("/firma", data=FIRM).status_code == 303
    return ready


def issue(client, n, kind):
    return client.post(f"/wazenia/{n}/dokument", data={"type": kind})


def issued(client, n, kind):
    response = issue(client, n, kind)
    assert response.status_code == 303, response.text
    return int(response.headers["location"].split("/")[-1].split("?")[0])


def cancel(client, d, reason="zły adres"):
    return client.post(f"/dokumenty/{d}/anuluj", data={"reason": reason})


def outgoing(server, bin_id, **extra):
    n = number(start(server, "wydanie", first="9000", **extra))
    assert finish(server, n, "14000", bin_id).status_code == 303
    return n


def test_scale_ticket(server, conn, firm):  # noqa: F811
    n = intake(server, firm["A"], driver="Kierowca Testowy", notes="uwaga X")
    html = server.get(f"/dokumenty/{issued(server, n, 'KW')}").text
    for text in ("Kwit wagowy", f"KW/1/{YEAR}", "Firma Testowa", "1234563218", "Polna 1", "Rolnik Testowy", "EL 12345",
                 "Kierowca Testowy", "uwaga X", "30 000 kg", "10 000 kg", "20 000 kg",
                 "wilgotność 14%", "Szef Testowy"):
        assert text in html


def test_gross_and_tare_for_both_directions(server, conn, firm):  # noqa: F811
    c = documents.get(conn, issued(server, intake(server, firm["A"]), "KW"))["content"]
    assert (c["gross"]["kg"], c["tare"]["kg"], c["net_kg"]) == (30000, 10000, 20000)
    c = documents.get(conn, issued(server, outgoing(server, firm["A"]), "KW"))["content"]
    assert (c["gross"]["kg"], c["tare"]["kg"], c["net_kg"], c["moisture"]) == (14000, 9000, 5000, None)


def test_pz_and_wz(server, conn, firm):  # noqa: F811
    k = add_contract(server)
    n = intake(server, firm["A"], contract_id=k)
    html = server.get(f"/dokumenty/{issued(server, n, 'PZ')}").text
    assert "PZ – przyjęcie zewnętrzne" in html and "Dostawca" in html and "H1 / A" in html and "K/1" in html
    assert "zł" not in html.split("<article")[1]
    m = outgoing(server, firm["A"])
    html = server.get(f"/dokumenty/{issued(server, m, 'WZ')}").text
    assert "WZ – wydanie zewnętrzne" in html and "Młyn Testowy" in html and "5 000 kg" in html
    assert issue(server, n, "WZ").status_code == 400 and issue(server, m, "PZ").status_code == 400
    assert issue(server, n, "XX").status_code == 400


def test_numbers_run_per_type_and_year(server, conn, firm):  # noqa: F811
    a, b = intake(server, firm["A"]), intake(server, firm["A"])
    for n in (a, b):
        issued(server, n, "PZ")
    issued(server, a, "KW")
    assert sorted(documents.number(r) for r in conn.execute("SELECT * FROM documents")) == [
        f"KW/1/{YEAR}", f"PZ/1/{YEAR}", f"PZ/2/{YEAR}"]
    conn.execute("INSERT INTO documents (type, year, seq, weighing_id, content, created_at, created_by)"
                 " VALUES ('KW', 2020, 50, ?, '{}', 1, 1)", (b,))
    d = issued(server, intake(server, firm["A"]), "KW")
    assert documents.get(conn, d)["number"] == f"KW/2/{YEAR}"


def test_issued_once(server, conn, firm):  # noqa: F811
    n = intake(server, firm["A"])
    assert issued(server, n, "PZ") == issued(server, n, "PZ")
    html = server.get(f"/wazenia/{n}").text
    assert f"PZ/1/{YEAR}" in html and "Wystaw PZ" not in html and "Wystaw kwit wagowy" in html


def test_parallel_issue_gives_one_document(server, conn, firm):  # noqa: F811
    n = intake(server, firm["A"])
    results = []

    def run():
        c = db.connect()
        try:
            results.append(documents.issue(c, {"id": 1, "name": "x"}, n, "PZ"))
        finally:
            c.close()

    threads = [threading.Thread(target=run) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(set(results)) == 1 and len(results) == 5


def test_content_is_frozen(server, conn, firm):  # noqa: F811
    d = issued(server, intake(server, firm["A"]), "PZ")
    server.post("/firma", data={**FIRM, "name": "Nowa Firma"})
    server.post(f"/kontrahenci/{row_id('partners', 'Rolnik Testowy')}",
                data={"name": "Zmieniony", "is_supplier": "true"})
    html = server.get(f"/dokumenty/{d}").text
    sheet = html.split("<article")[1]
    assert "Firma Testowa" in sheet and "Rolnik Testowy" in sheet and "Nowa Firma" not in sheet
    cancel(server, d)
    new = issued(server, 1, "PZ")
    sheet = server.get(f"/dokumenty/{new}").text
    assert "Nowa Firma" in sheet and "Zmieniony" in sheet and f"PZ/2/{YEAR}" in sheet


def test_cancel(server, conn, firm):  # noqa: F811
    d = issued(server, intake(server, firm["A"]), "PZ")
    assert "Podaj powód" in cancel(server, d, " ").text
    assert cancel(server, d).status_code == 303
    assert cancel(server, d).status_code == 400
    assert "ANULOWANY: zły adres" in server.get(f"/dokumenty/{d}").text
    assert "Anulowany" in server.get("/dokumenty").text


def test_reversed_weighing_voids_documents(server, conn, firm):  # noqa: F811
    n = intake(server, firm["A"])
    d = issued(server, n, "PZ")
    end(server, n, "wycofaj", "zła tara")
    assert "ANULOWANY: ważenie wycofane: zła tara" in server.get(f"/dokumenty/{d}").text
    assert issue(server, n, "KW").status_code == 400
    html = server.get(f"/wazenia/{n}").text
    assert f"PZ/1/{YEAR}" in html and "Wystaw" not in html


def test_only_closed_weighings(server, conn, firm):  # noqa: F811
    n = begin(server)
    assert issue(server, n, "KW").status_code == 400 and issue(server, n, "PZ").status_code == 400
    examine(server, n, "20")
    assert issue(server, n, "KW").status_code == 400
    assert issue(server, 99, "KW").status_code == 404
    assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0


def test_company_is_required(server, conn, ready):  # noqa: F811
    n = intake(server, ready["A"])
    assert "Brakuje danych firmy" in issue(server, n, "PZ").text


@pytest.mark.parametrize("extra", [
    {"name": " "}, {"street": ""}, {"city": ""}, {"postal_code": ""}, {"nip": "123"}, {"name": "x" * 151},
])
def test_bad_company(server, conn, ready, extra):  # noqa: F811
    response = server.post("/firma", data={**FIRM, **extra})
    assert response.status_code == 400 and documents.company(conn) is None


def test_company_without_nip(server, conn, ready):  # noqa: F811
    assert server.post("/firma", data={**FIRM, "nip": "", "phone": ""}).status_code == 303
    sheet = server.get(f"/dokumenty/{issued(server, intake(server, ready['A']), 'PZ')}").text.split("<article")[1]
    assert "NIP" not in sheet and "tel." not in sheet


def test_html_is_escaped(server, conn, firm):  # noqa: F811
    n = intake(server, firm["A"], notes="<script>x</script>", vehicle="<b>1")
    html = server.get(f"/dokumenty/{issued(server, n, 'KW')}").text
    assert "<script>x" not in html and "<b>1" not in html and "&lt;script&gt;x" in html


def test_database_protects_documents(server, conn, firm):  # noqa: F811
    n = intake(server, firm["A"])
    issued(server, n, "PZ")
    o = begin(server, vehicle="X 1")
    cols = "type, year, seq, weighing_id, content, created_at, created_by"
    for sql in ("UPDATE documents SET content = '{}'", "UPDATE documents SET seq = 9", "DELETE FROM documents",
                f"INSERT INTO documents ({cols}) VALUES ('PZ', {YEAR}, 2, {n}, '{{}}', 1, 1)",
                f"INSERT INTO documents ({cols}) VALUES ('KW', {YEAR}, 1, {o}, '{{}}', 1, 1)",
                f"INSERT INTO documents ({cols}) VALUES ('WZ', {YEAR}, 1, {n}, '{{}}', 1, 1)"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)


def test_list_filter_and_pages(server, conn, firm, monkeypatch):  # noqa: F811
    monkeypatch.setattr(documents, "PAGE", 2)
    for i in range(3):
        issued(server, intake(server, firm["A"]), "PZ")
    issued(server, 1, "KW")
    html = server.get("/dokumenty?rodzaj=PZ").text
    assert f"PZ/3/{YEAR}" in html and f"PZ/1/{YEAR}" not in html and f"KW/1/{YEAR}" not in html
    assert "Starsze" in html
    assert f"PZ/1/{YEAR}" in server.get("/dokumenty?rodzaj=PZ&przed=2").text


def test_worker_issues_but_does_not_cancel(server, computer, conn, firm):  # noqa: F811
    n = intake(server, firm["A"])
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    d = issued(other, n, "PZ")
    assert "Anuluj dokument" not in other.get(f"/dokumenty/{d}").text
    assert cancel(other, d).status_code == 403
    assert other.get("/firma").status_code == 403 and other.post("/firma", data=FIRM).status_code == 403
    assert json.loads(conn.execute("SELECT content FROM documents").fetchone()[0])["issued_by"] == "Pracownik"


@pytest.mark.parametrize("method,path", [
    ("get", "/dokumenty"), ("get", "/dokumenty/1"), ("post", "/dokumenty/1/anuluj"), ("post", "/wazenia/1/dokument"),
    ("get", "/firma"), ("post", "/firma"),
])
def test_login_needed(server, computer, method, path):
    assert getattr(computer(), method)(path).headers.get("location") == "/logowanie"


def test_missing(server, ready):
    assert server.get("/dokumenty/99").status_code == 404
    assert cancel(server, 99).status_code == 404
