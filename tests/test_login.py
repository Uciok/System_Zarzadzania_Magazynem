import pytest

PASSWORD = "haslo-testowe"


def log_in(client, login="szef", password=PASSWORD):
    return client.post("/logowanie", data={"login": login, "password": password})


def add_worker(server, login="Żaneta", **extra):
    data = {"login": login, "name": "Pracownik", "password": PASSWORD, "repeat": PASSWORD, **extra}
    return server.post("/konta", data=data)


def user_id(login):
    from app import auth, db
    conn = db.connect()
    try:
        return conn.execute("SELECT id FROM users WHERE login_key = ?", (auth.login_key(login),)).fetchone()[0]
    finally:
        conn.close()


@pytest.mark.parametrize("method,path", [
    ("get", "/"), ("get", "/haslo"), ("post", "/haslo"), ("get", "/konta"), ("post", "/konta"),
    ("post", "/konta/1/aktywne"), ("post", "/konta/1/haslo"),
])
def test_pages_need_login(server, computer, method, path):
    response = getattr(computer(), method)(path)
    assert (response.status_code, response.headers.get("location")) == (303, "/logowanie")


def test_first_account_only_on_server_computer(computer):
    data = {"login": "a", "name": "A", "password": PASSWORD, "repeat": PASSWORD}
    assert computer().post("/pierwsze-konto", data=data).status_code == 403
    assert computer("127.0.0.1", "obca.example:8000").post("/pierwsze-konto", data=data).status_code == 403


def test_first_account_only_once(server):
    data = {"login": "drugi", "name": "D", "password": PASSWORD, "repeat": PASSWORD}
    assert server.post("/pierwsze-konto", data=data).status_code == 400


def test_second_computer_sees_the_same(server, computer):
    add_worker(server)
    other = computer()
    assert log_in(other).status_code == 303
    assert "Żaneta" in other.get("/konta").text
    assert "Żaneta" in server.get("/konta").text


def test_polish_login_ignores_case(server, computer):
    add_worker(server)
    assert log_in(computer(), "żANETA").status_code == 303
    assert "już istnieje" in add_worker(server, "ŻANETA").text


def test_wrong_password_and_lock(server, computer):
    other = computer()
    for _ in range(5):
        assert "Nieprawidłowy" in log_in(other, password="zle").text
    assert "Za dużo" in log_in(other).text
    assert log_in(computer("192.168.1.21")).status_code == 303


def test_worker_cannot_manage_accounts(server, computer):
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    assert other.get("/konta").status_code == 403
    assert "/konta" not in other.get("/").text
    assert add_worker(other, "nowy").status_code == 403
    assert other.post("/konta/1/haslo", data={"password": "x" * 9, "repeat": "x" * 9}).status_code == 403


def test_disabled_account_is_logged_out(server, computer):
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    server.post(f"/konta/{user_id('żaneta')}/aktywne", data={"active": "false"})
    assert other.get("/").status_code == 303
    assert log_in(other, "żaneta").status_code == 400


def test_last_admin_stays(server):
    response = server.post(f"/konta/{user_id('szef')}/aktywne", data={"active": "false"})
    assert "ostatniego administratora" in response.text
    assert server.get("/").status_code == 200


def test_password_change_logs_out_other_computers(server, computer):
    other = computer()
    log_in(other)
    data = {"old": "zle", "password": "nowe-haslo-1", "repeat": "nowe-haslo-1"}
    assert server.post("/haslo", data=data).status_code == 400
    assert server.post("/haslo", data={**data, "old": PASSWORD}).status_code == 303
    assert server.get("/").status_code == 200
    assert other.get("/").status_code == 303
    assert log_in(other).status_code == 400
    assert log_in(other, password="nowe-haslo-1").status_code == 303


def test_admin_resets_password(server, computer):
    add_worker(server)
    server.post(f"/konta/{user_id('żaneta')}/haslo", data={"password": "nowe-haslo-1", "repeat": "nowe-haslo-1"})
    assert log_in(computer(), "żaneta", "nowe-haslo-1").status_code == 303


def test_logout_ends_session(server):
    cookie = server.cookies["magazyn_sesja"]
    server.post("/wyloguj")
    server.cookies.set("magazyn_sesja", cookie)
    assert server.get("/").status_code == 303


def test_expired_session(server):
    from app import db
    conn = db.connect()
    conn.execute("UPDATE sessions SET expires_at = 1")
    conn.close()
    assert server.get("/").status_code == 303


def test_foreign_site_is_rejected(server):
    assert server.post("/wyloguj", headers={"Origin": "http://obca.example"}).status_code == 403
    assert server.post("/wyloguj", headers={"Origin": "http://localhost:8000"}).status_code == 303


def test_short_or_different_password(server):
    assert "co najmniej" in add_worker(server, password="krotkie", repeat="krotkie").text
    assert "takie same" in add_worker(server, repeat="inne-haslo").text


def test_html_is_escaped(server):
    add_worker(server, name="<script>x</script>")
    assert "<script>x" not in server.get("/konta").text


def test_database_has_no_plain_passwords_or_tokens(server, tmp_path):
    raw = b"".join(p.read_bytes() for p in tmp_path.glob("test.db*"))
    assert PASSWORD.encode() not in raw
    assert server.cookies["magazyn_sesja"].encode() not in raw


def set_expiry(seconds):
    import time

    from app import db
    conn = db.connect()
    conn.execute("UPDATE sessions SET expires_at = ?", (int(time.time()) + seconds,))
    conn.close()


def left():
    import time

    from app import db
    conn = db.connect()
    value = conn.execute("SELECT expires_at FROM sessions").fetchone()[0]
    conn.close()
    return value - int(time.time())


def test_idle_session_ends_and_activity_extends_it(server):
    assert 3590 <= left() <= 3600
    set_expiry(100)
    assert server.get("/").status_code == 200 and left() >= 3590
    set_expiry(-1)
    assert server.get("/").headers["location"] == "/logowanie"


def test_session_is_not_saved_on_every_click(server):
    set_expiry(3570)
    server.get("/")
    assert left() <= 3570


def test_protective_headers(server):
    for path in ("/", "/logowanie", "/static/style.css", "/nie-ma"):
        policy = server.get(path).headers["content-security-policy"]
        assert "default-src 'self'" in policy and "script" not in policy and "frame-ancestors 'none'" in policy
