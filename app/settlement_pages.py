import secrets
from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from . import auth, db, settlements
from .errors import UserError
from .web import go, page

admin = APIRouter(dependencies=[Depends(auth.admin_user)])


def missing(request, user, error):
    return page(request, "message.html", 404, user=user, error=str(error))


def money_text(grosze: int) -> str:
    return f"{grosze // 100},{grosze % 100:02d}"


def new_view(request, conn, user, weighing_id, status=200, f=None, **context):
    try:
        row = settlements.get_pending(conn, weighing_id)
    except UserError as error:
        return missing(request, user, context.get("error") or error)
    if f is None:
        f = dict(price="", fumigation=money_text(row["fee"]), deduction="", notes="")
    value = settlements.grain_value(row["net_kg"], row["contract_price"]) if row["contract_price"] and row["net_kg"] else None
    return page(
        request, "settlement_new.html", status, user=user, w=row, f=f, kinds=settlements.KINDS, value=value,
        form_key=secrets.token_hex(16), **context,
    )


def detail_view(request, conn, user, settlement_id, status=200, f=None, **context):
    try:
        row = settlements.get(conn, settlement_id)
    except UserError as error:
        return missing(request, user, error)
    f = f or dict(amount=money_text(row["left"]), paid_on=date.today().isoformat(), notes="")
    return page(
        request, "settlement.html", status, user=user, r=row, f=f, payments=settlements.payments(conn, settlement_id),
        kinds=settlements.KINDS, today=date.today().isoformat(), form_key=secrets.token_hex(16), **context,
    )


@admin.get("/rozliczenia", response_class=HTMLResponse)
def list_page(request: Request, wszystkie: bool = False, user=Depends(auth.admin_user), conn=Depends(db.get_db)):
    return page(
        request, "settlements.html", user=user, pending=settlements.pending(conn), kinds=settlements.KINDS,
        rows=settlements.listing(conn, wszystkie), balance=settlements.balance(conn), all=wszystkie,
    )


@admin.get("/rozliczenia/nowe/{weighing_id}", response_class=HTMLResponse)
def new_page(request: Request, weighing_id: int, user=Depends(auth.admin_user), conn=Depends(db.get_db)):
    return new_view(request, conn, user, weighing_id)


@admin.post("/rozliczenia/nowe/{weighing_id}", response_class=HTMLResponse)
def create(
    request: Request, weighing_id: int, price: str = Form(""), contract_price: str = Form(""),
    fumigation: str = Form(""), deduction: str = Form(""), notes: str = Form(""), form_key: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    data = dict(
        price=price, contract_price=contract_price, fumigation=fumigation, deduction=deduction, notes=notes,
        form_key=form_key,
    )
    try:
        settlement_id = settlements.create(conn, user["id"], weighing_id, data)
    except UserError as error:
        return new_view(request, conn, user, weighing_id, 400, f=data, error=str(error))
    return go(f"/rozliczenia/{settlement_id}?ok=rozliczenie")


@admin.get("/rozliczenia/{settlement_id:int}", response_class=HTMLResponse)
def detail_page(request: Request, settlement_id: int, user=Depends(auth.admin_user), conn=Depends(db.get_db)):
    return detail_view(request, conn, user, settlement_id)


@admin.post("/rozliczenia/{settlement_id:int}/platnosc", response_class=HTMLResponse)
def pay(
    request: Request, settlement_id: int, amount: str = Form(""), paid_on: str = Form(""), notes: str = Form(""),
    form_key: str = Form(""), user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        settlements.pay(conn, user["id"], settlement_id, amount, paid_on, notes, form_key)
    except UserError as error:
        form = dict(amount=amount, paid_on=paid_on, notes=notes)
        return detail_view(request, conn, user, settlement_id, 400, f=form, error=str(error))
    return go(f"/rozliczenia/{settlement_id}?ok=platnosc")


@admin.post("/rozliczenia/{settlement_id:int}/anuluj", response_class=HTMLResponse)
def cancel(
    request: Request, settlement_id: int, reason: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        settlements.cancel(conn, user["id"], settlement_id, reason)
    except UserError as error:
        return detail_view(request, conn, user, settlement_id, 400, error=str(error))
    return go(f"/rozliczenia/{settlement_id}?ok=rozliczenie_anulowane")


@admin.post("/rozliczenia/{settlement_id:int}/platnosc/{payment_id:int}/anuluj", response_class=HTMLResponse)
def cancel_payment(
    request: Request, settlement_id: int, payment_id: int, reason: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        settlement_id = settlements.cancel_payment(conn, user["id"], payment_id, reason)
    except UserError as error:
        return detail_view(request, conn, user, settlement_id, 400, error=str(error))
    return go(f"/rozliczenia/{settlement_id}?ok=platnosc_anulowana")
