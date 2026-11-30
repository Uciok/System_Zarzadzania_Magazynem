import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response

from . import auth, backups, certificate
from .errors import UserError
from .web import go, page

admin = APIRouter(dependencies=[Depends(auth.admin_user)])


def view(request, user, status=200, **context):
    state = backups.status()
    rows = [
        {"at": backups.taken_at(path), "place": place, "size": path.stat().st_size, "name": path.name}
        for place, paths in (("Ten komputer", state["local"]), ("Drugie miejsce, szyfrowana", state["remote"]))
        for path in paths[:10]
    ]
    current = certificate.info()
    return page(
        request, "security.html", status, user=user, backups=state, rows=sorted(rows, key=lambda r: -r["at"]),
        certificate=current, changed=certificate.address_changed(current) if current else False,
        encrypted=request.url.scheme == "https", **context,
    )


@admin.get("/bezpieczenstwo", response_class=HTMLResponse)
def security_page(request: Request, user=Depends(auth.admin_user)):
    return view(request, user)


@admin.post("/bezpieczenstwo/kopia", response_class=HTMLResponse)
def backup_now(request: Request, user=Depends(auth.admin_user)):
    try:
        backups.now()
    except (UserError, OSError, sqlite3.Error) as error:
        text = str(error) if isinstance(error, UserError) else "Nie udało się zrobić kopii. Sprawdź dysk."
        return view(request, user, 400, error=text)
    return go("/bezpieczenstwo?ok=kopia")


@admin.get("/bezpieczenstwo/certyfikat")
def certificate_file(user=Depends(auth.admin_user)):
    """Część publiczna, do zaufania na innych komputerach. Klucz serwera nigdy nie jest udostępniany."""
    try:
        content = certificate.issuer_file().read_bytes()
    except OSError:
        return Response(status_code=404)
    return Response(content, media_type="application/x-x509-ca-cert", headers={
        "Content-Disposition": 'attachment; filename="magazyn-zaufany.crt"'})
