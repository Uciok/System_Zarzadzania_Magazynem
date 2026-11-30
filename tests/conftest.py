import pytest
from fastapi.testclient import TestClient

from app import auth
from app.main import app


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGAZYN_DB", str(tmp_path / "test.db"))
    auth._failures.clear()


@pytest.fixture
def computer():
    """Osobny komputer: własny adres i własne ciasteczka."""
    opened = []

    def make(ip="192.168.1.20", host="192.168.1.10:8000"):
        client = TestClient(app, base_url=f"http://{host}", client=(ip, 50000), follow_redirects=False)
        client.__enter__()
        opened.append(client)
        return client

    yield make
    for client in opened:
        client.__exit__(None, None, None)


@pytest.fixture
def server(computer):
    """Komputer-serwer z założonym kontem administratora."""
    client = computer("127.0.0.1", "localhost:8000")
    response = client.post("/pierwsze-konto", data={
        "login": "Szef", "name": "Szef Testowy", "password": "haslo-testowe", "repeat": "haslo-testowe"})
    assert response.status_code == 303
    return client
