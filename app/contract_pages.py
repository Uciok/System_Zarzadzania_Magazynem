from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from . import auth, contracts, db, warehouse, weighings
from .errors import UserError
from .web import go, page

private = APIRouter(dependencies=[Depends(auth.current_user)])
admin = APIRouter(dependencies=[Depends(auth.admin_user)])


def form_data(
    number: str = Form(""), kind: str = Form(""), partner_id: str = Form(""), commodity_id: str = Form(""),
    quantity: str = Form(""), price: str = Form(""), deadline: str = Form(""), notes: str = Form(""),
) -> dict:
    return dict(
        number=number, kind=kind, partner_id=partner_id, commodity_id=commodity_id, quantity=quantity, price=price,
        deadline=deadline, notes=notes,
    )


def missing(request, user, error):
    return page(request, "message.html", 404, user=user, error=str(error))


def choices(conn, row=None) -> dict:
    partners = conn.execute("SELECT * FROM partners ORDER BY name_key, city_key").fetchall()
    grains = warehouse.commodities(conn)
    return dict(
        partners=[p for p in partners if p["active"] or (row and p["id"] == row["partner_id"])],
        commodities=[c for c in grains if c["active"] or (row and c["id"] == row["commodity_id"])],
        kinds=contracts.KINDS,
    )


def detail_view(request, conn, user, contract_id, status=200, f=None, **context):
    try:
        row = contracts.get(conn, contract_id)
    except UserError as error:
        return missing(request, user, error)
    if f is None:
        f = dict(
            number=row["number"], kind=row["kind"], partner_id=str(row["partner_id"]),
            commodity_id=str(row["commodity_id"]), quantity=str(row["quantity_kg"]),
            price=f"{row['price'] // 100},{row['price'] % 100:02d}", deadline=row["deadline"], notes=row["notes"],
        )
    return page(
        request, "contract.html", status, user=user, k=row, f=f, used=contracts.is_used(conn, contract_id),
        weighings=contracts.weighings_of(conn, contract_id), changes=contracts.changes(conn, contract_id),
        statuses=weighings.STATUSES, today=date.today().isoformat(), **choices(conn, row), **context,
    )


@private.get("/kontrakty", response_class=HTMLResponse)
def list_page(
    request: Request, rodzaj: str = "", wszystkie: bool = False,
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    return page(
        request, "contracts.html", user=user, rows=contracts.listing(conn, rodzaj, not wszystkie), kind=rodzaj,
        all=wszystkie, kinds=contracts.KINDS, today=date.today().isoformat(),
    )


@admin.get("/kontrakty/nowy", response_class=HTMLResponse)
def new_page(request: Request, user=Depends(auth.admin_user), conn=Depends(db.get_db)):
    return page(request, "contract_new.html", user=user, f={}, used=False, **choices(conn))


@admin.post("/kontrakty/nowy", response_class=HTMLResponse)
def add(request: Request, data=Depends(form_data), user=Depends(auth.admin_user), conn=Depends(db.get_db)):
    try:
        contract_id = contracts.add(conn, user["id"], data)
    except UserError as error:
        return page(request, "contract_new.html", 400, user=user, f=data, used=False, error=str(error), **choices(conn))
    return go(f"/kontrakty/{contract_id}?ok=kontrakt_nowy")


@private.get("/kontrakty/{contract_id:int}", response_class=HTMLResponse)
def detail_page(request: Request, contract_id: int, user=Depends(auth.current_user), conn=Depends(db.get_db)):
    return detail_view(request, conn, user, contract_id)


@admin.post("/kontrakty/{contract_id:int}", response_class=HTMLResponse)
def update(
    request: Request, contract_id: int, data=Depends(form_data),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        contracts.update(conn, user["id"], contract_id, data)
    except UserError as error:
        return detail_view(request, conn, user, contract_id, 400, f=data, error=str(error))
    return go(f"/kontrakty/{contract_id}?ok=kontrakt_zmieniony")


@admin.post("/kontrakty/{contract_id:int}/otwarty", response_class=HTMLResponse)
def toggle(
    request: Request, contract_id: int, is_open: bool = Form(...),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        contracts.set_open(conn, user["id"], contract_id, is_open)
    except UserError as error:
        return detail_view(request, conn, user, contract_id, 400, error=str(error))
    return go(f"/kontrakty/{contract_id}?ok=zapisano")
