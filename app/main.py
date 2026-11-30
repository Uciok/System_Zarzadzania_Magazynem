from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, Form, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from . import assistant_pages, auth, contract_pages, db, document_pages, partner_pages, security_pages, settlement_pages, stock_pages, warehouse_pages, weighing_pages
from .errors import UserError
from .web import go, page

BASE = Path(__file__).parent


@asynccontextmanager
async def lifespan(_):
    db.init()
    yield


app = FastAPI(title="Magazyn zbożowy", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

public = APIRouter()
private = APIRouter(dependencies=[Depends(auth.current_user)])
admin = APIRouter(dependencies=[Depends(auth.admin_user)])

# przeglądarka uruchamia tylko skrypty tej aplikacji; style w atrybutach są potrzebne do pasków
POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none';"
    " form-action 'self'; frame-ancestors 'none'"
)


def with_session(request: Request, response, token: str):
    # Bez szyfrowania aplikacja działa tylko na komputerze-serwerze (start.py).
    response.set_cookie(
        auth.cookie_name(request), token, max_age=auth.SESSION_SECONDS, httponly=True, samesite="strict", path="/",
        secure=request.url.scheme == "https",
    )
    return response


@app.middleware("http")
async def protect(request: Request, call_next):
    """Odrzuca formularze wysłane z obcych stron i wyłącza pamięć podręczną stron."""
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin")
        foreign = origin is not None and urlsplit(origin).netloc != request.headers.get("host")
        if foreign or request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
            return PlainTextResponse("Żądanie z obcej strony zostało odrzucone.", status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-cache" if request.url.path.startswith("/static/") else "no-store"
    response.headers["Content-Security-Policy"] = POLICY
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    # nie "no-referrer": wtedy przeglądarka wysyła formularze z Origin: null
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@app.exception_handler(auth.LoginRequired)
def login_required(request, exc):
    return go("/logowanie")


@app.exception_handler(auth.AdminRequired)
def admin_required(request, exc):
    return page(request, "message.html", 403, heading="Brak dostępu", error="Ta strona jest tylko dla administratora.")


@app.exception_handler(OverflowError)
def number_too_big(request, exc):
    """Numer w adresie większy, niż mieści baza, więc na pewno nie istnieje."""
    return page(request, "message.html", 404, error="Nie ma takiej strony.")


@app.exception_handler(HTTPException)
def http_error(request, exc):
    text = "Nie ma takiej strony." if exc.status_code == 404 else "Tej czynności nie można tu wykonać."
    return page(request, "message.html", exc.status_code, error=text)


@app.exception_handler(RequestValidationError)
def wrong_data(request, exc):
    return page(
        request, "message.html", 422, heading="Nieprawidłowe dane",
        error="Formularz albo adres zawiera nieprawidłowe dane. Wróć i spróbuj ponownie.",
    )


# --- logowanie i pierwsze konto ---

def on_server_computer(request: Request) -> bool:
    """Pierwsze konto można założyć tylko na samym komputerze-serwerze."""
    return (
        request.client is not None
        and request.client.host in ("127.0.0.1", "::1")
        and request.url.hostname in ("localhost", "127.0.0.1", "::1")
    )


@public.get("/logowanie", response_class=HTMLResponse)
def login_page(request: Request, conn=Depends(db.get_db)):
    if not auth.any_users(conn):
        return go("/pierwsze-konto")
    if auth.find_user(conn, request):
        return go("/")
    return page(request, "login.html")


@public.post("/logowanie", response_class=HTMLResponse)
def login(request: Request, login: str = Form(""), password: str = Form(""), conn=Depends(db.get_db)):
    try:
        token = auth.log_in(conn, login, password, request.client.host if request.client else "")
    except UserError as error:
        return page(request, "login.html", 400, error=str(error), login=login)
    return with_session(request, go("/"), token)


@public.post("/wyloguj")
def logout(request: Request, conn=Depends(db.get_db)):
    if token := request.cookies.get(auth.cookie_name(request)):
        auth.end_session(conn, token)
    response = go("/logowanie")
    response.delete_cookie(auth.cookie_name(request), path="/", secure=request.url.scheme == "https", httponly=True, samesite="strict")
    return response


@public.get("/pierwsze-konto", response_class=HTMLResponse)
def first_account_page(request: Request, conn=Depends(db.get_db)):
    if auth.any_users(conn):
        return go("/logowanie")
    return page(request, "first.html", allowed=on_server_computer(request))


@public.post("/pierwsze-konto", response_class=HTMLResponse)
def first_account(
    request: Request, login: str = Form(""), name: str = Form(""),
    password: str = Form(""), repeat: str = Form(""), conn=Depends(db.get_db),
):
    if not on_server_computer(request):
        return page(request, "first.html", 403, allowed=False)
    try:
        auth.create_user(conn, login, name, password, repeat, is_admin=True, only_first=True)
    except UserError as error:
        return page(request, "first.html", 400, allowed=True, error=str(error), login=login, name=name)
    user = conn.execute("SELECT id FROM users WHERE login_key = ?", (auth.login_key(login),)).fetchone()
    return with_session(request, go("/"), auth.start_session(conn, user["id"]))


# --- strony po zalogowaniu ---

@private.get("/haslo", response_class=HTMLResponse)
def password_page(request: Request, user=Depends(auth.current_user)):
    return page(request, "password.html", user=user)


@private.post("/haslo", response_class=HTMLResponse)
def change_password(
    request: Request, old: str = Form(""), password: str = Form(""), repeat: str = Form(""),
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    stored = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()[0]
    try:
        if not auth.verify_password(old[: auth.MAX_PASSWORD + 1], stored):
            raise UserError("Obecne hasło jest nieprawidłowe.")
        auth.set_password(conn, user["id"], password, repeat)
    except UserError as error:
        return page(request, "password.html", 400, user=user, error=str(error))
    return with_session(request, go("/?ok=haslo"), auth.start_session(conn, user["id"]))


# --- konta (administrator) ---

def users_view(request, conn, user, status=200, **context):
    users = conn.execute("SELECT id, login, name, is_admin, active FROM users ORDER BY active DESC, login_key").fetchall()
    return page(request, "users.html", status, user=user, users=users, **context)


@admin.get("/konta", response_class=HTMLResponse)
def users_page(request: Request, user=Depends(auth.admin_user), conn=Depends(db.get_db)):
    return users_view(request, conn, user)


@admin.post("/konta", response_class=HTMLResponse)
def add_user(
    request: Request, login: str = Form(""), name: str = Form(""), password: str = Form(""),
    repeat: str = Form(""), is_admin: bool = Form(False),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        auth.create_user(conn, login, name, password, repeat, is_admin)
    except UserError as error:
        return users_view(request, conn, user, 400, error=str(error), login=login, name=name)
    return go("/konta?ok=dodano")


@admin.post("/konta/{user_id}/aktywne", response_class=HTMLResponse)
def toggle_user(
    request: Request, user_id: int, active: bool = Form(...),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        auth.set_active(conn, user_id, active)
    except UserError as error:
        return users_view(request, conn, user, 400, error=str(error))
    return go("/konta?ok=" + ("wlaczono" if active else "wylaczono"))


@admin.post("/konta/{user_id}/haslo", response_class=HTMLResponse)
def reset_password(
    request: Request, user_id: int, password: str = Form(""), repeat: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    if user_id == user["id"]:
        return go("/haslo")
    try:
        auth.set_password(conn, user_id, password, repeat)
    except UserError as error:
        return users_view(request, conn, user, 400, error=str(error))
    return go("/konta?ok=haslo")


for router in (
    public, private, admin, warehouse_pages.private, warehouse_pages.admin, stock_pages.private, stock_pages.admin,
    partner_pages.private, partner_pages.admin, weighing_pages.private, weighing_pages.admin,
    contract_pages.private, contract_pages.admin, settlement_pages.admin,
    document_pages.private, document_pages.admin, assistant_pages.private,
    security_pages.admin,
):
    app.include_router(router)
