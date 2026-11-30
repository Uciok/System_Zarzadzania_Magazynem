from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from . import auth, db, documents
from .errors import UserError
from .web import go, page
from .weighing_pages import detail_view as weighing_view

private = APIRouter(dependencies=[Depends(auth.current_user)])
admin = APIRouter(dependencies=[Depends(auth.admin_user)])


def detail_view(request, conn, user, document_id, status=200, **context):
    try:
        row = documents.get(conn, document_id)
    except UserError as error:
        return page(request, "message.html", 404, user=user, error=str(error))
    return page(
        request, "document.html", status, user=user, d=row, c=row["content"], title=documents.TITLES[row["type"]],
        **context,
    )


@private.get("/dokumenty", response_class=HTMLResponse)
def list_page(
    request: Request, rodzaj: str = "", przed: int | None = None,
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    rows, more = documents.listing(conn, rodzaj, przed)
    return page(request, "documents.html", user=user, rows=rows, more=more, kind=rodzaj, types=documents.TYPES)


@private.post("/wazenia/{weighing_id}/dokument", response_class=HTMLResponse)
def issue(
    request: Request, weighing_id: int, type: str = Form(""),
    user=Depends(auth.current_user), conn=Depends(db.get_db),
):
    try:
        document_id = documents.issue(conn, user, weighing_id, type)
    except UserError as error:
        return weighing_view(request, conn, user, weighing_id, 400, error=str(error))
    return go(f"/dokumenty/{document_id}?ok=dokument")


@private.get("/dokumenty/{document_id}", response_class=HTMLResponse)
def detail_page(request: Request, document_id: int, user=Depends(auth.current_user), conn=Depends(db.get_db)):
    return detail_view(request, conn, user, document_id)


@admin.post("/dokumenty/{document_id}/anuluj", response_class=HTMLResponse)
def cancel(
    request: Request, document_id: int, reason: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    try:
        documents.cancel(conn, user["id"], document_id, reason)
    except UserError as error:
        return detail_view(request, conn, user, document_id, 400, error=str(error))
    return go(f"/dokumenty/{document_id}?ok=dokument_anulowany")


@admin.get("/firma", response_class=HTMLResponse)
def company_page(request: Request, user=Depends(auth.admin_user), conn=Depends(db.get_db)):
    return page(request, "company.html", user=user, f=documents.company(conn) or {})


@admin.post("/firma", response_class=HTMLResponse)
def save_company(
    request: Request, name: str = Form(""), nip: str = Form(""), street: str = Form(""),
    postal_code: str = Form(""), city: str = Form(""), phone: str = Form(""),
    user=Depends(auth.admin_user), conn=Depends(db.get_db),
):
    data = dict(name=name, nip=nip, street=street, postal_code=postal_code, city=city, phone=phone)
    try:
        documents.save_company(conn, data)
    except UserError as error:
        return page(request, "company.html", 400, user=user, f=data, error=str(error))
    return go("/firma?ok=firma")
