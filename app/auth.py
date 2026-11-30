"""Konta, hasła i sesje."""
import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
import unicodedata

from fastapi import Depends, Request

from .db import get_db, transaction
from .errors import UserError

COOKIE = "magazyn_sesja"
SECURE_COOKIE = "__Host-magazyn"  # przy HTTPS przeglądarka nie wyśle go bez szyfrowania
SESSION_SECONDS = 12 * 3600  # najdłuższy czas od zalogowania (ciasteczko)
IDLE_SECONDS = 3600  # wylogowanie po godzinie bezczynności
MIN_PASSWORD = 8
MAX_PASSWORD = 200
MAX_FAILURES = 5
LOCK_SECONDS = 5 * 60


class LoginRequired(Exception):
    pass


class AdminRequired(Exception):
    pass


# --- hasła ---

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_scrypt(password, salt).hex()}"


def verify_password(password: str, stored: str) -> bool:
    salt, digest = stored.split(":")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)), bytes.fromhex(digest))


def _scrypt(password: str, salt: bytes) -> bytes:
    text = unicodedata.normalize("NFKC", password).encode()
    return hashlib.scrypt(text, salt=salt, n=2**14, r=8, p=1)


# Porównanie dla nieistniejącego loginu, żeby czas odpowiedzi nie zdradzał kont.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def check_new_password(password: str, repeat: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise UserError(f"Hasło musi mieć co najmniej {MIN_PASSWORD} znaków.")
    if len(password) > MAX_PASSWORD:
        raise UserError("Hasło jest za długie.")
    if password != repeat:
        raise UserError("Hasła nie są takie same.")


# --- konta ---

def login_key(login: str) -> str:
    # casefold, bo NOCASE w SQLite nie obejmuje polskich liter
    return unicodedata.normalize("NFKC", login).strip().casefold()


def any_users(conn) -> bool:
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def create_user(conn, login, name, password, repeat, is_admin=False, only_first=False) -> None:
    login, name = login.strip(), name.strip()
    if not login or not name:
        raise UserError("Podaj login oraz imię i nazwisko.")
    if len(login) > 50 or len(name) > 100:
        raise UserError("Login albo nazwisko jest za długie.")
    check_new_password(password, repeat)
    password_hash = hash_password(password)
    try:
        with transaction(conn):
            if only_first and any_users(conn):
                raise UserError("Pierwsze konto już istnieje.")
            conn.execute(
                "INSERT INTO users (login, login_key, name, password_hash, is_admin, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (login, login_key(login), name, password_hash, int(is_admin), int(time.time())),
            )
    except sqlite3.IntegrityError:
        raise UserError("Taki login już istnieje.")


def set_active(conn, user_id: int, active: bool) -> None:
    with transaction(conn):
        user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if user is None:
            raise UserError("Nie ma takiego konta.")
        if not active and user["is_admin"]:
            others = conn.execute(
                "SELECT COUNT(*) FROM users WHERE is_admin = 1 AND active = 1 AND id <> ?", (user_id,)
            ).fetchone()[0]
            if not others:
                raise UserError("Nie można wyłączyć ostatniego administratora.")
        conn.execute("UPDATE users SET active = ? WHERE id = ?", (int(active), user_id))
        if not active:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def set_password(conn, user_id: int, password: str, repeat: str) -> None:
    """Zmienia hasło i wylogowuje użytkownika na wszystkich komputerach."""
    check_new_password(password, repeat)
    password_hash = hash_password(password)
    with transaction(conn):
        done = conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))
        if not done.rowcount:
            raise UserError("Nie ma takiego konta.")
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


# --- logowanie ---

_failures: dict[tuple[str, str], list[float]] = {}
_lock = threading.Lock()


def _register_attempt(key) -> None:
    """Liczy próbę z góry, żeby równoległe żądania nie omijały limitu."""
    now = time.monotonic()
    with _lock:
        for k in [k for k, v in _failures.items() if now - v[-1] > LOCK_SECONDS]:
            del _failures[k]
        recent = [t for t in _failures.get(key, []) if now - t < LOCK_SECONDS]
        if len(recent) >= MAX_FAILURES:
            raise UserError("Za dużo nieudanych prób. Spróbuj ponownie za 5 minut.")
        _failures[key] = recent + [now]


def log_in(conn, login: str, password: str, client: str) -> str:
    """Zwraca token sesji albo zgłasza UserError."""
    key = (login_key(login)[:100], client)
    _register_attempt(key)
    user = conn.execute("SELECT * FROM users WHERE login_key = ?", (login_key(login),)).fetchone()
    ok = verify_password(password[:MAX_PASSWORD + 1], user["password_hash"] if user else _DUMMY_HASH)
    if not (ok and user and user["active"]):
        raise UserError("Nieprawidłowy login lub hasło.")
    with _lock:
        _failures.pop(key, None)
    return start_session(conn, user["id"])


def start_session(conn, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with transaction(conn):
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        conn.execute("INSERT INTO sessions VALUES (?, ?, ?)", (_token_hash(token), user_id, now + IDLE_SECONDS))
    return token


def end_session(conn, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def cookie_name(request: Request) -> str:
    return SECURE_COOKIE if request.url.scheme == "https" else COOKIE


def find_user(conn, request: Request):
    token = request.cookies.get(cookie_name(request))
    if not token:
        return None
    now = int(time.time())
    row = conn.execute(
        "SELECT u.id, u.login, u.name, u.is_admin, s.expires_at FROM sessions s JOIN users u ON u.id = s.user_id"
        " WHERE s.token_hash = ? AND s.expires_at > ? AND u.active = 1",
        (_token_hash(token), now),
    ).fetchone()
    # przedłużamy najwyżej raz na minutę, żeby nie zapisywać przy każdym kliknięciu
    if row and row["expires_at"] < now + IDLE_SECONDS - 60:
        try:
            conn.execute("UPDATE sessions SET expires_at = ? WHERE token_hash = ?", (now + IDLE_SECONDS, _token_hash(token)))
        except sqlite3.OperationalError:
            pass  # baza chwilowo zajęta, sesja przedłuży się przy następnym kliknięciu
    return row


def current_user(request: Request, conn=Depends(get_db)):
    user = find_user(conn, request)
    if user is None:
        raise LoginRequired
    return user


def admin_user(user=Depends(current_user)):
    if not user["is_admin"]:
        raise AdminRequired
    return user
