# System Zarządzania Magazynem

Prowizoryczna aplikacja do magazynu zbożowego: stan zboża, ważenie, kontrakty, rozliczenia i dokumenty. Projekt jest w trakcie budowy i powstaje krok po kroku według [PLAN.md](PLAN.md).

## Stan prac

Gotowe:

- logowanie i konta (administrator, pracownik),
- praca na kilku komputerach w sieci lokalnej,
- sekcje magazynu, pola i gatunki zboża,
- stan w kilogramach: ruchy, przesunięcia, korekty,
- kontrahenci: dostawcy, odbiorcy albo jedno i drugie; przy próbie dodania istniejącego podpowiedź,
- ważenie przy przyjęciu i wydaniu (masa wpisywana z wyświetlacza),
- badanie zboża, odmowa przyjęcia, gazowanie i zwrot,
- kontrakty zakupu i sprzedaży z realizacją,
- rozliczenia i ewidencja płatności (bez VAT i faktur),
- dokumenty do druku: kwit wagowy, PZ, WZ.

W planie:

- MCP do odczytu danych.

## Technologia

Python, FastAPI, SQLite i strony HTML renderowane na serwerze (Jinja2). Projekt jest rozwijany i testowany na Pythonie 3.13.

## Instalacja

macOS i Linux:

```bash
git clone https://github.com/Uciok/System_Zarzadzania_Magazynem.git
cd System_Zarzadzania_Magazynem
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

W systemie Windows zamiast `.venv/bin/` użyj `.venv\Scripts\`.

## Uruchomienie

Dla całej sieci lokalnej:

```bash
.venv/bin/python start.py
```

Tylko na tym komputerze:

```bash
.venv/bin/python start.py --lokalnie
```

Program wypisze adresy, pod którymi działa. Na komputerze-serwerze jest to http://localhost:8000.

Przy pierwszym uruchomieniu załóż konto administratora. Można to zrobić tylko na komputerze-serwerze. Pozostałe konta administrator dodaje w zakładce „Konta".

## Dane

Baza powstaje w `data/magazyn.db` i nie trafia do repozytorium. Inną lokalizację można wskazać zmienną `MAGAZYN_DB`. System nie robi jeszcze kopii zapasowych.

## Bezpieczeństwo

System działa po HTTP, bez szyfrowania. Używaj go tylko w zaufanej sieci lokalnej i nie wystawiaj do internetu.

## Testy

```bash
.venv/bin/python -m pytest
```

## Układ plików

| Ścieżka | Zawartość |
|---|---|
| `start.py` | uruchomienie serwera |
| `app/main.py` | aplikacja, logowanie, konta |
| `app/auth.py` | hasła, sesje, uprawnienia |
| `app/db.py` | baza danych i dane początkowe |
| `app/warehouse.py`, `app/warehouse_pages.py` | sekcje, pola, gatunki i ich strony |
| `app/stock.py`, `app/stock_pages.py` | stan, ruchy i ich strony |
| `app/partners.py`, `app/partner_pages.py` | kontrahenci i ich strony |
| `app/weighings.py`, `app/weighing_pages.py` | ważenia i ich strony |
| `app/intake.py` | badanie, gazowanie, zwrot |
| `app/contracts.py`, `app/contract_pages.py` | kontrakty i ich strony |
| `app/settlements.py`, `app/settlement_pages.py` | rozliczenia, płatności i ich strony |
| `app/documents.py`, `app/document_pages.py` | dokumenty, dane firmy i ich strony |
| `app/templates`, `app/static` | szablony stron i wygląd (wspólne znaki: `ui.html`, kolory i pismo: `style.css`) |
| `tests` | testy automatyczne |
