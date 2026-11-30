"""Wspólne elementy stron."""
from pathlib import Path

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

MESSAGES = {
    "dodano": "Konto dodane.",
    "wylaczono": "Konto wyłączone.",
    "wlaczono": "Konto włączone.",
    "haslo": "Hasło zmienione.",
    "zapisano": "Zapisano.",
}


def page(request: Request, template: str, status: int = 200, /, **context):
    context.setdefault("user", None)
    context["message"] = None if context.get("error") else MESSAGES.get(request.query_params.get("ok", ""))
    return templates.TemplateResponse(request, template, context, status_code=status)


def go(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)
