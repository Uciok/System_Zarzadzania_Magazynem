from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from . import auth, db, stock, warehouse, weighings
from .errors import UserError
from .web import go, page

private = APIRouter(dependencies=[Depends(auth.current_user)])
admin = APIRouter(dependencies=[Depends(auth.admin_user)])


def _optional_id(value: str) -> int | None:
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        raise UserError("Nie ma takiego gatunku.")


def warehouse_view(request, conn, user, status=200, **context):
    return page(
        request, "warehouse.html", status, user=user, sections=warehouse.sections(conn), totals=stock.totals(conn),
        commodities=warehouse.commodities(conn, only_active=True), open=weighings.open_list(conn), **context,
    )


def commodities_view(request, conn, user, status=200, **context):
    return page(request, "commodities.html", status, user=user, commodities=warehouse.commodities(conn), **context)


@private.get("/", response_class=HTMLResponse)
def warehouse_page(request: Request, user=Depends(auth.current_user), conn=Depends(db.get_db)):
    return warehouse_view(request, conn, user)


@private.get("/gatunki", response_class=HTMLResponse)
def commodities_page(request: Request, user=Depends(auth.current_user), conn=Depends(db.get_db)):
    return commodities_view(request, conn, user)


@admin.post("/gatunki", response_class=HTMLResponse)
def add_commodity(
    request: Request, name: str = Form(""), max_moisture: str = Form("14"),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        warehouse.save_commodity(conn, name, max_moisture)
    except UserError as error:
        return commodities_view(request, conn, user, 400, error=str(error), new_name=name, new_limit=max_moisture)
    return go("/gatunki?ok=gatunek")


@admin.post("/gatunki/{commodity_id}", response_class=HTMLResponse)
def update_commodity(
    request: Request, commodity_id: int, name: str = Form(""), max_moisture: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        warehouse.save_commodity(conn, name, max_moisture, commodity_id)
    except UserError as error:
        return commodities_view(request, conn, user, 400, error=str(error))
    return go("/gatunki?ok=zapisano")


@admin.post("/gatunki/{commodity_id}/aktywny", response_class=HTMLResponse)
def toggle_commodity(
    request: Request, commodity_id: int, active: bool = Form(...),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        warehouse.set_commodity_active(conn, commodity_id, active)
    except UserError as error:
        return commodities_view(request, conn, user, 400, error=str(error))
    return go("/gatunki?ok=zapisano")


@admin.post("/sekcje/{section_id}/pola", response_class=HTMLResponse)
def add_bin(
    request: Request, section_id: int, name: str = Form(""), commodity_id: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        warehouse.add_bin(conn, section_id, name, _optional_id(commodity_id))
    except UserError as error:
        return warehouse_view(request, conn, user, 400, error=str(error))
    return go("/?ok=pole")


@admin.post("/pola/{bin_id}", response_class=HTMLResponse)
def update_bin(
    request: Request, bin_id: int, name: str = Form(""), commodity_id: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        warehouse.update_bin(conn, bin_id, name, _optional_id(commodity_id))
    except UserError as error:
        return warehouse_view(request, conn, user, 400, error=str(error))
    return go("/?ok=zapisano")


@admin.post("/pola/{bin_id}/aktywne", response_class=HTMLResponse)
def toggle_bin(
    request: Request, bin_id: int, active: bool = Form(...),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        warehouse.set_bin_active(conn, bin_id, active)
    except UserError as error:
        return warehouse_view(request, conn, user, 400, error=str(error))
    return go("/?ok=zapisano")
