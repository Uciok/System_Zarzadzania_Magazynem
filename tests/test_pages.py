from test_stock import bins  # noqa: F401
from test_weighings import ready, start  # noqa: F401


def test_unknown_page_is_readable(server):
    response = server.get("/nie-ma-takiej")
    assert response.status_code == 404 and "Nie ma takiej strony" in response.text and "<html" in response.text
    response = server.get("/wazenia/abc")
    assert response.status_code == 422 and "Nieprawidłowe dane" in response.text


def test_waiting_vehicle_is_on_the_plan(server, ready):  # noqa: F811
    assert "Żaden pojazd nie czeka" in server.get("/").text
    start(server, exam=False)
    html = server.get("/").text
    assert "EL 12345" in html and "czeka na badanie" in html


def test_every_menu_page_has_a_title_and_one_heading(server):
    for path in ("/", "/wazenia", "/ruchy", "/kontrakty", "/rozliczenia", "/dokumenty", "/kontrahenci", "/gatunki",
                 "/firma", "/konta", "/haslo"):
        html = server.get(path).text
        assert html.count("<h1>") == 1 and "<title> |" not in html
        assert path == "/haslo" or html.count('aria-current="page"') == 1
