import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from . import auth, db, stock, warehouse
from .errors import UserError
from .web import go, page

private = APIRouter(dependencies=[Depends(auth.current_user)])
admin = APIRouter(dependencies=[Depends(auth.admin_user)])


def _form(request, conn, user, template, bin_id, status=200, **context):
    try:
        row = warehouse.get_bin(conn, bin_id)
    except UserError as error:
        return page(request, "message.html", 404, user=user, error=str(error))
    return page(
        request, template, status, user=user, bin=row, targets=stock.targets(conn, row),
        form_key=secrets.token_hex(16), **context,
    )


@private.get("/ruchy", response_class=HTMLResponse)
def history_page(
    request: Request, pole: int | None = None, przed: int | None = None,
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    try:
        row = warehouse.get_bin(conn, pole) if pole is not None else None
    except UserError as error:
        return page(request, "message.html", 404, user=user, error=str(error))
    rows, more = stock.history(conn, pole, przed)
    return page(request, "history.html", user=user, rows=rows, more=more, bin=row, kinds=stock.KINDS)


@private.get("/pola/{bin_id}/przesuniecie", response_class=HTMLResponse)
def transfer_page(request: Request, bin_id: int, user=Depends(auth.current_user), conn=Depends(db.get_db)):
    return _form(request, conn, user, "transfer.html", bin_id)


@private.post("/pola/{bin_id}/przesuniecie", response_class=HTMLResponse)
def transfer(
    request: Request, bin_id: int, to_id: int = Form(0), kg: str = Form(""), reason: str = Form(""),
    form_key: str = Form(""), user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    try:
        stock.transfer(conn, user["id"], bin_id, to_id, kg, reason, form_key)
    except UserError as error:
        return _form(request, conn, user, "transfer.html", bin_id, 400, error=str(error), to_id=to_id, kg=kg, reason=reason)
    return go("/?ok=przesuniecie")


@admin.get("/pola/{bin_id}/korekta", response_class=HTMLResponse)
def correction_page(request: Request, bin_id: int, user=Depends(auth.admin_user), conn=Depends(db.get_db)):
    return _form(request, conn, user, "correction.html", bin_id)


@admin.post("/pola/{bin_id}/korekta", response_class=HTMLResponse)
def correction(
    request: Request, bin_id: int, actual: str = Form(""), seen: str = Form(""), reason: str = Form(""),
    form_key: str = Form(""), user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        stock.correct(conn, user["id"], bin_id, actual, seen, reason, form_key)
    except UserError as error:
        return _form(request, conn, user, "correction.html", bin_id, 400, error=str(error), actual=actual, reason=reason)
    return go("/?ok=korekta")
