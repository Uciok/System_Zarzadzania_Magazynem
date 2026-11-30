"""Wspólne elementy stron."""
from datetime import date, datetime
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


def format_percent(value: int) -> str:
    """1400 -> 14%, 1325 -> 13,25%"""
    return f"{value / 100:.2f}".rstrip("0").rstrip(".").replace(".", ",") + "%"


def format_money(grosze: int) -> str:
    text = f"{abs(grosze) // 100:,}".replace(",", "\u00a0") + f",{abs(grosze) % 100:02d}\u00a0zł"
    return "\u2212" + text if grosze < 0 else text


def format_date(text: str) -> str:
    return date.fromisoformat(text).strftime("%d.%m.%Y")


templates.env.filters["date"] = format_date
templates.env.filters["percent"] = format_percent
templates.env.filters["money"] = format_money
templates.env.filters["kg"] = format_kg
templates.env.filters["time"] = format_time

MESSAGES = {
    "dodano": "Konto dodane.",
    "wylaczono": "Konto wyłączone.",
    "wlaczono": "Konto włączone.",
    "haslo": "Hasło zmienione.",
    "zapisano": "Zapisano.",
    "badanie": "Ważenie 1 zapisane. Teraz badanie.",
    "dobre": "Badanie dobre. Pojazd jedzie na rozładunek, można wpuścić następny.",
    "odmowa": "Odmowa przyjęcia zapisana.",
    "gazowanie": "Wykryto robaki. Pojazd zjeżdża z wagi do gazowania.",
    "gazowanie_start": "Gazowanie rozpoczęte.",
    "gazowanie_koniec": "Koniec gazowania potwierdzony. Pojazd wraca na wagę.",
    "zwrot": "Zwrot do dostawcy zapisany.",
    "dokument": "Dokument wystawiony.",
    "dokument_anulowany": "Dokument anulowany.",
    "firma": "Dane firmy zapisane.",
    "zamkniete": "Ważenie zamknięte, stan pola zmieniony.",
    "anulowane": "Ważenie anulowane.",
    "wycofane": "Ważenie wycofane, stan pola przywrócony.",
    "kontrakt": "Kontrakt ważenia zmieniony.",
    "odpowiada": "Osoba odpowiedzialna zmieniona.",
    "przesuniecie": "Zboże przesunięte.",
    "korekta": "Korekta zapisana.",
    "rozliczenie": "Rozliczenie zapisane.",
    "rozliczenie_anulowane": "Rozliczenie anulowane.",
    "platnosc": "Płatność zapisana.",
    "platnosc_anulowana": "Płatność anulowana.",
    "kontrakt_nowy": "Kontrakt dodany.",
    "kontrakt_zmieniony": "Zmiany w kontrakcie zapisane.",
    "gatunek": "Gatunek dodany.",
    "pole": "Pole dodane.",
    "kopia": "Kopia zrobiona.",
    "kontrahent": "Kontrahent dodany.",
    "rola": "Rola dodana. Pozostałe dane kontrahenta bez zmian.",
    "wazenie1": "Ważenie 1 zapisane. Można wpuścić na wagę następny pojazd.",
}


def page(request: Request, template: str, status: int = 200, /, **context):
    context.setdefault("user", None)
    context["message"] = None if context.get("error") else MESSAGES.get(request.query_params.get("ok", ""))
    return templates.TemplateResponse(request, template, context, status_code=status)


def go(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)
