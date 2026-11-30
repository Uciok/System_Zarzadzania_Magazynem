from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from . import auth, db, partners
from .errors import UserError
from .web import go, page

private = APIRouter(dependencies=[Depends(auth.current_user)])
admin = APIRouter(dependencies=[Depends(auth.admin_user)])


def form_data(
    name: str = Form(""), nip: str = Form(""), street: str = Form(""), postal_code: str = Form(""),
    city: str = Form(""), phone: str = Form(""), email: str = Form(""), notes: str = Form(""),
    role: str = Form(""),
) -> dict:
    return dict(
        name=name, nip=nip, street=street, postal_code=postal_code, city=city, phone=phone, email=email,
        notes=notes, role=role,
    )


def missing(request, user, error):
    return page(request, "message.html", 404, user=user, error=str(error))


@private.get("/kontrahenci", response_class=HTMLResponse)
def list_page(
    request: Request, szukaj: str = "", rola: str = "", user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    rows = partners.search(conn, szukaj, rola)
    return page(request, "partners.html", user=user, rows=rows, search=szukaj, role=rola)


@private.get("/kontrahenci/nowy", response_class=HTMLResponse)
def new_page(request: Request, user=Depends(auth.current_user)):
    return page(request, "partner.html", user=user, p={}, partner=None)


@private.post("/kontrahenci/nowy", response_class=HTMLResponse)
def add(request: Request, data=Depends(form_data), user=Depends(auth.current_user), conn=Depends(db.get_db)):
    try:
        partners.save(conn, data)
    except partners.Duplicate as error:
        return page(
            request, "partner.html", 400, user=user, p=data, partner=None, error=str(error), duplicate=error.row,
            duplicate_role=partners.role_of(error.row), add_role=partners.missing_role(error.row, data["role"]),
        )
    except UserError as error:
        return page(request, "partner.html", 400, user=user, p=data, partner=None, error=str(error))
    return go("/kontrahenci?ok=kontrahent")


@private.get("/kontrahenci/{partner_id}", response_class=HTMLResponse)
def edit_page(request: Request, partner_id: int, user=Depends(auth.current_user), conn=Depends(db.get_db)):
    try:
        row = partners.get(conn, partner_id)
    except UserError as error:
        return missing(request, user, error)
    return page(request, "partner.html", user=user, p={**row, "role": partners.role_of(row)}, partner=row)


@private.post("/kontrahenci/{partner_id}", response_class=HTMLResponse)
def edit(
    request: Request, partner_id: int, data=Depends(form_data),
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    try:
        row = partners.get(conn, partner_id)
    except UserError as error:
        return missing(request, user, error)
    try:
        partners.save(conn, data, partner_id)
    except UserError as error:
        return page(request, "partner.html", 400, user=user, p=data, partner=row, error=str(error))
    return go("/kontrahenci?ok=zapisano")


@private.post("/kontrahenci/{partner_id}/rola", response_class=HTMLResponse)
def add_role(
    request: Request, partner_id: int, role: str = Form(""),
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    try:
        partners.add_role(conn, partner_id, role)
    except UserError as error:
        return missing(request, user, error)
    return go(f"/kontrahenci/{partner_id}?ok=rola")


@admin.post("/kontrahenci/{partner_id}/aktywny", response_class=HTMLResponse)
def toggle(
    request: Request, partner_id: int, active: bool = Form(...),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        partners.set_active(conn, partner_id, active)
    except UserError as error:
        return missing(request, user, error)
    return go("/kontrahenci?ok=zapisano")
