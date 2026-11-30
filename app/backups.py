"""Kopie bazy: codzienne na tym komputerze oraz szyfrowane hasłem w drugim miejscu (np. na pendrivie)."""
import gzip
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import db
from .errors import UserError

MAGIC = b"MAGAZYN-KOPIA-1\n"
NAME = re.compile(r"magazyn-(\d{4}-\d{2}-\d{2})-\d{6}(?:-\d+)?\.db(?:\.szyfr)?")
MIN_PASSWORD = 12
KEEP_LAST = 30
KEEP_MONTHS = 12
CHECK_EVERY = 600

_lock = threading.RLock()
_problem: dict[str, str] = {}


def folder() -> Path:
    return db.db_path().parent / "kopie"


def _config_path() -> Path:
    return db.db_path().parent / "kopie.json"


def config() -> dict | None:
    """Drugie miejsce i klucz wyprowadzony z hasła. Samo hasło nie jest nigdzie zapisane."""
    try:
        return json.loads(_config_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError:
        raise UserError("Plik ustawień kopii jest uszkodzony. Ustaw kopie od nowa: kopia.py ustaw")


def _write_private(path: Path, content: bytes) -> None:
    """Zapis całości albo wcale, czytelny tylko dla właściciela."""
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


# --- szyfrowanie ---

def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024 * 1024, dklen=32)


def encrypt(content: bytes, key: bytes, salt: bytes) -> bytes:
    header = MAGIC + salt + secrets.token_bytes(12)
    return header + AESGCM(key).encrypt(header[-12:], gzip.compress(content), header)


def decrypt(content: bytes, password: str | None = None, key: bytes | None = None) -> bytes:
    size = len(MAGIC) + 28
    header, body = content[:size], content[size:]
    if not content.startswith(MAGIC) or len(body) < 16:
        raise UserError("To nie jest kopia magazynu.")
    key = key or _derive(password or "", header[len(MAGIC):len(MAGIC) + 16])
    try:
        return gzip.decompress(AESGCM(key).decrypt(header[-12:], body, header))
    except InvalidTag:
        raise UserError("Złe hasło albo uszkodzony plik.")


def configure(target: str, password: str, repeat: str) -> None:
    path = Path(target.strip()).expanduser()
    if not target.strip() or not path.is_dir():
        raise UserError("Nie ma takiego folderu. Najpierw go utwórz albo podłącz dysk.")
    if len(password) < MIN_PASSWORD:
        raise UserError(f"Hasło do kopii musi mieć co najmniej {MIN_PASSWORD} znaków.")
    if password != repeat:
        raise UserError("Hasła nie są takie same.")
    path = path.resolve()
    if path == folder().resolve():
        raise UserError("Wybierz inny folder niż ten z kopiami na tym komputerze.")
    salt = secrets.token_bytes(16)
    _write_private(_config_path(), json.dumps({
        "folder": str(path), "salt": salt.hex(), "key": _derive(password, salt).hex(),
    }).encode())


# --- tworzenie ---

def _check(path: Path) -> None:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        try:
            good = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            good = good and conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'movements'").fetchone()[0]
        except sqlite3.DatabaseError:
            good = False
    if not good:
        raise UserError("Kopia jest uszkodzona.")


def _snapshot(target: Path) -> None:
    """Spójna kopia działającej bazy, bez sesji logowania."""
    with closing(sqlite3.connect(db.db_path().resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as source, \
            closing(sqlite3.connect(target)) as copy:
        source.backup(copy)
        copy.execute("PRAGMA secure_delete = ON")
        copy.execute("DELETE FROM sessions")
        copy.commit()
        copy.execute("PRAGMA journal_mode = DELETE")


def make() -> Path:
    """Kopia na tym komputerze, sprawdzona po zapisie."""
    with _lock:
        if not db.db_path().is_file():
            raise UserError("Nie ma bazy danych.")
        folder().mkdir(mode=0o700, parents=True, exist_ok=True)
        base = f"magazyn-{datetime.now():%Y-%m-%d-%H%M%S}"
        path, n = folder() / f"{base}.db", 1
        while path.exists():
            path, n = folder() / f"{base}-{n}.db", n + 1
        temporary = folder() / f".{path.name}.tmp"
        try:
            temporary.unlink(missing_ok=True)
            os.close(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            _snapshot(temporary)
            _check(temporary)
            os.replace(temporary, path)
        finally:
            for leftover in (temporary, Path(f"{temporary}-journal"), Path(f"{temporary}-wal"), Path(f"{temporary}-shm")):
                leftover.unlink(missing_ok=True)
        _prune(folder())
        return path


def send(path: Path) -> Path:
    """Szyfruje kopię do drugiego miejsca i sprawdza, czy da się ją odczytać."""
    with _lock:
        current = config()
        if current is None:
            raise UserError("Drugie miejsce nie jest ustawione.")
        target = Path(current["folder"])
        if not target.is_dir():
            raise UserError("Drugie miejsce jest niedostępne. Podłącz dysk.")
        key, content = bytes.fromhex(current["key"]), path.read_bytes()
        result = target / f"{path.name}.szyfr"
        _write_private(result, encrypt(content, key, bytes.fromhex(current["salt"])))
        if decrypt(result.read_bytes(), key=key) != content:
            result.unlink(missing_ok=True)
            raise UserError("Kopia w drugim miejscu jest uszkodzona.")
        _prune(target)
        return result


def files(place: Path, suffix: str) -> list[Path]:
    """Kopie od najnowszej."""
    try:
        found = [p for p in place.iterdir() if NAME.fullmatch(p.name) and p.name.endswith(suffix) and p.is_file()]
    except OSError:
        return []
    return sorted(found, key=lambda p: p.name, reverse=True)


def _prune(place: Path) -> None:
    """Zostawia ostatnie kopie i po jednej (najstarszej) z każdego z ostatnich miesięcy."""
    for suffix in (".db", ".szyfr"):
        found = files(place, suffix)
        months = {}
        for path in found:
            months[NAME.fullmatch(path.name)[1][:7]] = path
        keep = set(found[:KEEP_LAST]) | {months[m] for m in sorted(months, reverse=True)[:KEEP_MONTHS]}
        for path in found:
            if path not in keep:
                path.unlink(missing_ok=True)


def _done_today(found: list[Path]) -> bool:
    return bool(found) and NAME.fullmatch(found[0].name)[1] >= date.today().isoformat()


def tick() -> None:
    """Robi to, czego dziś jeszcze nie zrobiono. Problemy widać na stronie Bezpieczeństwo."""
    with _lock:
        try:
            if not _done_today(files(folder(), ".db")):
                make()
            _problem.pop("local", None)
        except (UserError, OSError, sqlite3.Error) as error:
            _problem["local"] = str(error)
        try:
            current = config()
            if current and not _done_today(files(Path(current["folder"]), ".szyfr")):
                latest = files(folder(), ".db")
                if latest:
                    send(latest[0])
            _problem.pop("remote", None)
        except (UserError, OSError) as error:
            _problem["remote"] = str(error)


def now() -> None:
    """Kopia na żądanie, od razu w obu miejscach."""
    with _lock:
        path = make()
        _problem.pop("local", None)
        if config():
            send(path)
            _problem.pop("remote", None)


class Watcher(threading.Thread):
    """Sprawdza co 10 minut, czy dzisiejsze kopie już są."""

    def __init__(self):
        super().__init__(name="kopie", daemon=True)
        self._stop_event = threading.Event()

    def run(self):
        while not self._stop_event.is_set():
            try:
                tick()
            except Exception as error:  # wątek ma działać dalej
                _problem["local"] = f"Nieoczekiwany błąd kopii: {type(error).__name__}"
            self._stop_event.wait(CHECK_EVERY)

    def stop(self):
        self._stop_event.set()


def status() -> dict:
    try:
        current = config()
    except UserError as error:
        return {"local": files(folder(), ".db"), "remote": [], "target": None, "problems": [str(error)]}
    target = Path(current["folder"]) if current else None
    problems = list(_problem.values())
    if target and not target.is_dir():
        problems.append("Drugie miejsce jest niedostępne. Podłącz dysk.")
    return {
        "local": files(folder(), ".db"), "remote": files(target, ".szyfr") if target else [],
        "target": target, "problems": list(dict.fromkeys(problems)),
    }


def taken_at(path: Path) -> int:
    return int(path.stat().st_mtime)


# --- odtwarzanie ---

def read(path: Path, password: str | None = None) -> bytes:
    content = path.read_bytes()
    return decrypt(content, password) if content.startswith(MAGIC) else content


def unpack(path: Path, target: Path, password: str | None = None) -> None:
    if target.exists():
        raise UserError("Taki plik już istnieje. Podaj inną nazwę.")
    content = read(path, password)
    _write_private(target, content)
    try:
        _check(target)
    except UserError:
        target.unlink(missing_ok=True)
        raise


def _set_aside() -> Path | None:
    """Zachowuje dotychczasową bazę. Uszkodzoną odkłada w całości, bez zmian."""
    if not db.db_path().is_file() or not db.db_path().stat().st_size:
        return None
    try:
        return make()
    except sqlite3.OperationalError:
        raise
    except (sqlite3.DatabaseError, UserError):
        target = folder() / f"uszkodzona-{datetime.now():%Y-%m-%d-%H%M%S}"
        target.mkdir(mode=0o700)
        for end in ("", "-wal", "-shm"):
            part = Path(f"{db.db_path()}{end}")
            if part.exists():
                os.replace(part, target / part.name)
        return target


def restore(path: Path, password: str | None = None) -> Path | None:
    """Zastępuje bazę kopią. Dotychczasowa baza najpierw trafia do kopii."""
    with _lock:
        content = read(path, password)
        db.db_path().parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = db.db_path().with_name(f".odtwarzanie-{secrets.token_hex(4)}.db")
        try:
            _write_private(temporary, content)
            _check(temporary)
            previous = _set_aside()
            db.db_path().touch(mode=0o600, exist_ok=True)
            with closing(sqlite3.connect(temporary)) as source, closing(sqlite3.connect(db.db_path(), timeout=5)) as current:
                current.execute("PRAGMA locking_mode = EXCLUSIVE")
                current.execute("BEGIN EXCLUSIVE")
                current.execute("ROLLBACK")
                source.backup(current)
            _check(db.db_path())
            db.init()
            return previous
        except sqlite3.OperationalError:
            raise UserError("Baza jest używana. Wyłącz aplikację i spróbuj ponownie.")
        finally:
            temporary.unlink(missing_ok=True)
