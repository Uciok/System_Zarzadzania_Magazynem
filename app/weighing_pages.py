import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from . import auth, db, warehouse, weighings
from .errors import UserError
from .web import go, page

private = APIRouter(dependencies=[Depends(auth.current_user)])
admin = APIRouter(dependencies=[Depends(auth.admin_user)])


def missing(request, user, error):
    return page(request, "message.html", 404, user=user, error=str(error))


def new_view(request, conn, user, direction, status=200, **context):
    context.setdefault("f", {})
    return page(
        request, "weighing_new.html", status, user=user, direction=direction, title=weighings.DIRECTIONS[direction],
        label=weighings.LABELS[direction][0], partners=weighings.partners_for(conn, direction),
        commodities=warehouse.commodities(conn, only_active=True), form_key=secrets.token_hex(16), **context,
    )


def detail_view(request, conn, user, weighing_id, status=200, **context):
    try:
        row = weighings.get(conn, weighing_id)
    except UserError as error:
        return missing(request, user, error)
    return page(
        request, "weighing.html", status, user=user, w=row, title=weighings.DIRECTIONS[row["direction"]],
        labels=weighings.LABELS[row["direction"]], statuses=weighings.STATUSES,
        bins=weighings.bins_for(conn, row) if row["status"] == "otwarte" else [],
        form_key=secrets.token_hex(16), **context,
    )


@private.get("/wazenia", response_class=HTMLResponse)
def list_page(
    request: Request, przed: int | None = None, user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    rows, more = weighings.finished_list(conn, przed)
    return page(
        request, "weighings.html", user=user, open=weighings.open_list(conn) if przed is None else [], rows=rows,
        more=more, older=przed is not None, directions=weighings.DIRECTIONS, statuses=weighings.STATUSES,
    )


@private.get("/wazenia/nowe/{direction}", response_class=HTMLResponse)
def new_page(request: Request, direction: str, user=Depends(auth.current_user), conn=Depends(db.get_db)):
    if direction not in weighings.DIRECTIONS:
        return missing(request, user, "Nie ma takiego rodzaju ważenia.")
    return new_view(request, conn, user, direction)


@private.post("/wazenia/nowe/{direction}", response_class=HTMLResponse)
def start(  # po zapisie wraca na listę, żeby od razu można było zważyć następny pojazd
    request: Request, direction: str, partner_id: str = Form(""), commodity_id: str = Form(""),
    vehicle: str = Form(""), driver: str = Form(""), notes: str = Form(""), first_kg: str = Form(""),
    form_key: str = Form(""), user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    if direction not in weighings.DIRECTIONS:
        return missing(request, user, "Nie ma takiego rodzaju ważenia.")
    data = dict(
        partner_id=partner_id, commodity_id=commodity_id, vehicle=vehicle, driver=driver, notes=notes,
        first_kg=first_kg, form_key=form_key,
    )
    try:
        weighing_id = weighings.start(conn, user["id"], direction, data)
    except UserError as error:
        return new_view(request, conn, user, direction, 400, error=str(error), f=data)
    return go(f"/wazenia?ok=wazenie1&nr={weighing_id}")


@private.get("/wazenia/{weighing_id}", response_class=HTMLResponse)
def detail_page(request: Request, weighing_id: int, user=Depends(auth.current_user), conn=Depends(db.get_db)):
    return detail_view(request, conn, user, weighing_id)


@private.post("/wazenia/{weighing_id}/zamknij", response_class=HTMLResponse)
def finish(
    request: Request, weighing_id: int, second_kg: str = Form(""), bin_id: int = Form(0), form_key: str = Form(""),
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    try:
        weighings.finish(conn, user["id"], weighing_id, second_kg, bin_id, form_key)
    except UserError as error:
        return detail_view(request, conn, user, weighing_id, 400, error=str(error), second_kg=second_kg, bin_id=bin_id)
    return go(f"/wazenia/{weighing_id}?ok=zapisano")


@private.post("/wazenia/{weighing_id}/anuluj", response_class=HTMLResponse)
def cancel(
    request: Request, weighing_id: int, reason: str = Form(""),
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    try:
        weighings.cancel(conn, user["id"], weighing_id, reason)
    except UserError as error:
        return detail_view(request, conn, user, weighing_id, 400, error=str(error))
    return go(f"/wazenia/{weighing_id}?ok=zapisano")


@admin.post("/wazenia/{weighing_id}/wycofaj", response_class=HTMLResponse)
def reverse(
    request: Request, weighing_id: int, reason: str = Form(""), form_key: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        weighings.reverse(conn, user["id"], weighing_id, reason, form_key)
    except UserError as error:
        return detail_view(request, conn, user, weighing_id, 400, error=str(error))
    return go(f"/wazenia/{weighing_id}?ok=zapisano")
