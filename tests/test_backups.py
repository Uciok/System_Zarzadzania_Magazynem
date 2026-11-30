import sqlite3
import stat
from contextlib import closing
from datetime import date

import pytest

import kopia
from app import backups, db
from app.errors import UserError
from test_login import add_worker, log_in

PASSWORD = "dlugie haslo testowe"


def add(server, name="Rolnik Testowy"):
    return server.post("/kontrahenci/nowy", data={"name": name, "city": "Łódź", "role": "dostawca"})


def names(path=None):
    with closing(sqlite3.connect(path or db.db_path())) as conn:
        return [r[0] for r in conn.execute("SELECT name FROM partners ORDER BY id")]


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Szybsze wyprowadzanie klucza, żeby testy nie trwały długo."""
    import hashlib
    monkeypatch.setattr(backups, "_derive", lambda p, s: hashlib.scrypt(p.encode(), salt=s, n=2, r=8, p=1, dklen=32))


@pytest.fixture
def second(server, tmp_path):
    place = tmp_path / "pendrive"
    place.mkdir()
    backups.configure(str(place), PASSWORD, PASSWORD)
    return place


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_local_copy(server):
    add(server)
    path = backups.make()
    assert names(path) == ["Rolnik Testowy"] and mode(path) == 0o600 and mode(path.parent) == 0o700
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    assert [p.name for p in path.parent.iterdir()] == [path.name]
    assert backups.make() != path
    assert server.get("/").status_code == 200  # oryginał nadal ma sesje


def test_encrypted_copy(server, second):
    add(server)
    backups.now()
    (path,) = backups.files(second, ".szyfr")
    raw = path.read_bytes()
    assert b"Rolnik" not in raw and b"SQLite" not in raw and mode(path) == 0o600
    assert backups.decrypt(raw, PASSWORD).startswith(b"SQLite format 3")
    for bad in ("zle haslo", "", PASSWORD + " "):
        with pytest.raises(UserError, match="Złe hasło"):
            backups.decrypt(raw, bad)
    for i in (5, len(backups.MAGIC) + 20, len(raw) - 1):
        with pytest.raises(UserError):
            backups.decrypt(raw[:i] + bytes([raw[i] ^ 1]) + raw[i + 1:], PASSWORD)
    with pytest.raises(UserError):
        backups.decrypt(raw[:20], PASSWORD)


def test_password_is_not_stored(server, second):
    path = db.db_path().parent / "kopie.json"
    assert PASSWORD not in path.read_text() and mode(path) == 0o600


def test_same_content_gives_different_files():
    key = bytes(32)
    assert backups.encrypt(b"x", key, bytes(16)) != backups.encrypt(b"x", key, bytes(16))


@pytest.mark.parametrize("target,password,repeat,message", [
    ("", PASSWORD, PASSWORD, "folderu"), ("/nie/ma/takiego", PASSWORD, PASSWORD, "folderu"),
    (".", "krotkie", "krotkie", "12 znaków"), (".", PASSWORD, "inne", "takie same"),
])
def test_bad_settings(server, target, password, repeat, message):
    with pytest.raises(UserError, match=message):
        backups.configure(target, password, repeat)
    assert backups.config() is None


def test_unpack(server, second, tmp_path):
    add(server)
    backups.now()
    (path,) = backups.files(second, ".szyfr")
    backups.unpack(path, tmp_path / "odczyt.db", PASSWORD)
    assert names(tmp_path / "odczyt.db") == ["Rolnik Testowy"]
    with pytest.raises(UserError, match="już istnieje"):
        backups.unpack(path, tmp_path / "odczyt.db", PASSWORD)
    (tmp_path / "smieci.db").write_bytes(b"to nie baza" * 100)
    with pytest.raises(UserError):
        backups.unpack(tmp_path / "smieci.db", tmp_path / "x.db")
    assert not (tmp_path / "x.db").exists()


def test_restore(server, second):
    add(server)
    backups.now()
    (path,) = backups.files(second, ".szyfr")
    add(server, "Dodany później")
    previous = backups.restore(path, PASSWORD)
    assert names() == ["Rolnik Testowy"] and names(previous) == ["Rolnik Testowy", "Dodany później"]
    assert server.get("/").headers["location"] == "/logowanie"
    assert log_in(server).status_code == 303 and add(server, "Nowy").status_code == 303


def test_restore_refuses_bad_copy(server, second):
    add(server)
    backups.now()
    (path,) = backups.files(second, ".szyfr")
    with pytest.raises(UserError, match="Złe hasło"):
        backups.restore(path, "zle haslo zupelnie")
    path.with_name("zla.db").write_bytes(b"x" * 5000)
    with pytest.raises(UserError, match="uszkodzona"):
        backups.restore(path.with_name("zla.db"))
    assert names() == ["Rolnik Testowy"]


def test_restore_over_broken_database(server, second):
    add(server)
    backups.now()
    (path,) = backups.files(second, ".szyfr")
    for end in ("-wal", "-shm"):
        db.db_path().with_name(db.db_path().name + end).unlink(missing_ok=True)
    db.db_path().write_bytes(b"zepsute" * 1000)
    aside = backups.restore(path, PASSWORD)
    assert names() == ["Rolnik Testowy"] and (aside / db.db_path().name).read_bytes().startswith(b"zepsute")


def test_restore_needs_free_database(server, second):
    add(server)
    backups.now()
    (path,) = backups.files(second, ".szyfr")
    with closing(db.connect()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(UserError, match="używana"):
            backups.restore(path, PASSWORD)
        conn.execute("ROLLBACK")
    assert names() == ["Rolnik Testowy"]


def test_daily(server, second):
    backups.tick()
    backups.tick()
    assert len(backups.files(backups.folder(), ".db")) == len(backups.files(second, ".szyfr")) == 1
    old = backups.files(backups.folder(), ".db")[0]
    old.rename(old.with_name("magazyn-2020-01-01-120000.db"))
    backups.tick()
    assert len(backups.files(backups.folder(), ".db")) == 2


def test_missing_second_place(server, second):
    second.rmdir()
    backups.tick()
    assert len(backups.files(backups.folder(), ".db")) == 1
    assert backups.status()["problems"] == ["Drugie miejsce jest niedostępne. Podłącz dysk."]
    second.mkdir()
    backups.tick()
    assert backups.status()["problems"] == [] and len(backups.files(second, ".szyfr")) == 1


def test_prune_keeps_recent_and_monthly(server, tmp_path):
    for month in range(1, 13):
        for day in range(1, 29):
            (tmp_path / f"magazyn-2025-{month:02d}-{day:02d}-120000.db").touch()
    (tmp_path / "wazne.db").touch()
    (tmp_path / "magazyn-notatki.txt").touch()
    backups._prune(tmp_path)
    left = {p.name for p in backups.files(tmp_path, ".db")}
    assert len(left) == 30 + 11  # ostatnie 30 to grudzień i 2 dni listopada
    assert {f"magazyn-2025-{m:02d}-01-120000.db" for m in range(1, 13)} <= left
    assert (tmp_path / "wazne.db").exists() and (tmp_path / "magazyn-notatki.txt").exists()


def test_command_line(server, second, tmp_path, monkeypatch, capsys):
    add(server)
    monkeypatch.setattr(kopia, "app_is_running", lambda: False)
    monkeypatch.setattr(kopia.getpass, "getpass", lambda *_: PASSWORD)
    assert kopia.main(["teraz"]) == 0 and kopia.main(["lista"]) == 0
    (path,) = backups.files(second, ".szyfr")
    assert path.name in capsys.readouterr().out
    assert kopia.main(["rozpakuj", str(path), str(tmp_path / "a.db")]) == 0
    add(server, "Dodany później")
    monkeypatch.setattr("builtins.input", lambda *_: "nie")
    assert kopia.main(["przywroc", str(path)]) == 1 and len(names()) == 2
    monkeypatch.setattr("builtins.input", lambda *_: "TAK")
    monkeypatch.setattr(kopia, "app_is_running", lambda: True)
    assert kopia.main(["przywroc", str(path)]) == 1 and len(names()) == 2
    monkeypatch.setattr(kopia, "app_is_running", lambda: False)
    assert kopia.main(["przywroc", str(path)]) == 0 and len(names()) == 1
    assert kopia.main(["przywroc", "/nie/ma"]) == 1 and kopia.main([]) == 2


def test_page(server, second, computer):
    assert "Brak kopii" in server.get("/bezpieczenstwo").text
    assert server.post("/bezpieczenstwo/kopia").headers["location"] == "/bezpieczenstwo?ok=kopia"
    html = server.get("/bezpieczenstwo").text
    assert "Brak kopii" not in html and "Działa, szyfrowane" in html and date.today().isoformat() in html
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    for path in ("/bezpieczenstwo", "/bezpieczenstwo/certyfikat"):
        assert other.get(path).status_code == 403 and computer().get(path).status_code == 303
    assert other.post("/bezpieczenstwo/kopia").status_code == 403
    assert "/bezpieczenstwo" not in other.get("/").text


