import pytest

from app import partners
from app.errors import UserError
from test_login import add_worker, log_in
from test_warehouse import row_id, switch

# przykładowe numery z poprawną cyfrą kontrolną
NIP, NIP2 = "1234563218", "1111111111"


def add(client, name="Jan Testowy", **extra):
    data = {"name": name, "city": "Łódź", "is_supplier": "true", **extra}
    return client.post("/kontrahenci/nowy", data=data)


def test_add_supplier_and_recipient(server):
    assert "Nie ma jeszcze" in server.get("/kontrahenci").text
    assert add(server, nip="PL 123-456-32-18").status_code == 303
    assert add(server, "Młyn Testowy", is_supplier="", is_recipient="true").status_code == 303
    html = server.get("/kontrahenci").text
    assert "Jan Testowy" in html and "Młyn Testowy" in html and NIP in html
    html = server.get("/kontrahenci?rola=dostawcy").text
    assert "Jan Testowy" in html and "Młyn Testowy" not in html
    html = server.get("/kontrahenci?rola=odbiorcy").text
    assert "Jan Testowy" not in html and "Młyn Testowy" in html


@pytest.mark.parametrize("text,found", [
    ("jan", True), ("JAN łódź", True), ("ŁÓDŹ", True), ("123-456", True), ("600", True),
    ("kraków", False), ("jan kraków", False), ("%", False), ("", True), ("-", False),
])
def test_search(server, text, found):
    add(server, nip=NIP, phone="600100200")
    assert ("Jan Testowy" in server.get("/kontrahenci", params={"szukaj": text}).text) is found


def test_edit(server):
    add(server, nip=NIP)
    path = f"/kontrahenci/{row_id('partners', 'Jan Testowy')}"
    assert NIP in server.get(path).text
    data = {"name": "Jan Nowy", "city": "Łódź", "is_recipient": "true", "nip": NIP, "phone": "1"}
    assert server.post(path, data=data).status_code == 303
    html = server.get("/kontrahenci").text
    assert "Jan Nowy" in html and "Jan Testowy" not in html and "<td>Odbiorca</td>" in html


def test_duplicates(server):
    add(server, nip=NIP)
    assert "NIP już istnieje" in add(server, "Inny", nip=NIP).text
    assert "już istnieje" in add(server, " JAN  testowy", city="łódź").text
    assert add(server, city="Kraków").status_code == 303
    assert add(server, "Bez NIP 1").status_code == 303
    assert add(server, "Bez NIP 2").status_code == 303
    path = f"/kontrahenci/{row_id('partners', 'Bez NIP 2')}"
    assert "NIP już istnieje" in server.post(path, data={"name": "Bez NIP 2", "is_supplier": "true", "nip": NIP}).text


@pytest.mark.parametrize("extra,message", [
    ({"name": " "}, "Podaj nazwę"), ({"is_supplier": ""}, "Zaznacz"), ({"nip": "123"}, "10 cyfr"),
    ({"nip": "1234563219"}, "nieprawidłowy"), ({"nip": "0000000000"}, "nieprawidłowy"),
    ({"email": "zly"}, "e-mail"), ({"notes": "x" * 501}, "za długie"),
])
def test_bad_data_keeps_the_form(server, extra, message):
    response = add(server, **{"street": "Polna 7", **extra})
    assert response.status_code == 400
    assert message in response.text and "Polna 7" in response.text
    assert "Polna 7" not in server.get("/kontrahenci").text


def test_nip_forms():
    assert partners.parse_nip("111-111-11-11") == NIP2
    assert partners.parse_nip("  ") is None
    with pytest.raises(UserError):
        partners.parse_nip("١٢٣٤٥٦٣٢١٨")


def test_worker_adds_but_does_not_disable(server, computer):
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    assert add(other).status_code == 303
    path = f"/kontrahenci/{row_id('partners', 'Jan Testowy')}"
    assert "Wyłącz kontrahenta" not in other.get(path).text
    assert switch(other, path + "/aktywny", False).status_code == 403
    assert switch(server, path + "/aktywny", False).status_code == 303
    assert "Wyłączony" in other.get("/kontrahenci").text


def test_html_is_escaped(server):
    add(server, "<script>x</script>", notes='"><b>')
    assert "<script>x" not in server.get("/kontrahenci").text
    assert '"><b>' not in server.get(f"/kontrahenci/{row_id('partners', '<script>x</script>')}").text


@pytest.mark.parametrize("method,path", [
    ("get", "/kontrahenci"), ("get", "/kontrahenci/nowy"), ("post", "/kontrahenci/nowy"),
    ("get", "/kontrahenci/1"), ("post", "/kontrahenci/1"), ("post", "/kontrahenci/1/aktywny"),
])
def test_login_needed(server, computer, method, path):
    assert getattr(computer(), method)(path).headers.get("location") == "/logowanie"


def test_missing_partner(server):
    assert server.get("/kontrahenci/99").status_code == 404
    assert server.post("/kontrahenci/99", data={"name": "x"}).status_code == 404
    assert switch(server, "/kontrahenci/99/aktywny", False).status_code == 404
    assert server.get("/kontrahenci/" + "9" * 30).status_code == 404
