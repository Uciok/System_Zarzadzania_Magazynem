import secrets
import time

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from . import auth, contracts, db, documents, intake, settlements, warehouse, weighings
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
        contracts=contracts.for_weighing(conn, direction),
        commodities=warehouse.commodities(conn, only_active=True), form_key=secrets.token_hex(16), **context,
    )


def detail_view(request, conn, user, weighing_id, status=200, **context):
    try:
        row = weighings.get(conn, weighing_id)
    except UserError as error:
        return missing(request, user, error)
    gassing = intake.fumigation(conn, weighing_id)
    in_gassing = row["status"] == "otwarte" and row["stage"] == "gazowanie"
    return page(
        request, "weighing.html", status, user=user, w=row, title=weighings.DIRECTIONS[row["direction"]],
        labels=weighings.LABELS[row["direction"]], statuses=weighings.STATUSES,
        bins=weighings.bins_for(conn, row) if row["status"] == "otwarte" else [],
        documents=documents.for_weighing(conn, row), document_types=documents.TYPES,
        settlement=settlements.for_weighing(conn, row) if user["is_admin"] else None,
        contract=contracts.get(conn, row["contract_id"]) if row["contract_id"] else None,
        contracts=contracts.for_weighing(conn, row["direction"], row) if row["status"] == "otwarte" else [],
        exams=intake.exams(conn, weighing_id), results=intake.RESULTS, gassing=gassing, now=int(time.time()),
        limit=conn.execute("SELECT max_moisture FROM commodities WHERE id = ?", (row["commodity_id"],)).fetchone()[0],
        people=conn.execute("SELECT id, name FROM users WHERE active = 1 ORDER BY name").fetchall() if in_gassing else [],
        form_key=secrets.token_hex(16), **context,
    )


@private.get("/wazenia", response_class=HTMLResponse)
def list_page(
    request: Request, przed: int | None = None, user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    rows, more = weighings.finished_list(conn, przed)
    return page(
        request, "weighings.html", user=user, open=weighings.open_list(conn) if przed is None else [], rows=rows,
        gassing=intake.gassing_list(conn), now=int(time.time()),
        more=more, older=przed is not None, directions=weighings.DIRECTIONS, statuses=weighings.STATUSES,
    )


@private.get("/wazenia/nowe/{direction}", response_class=HTMLResponse)
def new_page(request: Request, direction: str, user=Depends(auth.current_user), conn=Depends(db.get_db)):
    if direction not in weighings.DIRECTIONS:
        return missing(request, user, "Nie ma takiego rodzaju ważenia.")
    return new_view(request, conn, user, direction)


@private.post("/wazenia/nowe/{direction}", response_class=HTMLResponse)
def start(  # wydanie wraca na listę, a przyjęcie przechodzi do badania
    request: Request, direction: str, partner_id: str = Form(""), commodity_id: str = Form(""),
    vehicle: str = Form(""), driver: str = Form(""), notes: str = Form(""), first_kg: str = Form(""),
    contract_id: str = Form(""), form_key: str = Form(""), user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    if direction not in weighings.DIRECTIONS:
        return missing(request, user, "Nie ma takiego rodzaju ważenia.")
    data = dict(
        partner_id=partner_id, commodity_id=commodity_id, vehicle=vehicle, driver=driver, notes=notes,
        first_kg=first_kg, form_key=form_key, contract_id=contract_id,
    )
    try:
        weighing_id = weighings.start(conn, user["id"], direction, data)
    except UserError as error:
        return new_view(request, conn, user, direction, 400, error=str(error), f=data)
    if direction == "przyjecie":
        return go(f"/wazenia/{weighing_id}?ok=badanie&nr={weighing_id}")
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
    return go(f"/wazenia/{weighing_id}?ok=zamkniete")


@private.post("/wazenia/{weighing_id}/kontrakt", response_class=HTMLResponse)
def set_contract(
    request: Request, weighing_id: int, contract_id: str = Form(""),
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    try:
        weighings.set_contract(conn, weighing_id, contract_id)
    except UserError as error:
        return detail_view(request, conn, user, weighing_id, 400, error=str(error))
    return go(f"/wazenia/{weighing_id}?ok=kontrakt")


@private.post("/wazenia/{weighing_id}/anuluj", response_class=HTMLResponse)
def cancel(
    request: Request, weighing_id: int, reason: str = Form(""),
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    try:
        weighings.cancel(conn, user["id"], weighing_id, reason)
    except UserError as error:
        return detail_view(request, conn, user, weighing_id, 400, error=str(error))
    return go(f"/wazenia/{weighing_id}?ok=anulowane")


@admin.post("/wazenia/{weighing_id}/wycofaj", response_class=HTMLResponse)
def reverse(
    request: Request, weighing_id: int, reason: str = Form(""), form_key: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        weighings.reverse(conn, user["id"], weighing_id, reason, form_key)
    except UserError as error:
        return detail_view(request, conn, user, weighing_id, 400, error=str(error))
    return go(f"/wazenia/{weighing_id}?ok=wycofane")


# --- badanie i gazowanie ---

def step(request, conn, user, weighing_id, action, form, location):
    """Wykonuje akcję na przyjęciu, a przy błędzie pokazuje formularz z wpisanymi danymi."""
    try:
        result = action()
    except UserError as error:
        return detail_view(request, conn, user, weighing_id, 400, error=str(error), f=form)
    return go(location(result) if callable(location) else location)


@private.post("/wazenia/{weighing_id}/badanie", response_class=HTMLResponse)
def examine(
    request: Request, weighing_id: int, moisture: str = Form(""), dirty: str = Form(""), pests: str = Form(""),
    notes: str = Form(""), user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    def after(result):
        return {"ok": "/wazenia?ok=dobre"}.get(result, f"/wazenia/{weighing_id}?ok={result}")

    return step(
        request, conn, user, weighing_id,
        lambda: intake.examine(conn, user["id"], weighing_id, moisture, dirty, pests, notes),
        dict(moisture=moisture, dirty=dirty, pests=pests, notes=notes), after,
    )


@private.post("/wazenia/{weighing_id}/gazowanie", response_class=HTMLResponse)
def start_fumigation(
    request: Request, weighing_id: int, planned_end: str = Form(""), responsible_id: str = Form(""),
    notes: str = Form(""), user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    return step(
        request, conn, user, weighing_id,
        lambda: intake.start_fumigation(conn, user["id"], weighing_id, planned_end, responsible_id, notes),
        dict(planned_end=planned_end, responsible_id=responsible_id, notes=notes), "/wazenia?ok=gazowanie_start",
    )


@admin.post("/wazenia/{weighing_id}/odpowiedzialny", response_class=HTMLResponse)
def change_responsible(
    request: Request, weighing_id: int, responsible_id: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    return step(
        request, conn, user, weighing_id, lambda: intake.change_responsible(conn, weighing_id, responsible_id),
        {}, f"/wazenia/{weighing_id}?ok=odpowiada",
    )


@private.post("/wazenia/{weighing_id}/koniec-gazowania", response_class=HTMLResponse)
def confirm_fumigation(
    request: Request, weighing_id: int, ended: bool = Form(False), aired: bool = Form(False), fee: str = Form(""),
    note: str = Form(""), user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    return step(
        request, conn, user, weighing_id,
        lambda: intake.confirm_fumigation(conn, user["id"], weighing_id, ended, aired, fee, note),
        dict(fee=fee, note=note), f"/wazenia/{weighing_id}?ok=gazowanie_koniec",
    )


@private.post("/wazenia/{weighing_id}/ponownie", response_class=HTMLResponse)
def reweigh(
    request: Request, weighing_id: int, first_kg: str = Form(""),
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    return step(
        request, conn, user, weighing_id, lambda: intake.reweigh(conn, user["id"], weighing_id, first_kg),
        dict(first_kg=first_kg), f"/wazenia/{weighing_id}?ok=badanie",
    )


@private.post("/wazenia/{weighing_id}/zwrot", response_class=HTMLResponse)
def give_back(
    request: Request, weighing_id: int, reason: str = Form(""),
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    return step(
        request, conn, user, weighing_id, lambda: intake.give_back(conn, user["id"], weighing_id, reason),
        {}, f"/wazenia/{weighing_id}?ok=zwrot",
    )
