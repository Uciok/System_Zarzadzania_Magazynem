"""Wspólne elementy stron."""
from datetime import datetime
from pathlib import Path

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def format_kg(value: int, sign: bool = False) -> str:
    text = f"{value:+,}" if sign else f"{value:,}"
    return text.replace(",", "\u00a0").replace("-", "\u2212") + "\u00a0kg"


def format_time(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%d.%m.%Y %H:%M")


templates.env.filters["kg"] = format_kg
templates.env.filters["time"] = format_time

MESSAGES = {
    "dodano": "Konto dodane.",
    "wylaczono": "Konto wyłączone.",
    "wlaczono": "Konto włączone.",
    "haslo": "Hasło zmienione.",
    "zapisano": "Zapisano.",
    "wazenie1": "Ważenie 1 zapisane. Można wpuścić na wagę następny pojazd.",
}


def page(request: Request, template: str, status: int = 200, /, **context):
    context.setdefault("user", None)
    context["message"] = None if context.get("error") else MESSAGES.get(request.query_params.get("ok", ""))
    return templates.TemplateResponse(request, template, context, status_code=status)


def go(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)
